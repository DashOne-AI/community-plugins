import type { EngineInterface } from 'claude-code'

import type { PlanBlocker, PlanState, PlanSub, PlanTask, PlanUnit } from '../types'

// `list_issues` accepts these; attachments come from `get_issue` alone, and
// asking the list for them fails the whole call. `id` is the issue's key.
const LIST_FIELDS = [
  'id',
  'title',
  'description',
  'status',
  'statusType',
  'url',
  'parentId',
  'projectMilestone',
  'project',
]
// Labels, like attachments, are read from `get_issue` alone: `list_issues` fails on them.
const ONE_FIELDS = [...LIST_FIELDS, 'attachments', 'labels']

const STATUS_ORDER: Record<string, number> = {
  started: 0,
  unstarted: 1,
  backlog: 2,
  triage: 3,
  completed: 4,
  canceled: 5,
}

const NO_PHASE = 'No phase'

/** The server segment of `mcp__<server>__list_issues`, resolved once. */
let linearServer: string | undefined | null = null

async function findLinear($: EngineInterface): Promise<string | undefined> {
  if (linearServer !== null) return linearServer ?? undefined
  try {
    const names = new Set((await $.tool.list()).map(tool => tool.name))
    for (const name of names) {
      // GitHub servers list issues too; only Linear's also lists milestones.
      const at = /^mcp__(.+)__list_issues$/.exec(name)
      if (at?.[1] !== undefined && names.has(`mcp__${at[1]}__list_milestones`)) {
        linearServer = at[1]

        return linearServer
      }
    }
  } catch {
    // Fall through: no Linear this session.
  }
  linearServer = undefined

  return undefined
}

/** Forgets the resolved server, so a reload re-reads what is connected. */
export const forgetLinear = (): void => {
  linearServer = null
}

const asObject = (value: unknown): Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}

const asArray = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim().length > 0 ? value.trim() : undefined

/** The name of a Linear field that comes back either as a string or `{ name }`. */
const named = (value: unknown): string | undefined =>
  text(value) ?? text(asObject(value).name) ?? text(asObject(value).title)

/** Label names, whether Linear sends strings, `{ name }` or `{ nodes: [{ name }] }`. */
const labelsOf = (value: unknown): string[] => {
  const list = Array.isArray(value) ? value : asArray(asObject(value).nodes)

  return list.flatMap(one => {
    const name = named(one)

    return name === undefined ? [] : [name]
  })
}

const ghLabels = (row: { labels?: { name?: string }[] }): string[] =>
  (row.labels ?? []).flatMap(one => (typeof one.name === 'string' && one.name.length > 0 ? [one.name] : []))

/**
 * Reads an MCP tool's result as JSON. The Linear server answers in `content`
 * text blocks; a block that is not JSON is skipped.
 */
// Why the last Linear call failed, for the warning the pane draws.
let failure: string | undefined

const reasonOf = (said: string): string => said.split('\n')[0]?.slice(0, 140) ?? ''

async function callLinear(
  $: EngineInterface,
  server: string,
  tool: string,
  args: Record<string, unknown>,
): Promise<unknown> {
  try {
    const answer = await $.mcp.call(server, tool, args)
    if (answer.isError === true) {
      const said = text(asObject(asArray(answer.content)[0]).text)
      failure = `${tool}: ${reasonOf(said ?? 'the server reported an error')}`

      return undefined
    }
    for (const block of asArray(answer.content)) {
      const body = text(asObject(block).text)
      if (body === undefined) continue
      try {
        return JSON.parse(body) as unknown
      } catch {
        // Not this block.
      }
    }
    failure = `${tool}: the answer was not JSON`
  } catch (error) {
    failure = `${tool}: ${reasonOf(error instanceof Error ? error.message : String(error))}`
  }

  return undefined
}

/** Issues come back under `issues`, `nodes` or as a bare array. */
const issuesOf = (value: unknown): Record<string, unknown>[] => {
  const holder = asObject(value)
  const list = Array.isArray(value)
    ? value
    : asArray(holder.issues ?? holder.nodes ?? holder.data ?? holder.milestones)

  return list.map(one => asObject(one)).filter(one => Object.keys(one).length > 0)
}

const KEY = /\b([A-Z][A-Z0-9]{1,9})-(\d+)\b/

/**
 * The tracking issue a plan names. By the loop-from-plan convention the
 * marker sits in the plan's first lines, so only those are read: a key
 * mentioned deeper in the plan is a reference, not the ledger.
 */
export const trackingKeyOf = (plan: string): string | undefined => {
  for (const line of plan.split('\n').slice(0, 14)) {
    const found = KEY.exec(line)
    if (found !== null) return `${found[1]}-${found[2]}`
  }

  return undefined
}

/** `[Phase 2] Ship the worker` → `Phase 2`. */
const phaseInTitle = (title: string): string | undefined => {
  const found = /^\s*\[\s*(phase|fase)\s*([0-9]+[a-z]?)\s*\]/i.exec(title)

  return found === null ? undefined : `Phase ${found[2]}`
}

/** The `## Phase 2 — name` headings of a plan, in the order they appear. */
export const phasesInPlan = (plan: string): string[] => {
  const found: string[] = []
  for (const line of plan.split('\n')) {
    const heading = /^#{1,4}\s*(?:phase|fase)\s*([0-9]+[a-z]?)\s*[-–—:.]?\s*(.*)$/i.exec(
      line.trim(),
    )
    if (heading === null) continue
    const label = text(heading[2])
    found.push(label === undefined ? `Phase ${heading[1]}` : `Phase ${heading[1]} · ${label}`)
  }

  return found
}

const summaryOf = (description: string | undefined): string | undefined => {
  if (description === undefined) return undefined
  for (const line of description.split('\n')) {
    const clean = line
      .replace(/^[#>*\-\s]+/, '')
      .replace(/`/g, '')
      .trim()
    if (clean.length > 0) return clean.slice(0, 160)
  }

  return undefined
}

const githubIn = (issue: Record<string, unknown>): string[] => {
  const urls = new Set<string>()
  for (const one of asArray(issue.attachments)) {
    const url = text(asObject(one).url)
    if (url !== undefined && /github\.com\/.+\/(issues|pull)\/\d+/.test(url)) urls.add(url)
  }

  return [...urls]
}

const GITHUB_REF = /\b([\w.-]+\/[\w.-]+)#(\d+)\b/
const MARKER =
  /(?:plan and ledger|tracking issue|ledger)[^\n]{0,60}?\b([\w.-]+\/[\w.-]+#\d+|[A-Z][A-Z0-9]{1,9}-\d+)\b/i

/**
 * The ledger a text names: a marker line (`Tracking issue: …`) anywhere in its
 * first lines, else the first Linear key there.
 */
export const ledgerOf = (plan: string): string | undefined => {
  const head = plan.split('\n').slice(0, 14).join('\n')

  return MARKER.exec(head)?.[1] ?? trackingKeyOf(head)
}

type Said = {
  role: string
  text: string
  toolUses?: readonly { tool: string; input: Record<string, unknown> }[]
}

const PLAN_FILE = /\/plans\/[^/]+\.md$/

export type FoundPlan = {
  text: string
  /** Where the written plan lives: it is edited after it is approved. */
  path?: string
}

/**
 * The plan a conversation holds. A written one (presented with `ExitPlanMode`,
 * or saved as a plan file) wins over a message that only names a ledger,
 * however recent that message is.
 */
export const planInMessages = (messages: readonly Said[]): FoundPlan | undefined => {
  for (let at = messages.length - 1; at >= 0; at -= 1) {
    for (const use of [...(messages[at]?.toolUses ?? [])].reverse()) {
      if (use.tool === 'ExitPlanMode') {
        const body = text(use.input.plan)
        const path = text(use.input.planFilePath)
        if (body !== undefined || path !== undefined) return { text: body ?? '', path }
      }
      const path = text(use.input.file_path)
      if ((use.tool === 'Write' || use.tool === 'Edit') && path !== undefined && PLAN_FILE.test(path)) {
        return { text: text(use.input.content) ?? '', path }
      }
    }
  }
  for (let at = messages.length - 1; at >= 0; at -= 1) {
    const message = messages[at]
    if (message?.role !== 'user') continue
    const ref = MARKER.exec(message.text)?.[1]
    if (ref !== undefined) return { text: `Tracking issue: ${ref}` }
  }

  return undefined
}

export type Task = PlanTask

const REF = /#(\d+)\b|\b([A-Z]{2,10}-\d+)\b/g

/** The issue and pull request names a text mentions: `#315`, `DAS-1046`. */
export const refsIn = (said: string): string[] => [
  ...new Set([...said.matchAll(REF)].map(one => (one[1] === undefined ? (one[2] ?? '') : `#${one[1]}`))),
]

/** The calls that say which issue is being worked on. */
const ACTS = /\bgit\s+(?:commit|switch\s+-c|checkout\s+-b)\b|\bgh\s+pr\s+(?:create|merge)\b/

const trackIn = (messages: readonly Said[]): { tasks: Task[]; past: Task[]; refs: string[] } => {
  let tasks: Task[] = []
  let past: Task[] = []
  let refs = new Set<string>()
  const listed = (value: unknown): Task[] =>
    asArray(value).flatMap((one): Task[] => {
      const content = text(asObject(one).content)
      const status = asObject(one).status
      if (content === undefined) return []

      return [
        {
          content,
          status: status === 'completed' || status === 'in_progress' ? status : 'pending',
        },
      ]
    })
  // A new list is a new batch: what the old one finished is kept as history.
  const replace = (next: Task[]): void => {
    const names = (list: Task[]) => list.map(one => one.content).join('\n')
    if (names(next) !== names(tasks)) {
      for (const one of tasks) {
        if (one.status === 'completed') past.push({ ...one, refs: [...refs] })
      }
      refs = new Set()
    }
    tasks = next
  }

  for (const message of messages) {
    for (const use of message.toolUses ?? []) {
      // A newly approved plan starts its own history.
      if (use.tool === 'ExitPlanMode') past = []
      if (use.tool === 'Bash') {
        const command = String(use.input.command ?? '')
        if (ACTS.test(command)) for (const ref of refsIn(command)) refs.add(ref)
      } else if (/issue/i.test(use.tool) && /progress/i.test(String(use.input.state ?? ''))) {
        for (const ref of refsIn(String(use.input.id ?? ''))) refs.add(ref)
      }
      if (use.tool === 'TodoWrite') replace(listed(use.input.todos))
      // The app's wrap_up checks off the list: what was in progress is done.
      if (use.tool.endsWith('__wrap_up')) {
        for (const one of tasks) if (one.status === 'in_progress') one.status = 'completed'
        continue
      }
      if (!use.tool.endsWith('__update_plan')) continue
      if (use.input.items !== undefined) {
        replace(listed(use.input.items))
        continue
      }
      if (use.input.advance === true) {
        const now = tasks.find(one => one.status === 'in_progress')
        if (now !== undefined) now.status = 'completed'
        const next = tasks.find(one => one.status === 'pending')
        if (next !== undefined) next.status = 'in_progress'
      }
      for (const n of asArray(use.input.done)) {
        const one = tasks[Number(n) - 1]
        if (one !== undefined) one.status = 'completed'
      }
      const started = tasks[Number(use.input.start) - 1]
      if (started !== undefined) started.status = 'in_progress'
    }
  }

  return { tasks, past, refs: [...refs] }
}

/** The newest task list of a conversation, with its later updates applied. */
export const tasksIn = (messages: readonly Said[]): Task[] => trackIn(messages).tasks

const NUMBERED = /\b(fases?|phases?|pasos?|steps?)\s+(\d+[a-z]?)\b((?:\s*(?:,|y|and|a|to|-|–)\s*\d+[a-z]?\b)*)/gi

/** The phases and steps a text names; `isMany` for `Fases 1 a 4`. */
const numbersIn = (said: string): { tags: string[]; isMany: boolean } => {
  const found = [...said.matchAll(NUMBERED)]
  const tags = [
    ...new Set(
      found.map(one => `${/^(?:fase|phase)/i.test(one[1] ?? '') ? 'phase' : 'step'}:${one[2]}`),
    ),
  ]

  return { tags, isMany: tags.length > 1 || found.some(one => (one[3] ?? '').trim().length > 0) }
}

const sameTask = (one: Task): string => one.content.trim().toLowerCase()

/**
 * Newer entries win over older ones with the same words. Of the older ones only
 * finished work stays: an unfinished one was planned again.
 */
export const mergeWork = (older: readonly Task[], newer: readonly Task[]): Task[] => {
  const taken = new Set(newer.map(sameTask))
  const kept = new Map(
    older
      .filter(one => one.status === 'completed' && !taken.has(sameTask(one)))
      .map(one => [sameTask(one), one]),
  )

  return [...kept.values(), ...newer].slice(-60)
}

/**
 * Everything the session did since its plan: what earlier task lists finished,
 * then the current list.
 */
export const workIn = (messages: readonly Said[]): Task[] => {
  const { tasks, past, refs } = trackIn(messages)
  // An old summary over several phases says nothing the phases do not.
  const history = past.filter(one => !numbersIn(one.content).isMany)

  return mergeWork(history, tasks.map(one => ({ ...one, refs })))
}

const KEPT_DONE = 8

const statusTypeOf = (status: Task['status']): string =>
  status === 'completed' ? 'completed' : status === 'in_progress' ? 'started' : 'unstarted'

/**
 * Hangs the written steps and the session's tasks under the unit each belongs
 * to: by the phase or step it numbers, else the issue or pull request it names,
 * else, for a task, the one issue worked on while its list was current. What
 * belongs to none stays below the plan.
 */
export const alignWork = (state: PlanState, work: readonly Task[]): PlanState => {
  const units: PlanUnit[] = state.units.map(one => ({ ...one, work: [] }))
  const only = (found: PlanUnit[]): PlanUnit | undefined =>
    found.length === 1 ? found[0] : undefined
  const byTag = (pool: PlanUnit[], tag: string): PlanUnit | undefined => {
    const exact = pool.filter(one => one.tag === tag)
    if (exact.length > 0) return only(exact)

    return only(pool.filter(one => one.tag?.split(':')[1] === tag.split(':')[1]))
  }
  const byRefs = (pool: PlanUnit[], refs: readonly string[]): PlanUnit | undefined =>
    only(pool.filter(one => refs.some(ref => ref === one.key || one.aliases?.includes(ref) === true)))

  const tracked = units.filter(one => one.phase !== 'Steps')
  const nested = new Set<PlanUnit>()
  for (const step of units.filter(one => one.phase === 'Steps')) {
    const target =
      tracked.find(one => step.tag?.startsWith('phase:') === true && one.tag === step.tag) ??
      byRefs(tracked, refsIn(step.title))
    if (target === undefined) continue
    target.work?.push({
      key: `s${step.key}`,
      title: step.title,
      status: 'none',
      statusType: 'none',
    })
    nested.add(step)
  }
  const pool = units.filter(one => !nested.has(one))

  const group = pool.some(one => one.phase !== 'Steps') ? 'Other work' : 'Tasks'
  const loose: PlanUnit[] = []
  work.forEach((task, at) => {
    const { tags, isMany } = numbersIn(task.content)
    const named = refsIn(task.content)
    const target = isMany
      ? undefined
      : tags[0] !== undefined
        ? byTag(pool, tags[0])
        : named.length > 0
          ? byRefs(pool, named)
          : byRefs(pool, task.refs ?? [])
    const statusType = statusTypeOf(task.status)
    if (target === undefined) {
      loose.push(unitOf(`t${at + 1}`, task.content, group, 1, statusType))

      return
    }
    target.work?.push({ key: `t${at + 1}`, title: task.content, status: statusType, statusType })
    if (statusType === 'started' && ['unstarted', 'backlog', 'none'].includes(target.statusType)) {
      target.statusType = 'started'
      target.status = 'In progress'
    }
  })
  const done = loose.filter(one => one.statusType === 'completed')
  const dropped = new Set(done.slice(0, Math.max(0, done.length - KEPT_DONE)))
  const shown = loose.filter(one => !dropped.has(one))

  const all = [...pool, ...shown]
  const names = state.phases.filter(name => all.some(one => one.phase === name))
  if (shown.length > 0) {
    const at = names.indexOf('Steps')
    names.splice(at === -1 ? names.length : at, 0, group)
  }

  return { ...state, units: all, phases: names, hidden: dropped.size }
}

const PART_OF = /(?:parte de|part of)\s*:?\s*\**\s*((?:[\w.-]+\/[\w.-]+)?#\d+)/gi

const FILES_ISSUE = /\bgh\s+(?:issue\s+(?:create|edit)|api)\b/

/**
 * The ledger a loop names in the issues it files (`Parte de: #300`), newest
 * last. A plan written before the loop does not know it; the issues do. Only
 * calls that file an issue count, and only those after the last approved plan:
 * the same words in a document or an older loop name nothing.
 */
export const ledgerHintIn = (messages: readonly Said[]): string | undefined => {
  let found: string | undefined
  for (const message of messages) {
    for (const use of message.toolUses ?? []) {
      if (use.tool === 'ExitPlanMode') found = undefined
      const isFiling =
        use.tool === 'Bash'
          ? FILES_ISSUE.test(String(use.input.command ?? ''))
          : /issue/i.test(use.tool)
      if (!isFiling) continue
      for (const one of JSON.stringify(use.input).matchAll(PART_OF)) found = one[1]
    }
  }

  return found
}

const plain =(line: string): string =>
  line
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\*{1,3}|`/g, '')
    .trim()

export type Step = {
  number: string
  title: string
  summary?: string
  bullets: string[]
  /** Its heading calls it a phase, so it is the same thing a loop tracks. */
  isPhase?: true
}

/**
 * A written plan's steps: the headings under its "Steps" section, its numbered
 * `Phase N` headings, or that section's numbered list.
 */
export const stepsOf = (plan: string): Step[] => {
  const lines = plan.split('\n')
  const section = /^##\s+(?:pasos|steps|fases|phases|implementaci[oó]n|implementation|plan de trabajo)\b/i
  const start = lines.findIndex(line => section.test(line))
  let body = lines
  if (start !== -1) {
    const end = lines.findIndex((line, at) => at > start && /^#{1,2}\s/.test(line))
    body = lines.slice(start + 1, end === -1 ? lines.length : end)
  }
  const heading =
    start === -1
      ? /^#{2,4}\s+(?:(?:phase|fase|step|paso)\s+)([0-9]+[a-z]?)\s*[-–—:.·]?\s*(.*)$/i
      : /^#{3,4}\s+(?:(?:phase|fase|step|paso)\s+)?([0-9]+[a-z]?)?\s*[-–—:.·)]?\s*(.*)$/i
  const hasHeadings = body.some(line => heading.test(line))
  if (!hasHeadings && start === -1) return []
  const opener = hasHeadings ? heading : /^([0-9]+)[.)]\s+(.*)$/

  const steps: Step[] = []
  for (const line of body) {
    const found = opener.exec(line)
    if (found !== null) {
      const number = found[1] ?? String(steps.length + 1)
      steps.push({
        number,
        title: plain(found[2] ?? '') || `Step ${number}`,
        bullets: [],
        ...(/^#+\s+(?:phase|fase)\b/i.test(line) ? { isPhase: true as const } : {}),
      })
      continue
    }
    const step = steps[steps.length - 1]
    if (step === undefined || line.trim().length === 0) continue
    const bullet = (hasHeadings ? /^(?:[-*]|\d+[.)])\s+(.*)$/ : /^\s{2,}(?:[-*]|\d+[.)])\s+(.*)$/).exec(line)
    if (bullet !== null) step.bullets.push(plain(bullet[1] ?? ''))
    else if (step.summary === undefined && !/^[|#\s]/.test(line)) step.summary = plain(line).slice(0, 160)
  }

  return steps
}

/** Whether a plan only points at its ledger, so the ledger is what to read. */
export const isPointer = (plan: string): boolean =>
  MARKER.test(plan.split('\n').slice(0, 14).join('\n'))

const unitOf = (
  key: string,
  title: string,
  phase: string,
  phaseOrder: number,
  statusType: string,
): PlanUnit => ({
  key,
  title,
  phase,
  phaseOrder,
  status: statusType,
  statusType,
  githubUrls: [],
  subIssues: [],
  source: 'plan',
})

/** A written plan's own title: its first `# heading`, without a `Plan ·` prefix. */
export const titleOf = (plan: string): string | undefined => {
  const heading = plan.split('\n').find(line => /^#\s+/.test(line))
  if (heading === undefined) return undefined
  const title = plain(heading.replace(/^#\s+/, '')).replace(/^plan\s*[·:—-]\s*/i, '')

  return title.length > 0 ? title : undefined
}

/** The first thing the person asked for, as a short title for work with no plan. */
export const workTitleIn = (messages: readonly Said[]): string | undefined => {
  for (const one of messages) {
    if (one.role !== 'user') continue
    const body = one.text.trim()
    // Commands and system blocks open with a tag, not with the person's words.
    if (body.startsWith('<')) continue
    const line = body.split('\n').find(row => plain(row.replace(/^#+\s+/, '')).length > 0)
    if (line === undefined) continue
    const title = plain(line.replace(/^#+\s+/, ''))

    return title.length > 80 ? `${title.slice(0, 79).trimEnd()}…` : title
  }

  return undefined
}

/** A written plan's own steps, with its title. */
const stepsPlan = (plan: string): PlanState => {
  const units = stepsOf(plan).map(step => ({
    // A written plan keeps no progress: its steps get no status mark.
    ...unitOf(step.number, step.title, 'Steps', 0, 'none'),
    tag: `${step.isPhase === true ? 'phase' : 'step'}:${step.number}`,
    summary: step.summary,
    subIssues: step.bullets.map((bullet, n) => ({
      key: `${step.number}.${n + 1}`,
      title: bullet,
      status: 'unstarted',
      statusType: 'unstarted',
    })),
  }))

  return {
    title: titleOf(plan),
    trackingKey: ledgerOf(plan),
    units,
    phases: units.length > 0 ? ['Steps'] : [],
    readAt: 0,
    isLoading: false,
  }
}

/**
 * The pane's view of a written plan: its steps, with the session's tasks under
 * the step each names, and the rest in their own group.
 */
export const writtenPlan = (plan: string, tasks: readonly Task[]): PlanState =>
  alignWork(stepsPlan(plan), tasks)

const tagOf = (phase: string | undefined): string | undefined => {
  const found = /^phase\s+(\d+[a-z]?)\b/i.exec(phase ?? '')

  return found === null ? undefined : `phase:${found[1]}`
}

const untagged = (title: string): string =>
  title.replace(/^\s*\[\s*(?:phase|fase|u)\s*[0-9][^\]]*\]\s*/i, '')

async function oneIssue(
  $: EngineInterface,
  server: string,
  id: string,
): Promise<Record<string, unknown> | undefined> {
  const raw = await callLinear($, server, 'get_issue', { id, fields: ONE_FIELDS })
  const found = asObject(raw)

  return text(found.id) === undefined ? undefined : found
}

async function childrenOf(
  $: EngineInterface,
  server: string,
  parentId: string,
): Promise<Record<string, unknown>[]> {
  const found = issuesOf(
    await callLinear($, server, 'list_issues', {
      parentId,
      fields: LIST_FIELDS,
      limit: 100,
    }),
  )

  return found.filter(one => text(one.parentId) === parentId)
}

/**
 * Reads the plan's issues from Linear: the ledger issue the plan names, its
 * children as the units (the ledger itself when it has none), and the
 * project's milestones as the phases.
 */
async function fromLinear(
  $: EngineInterface,
  server: string,
  key: string,
  plan: string,
): Promise<PlanState | undefined> {
  const named_ = await oneIssue($, server, key)
  if (named_ === undefined) return undefined
  let ledger = named_
  let children = await childrenOf($, server, text(ledger.id) ?? key)
  // A key that is itself a unit points at its parent, so the whole plan shows.
  const up = text(ledger.parentId)
  if (children.length === 0 && up !== undefined) {
    const parent = await oneIssue($, server, up)
    if (parent !== undefined) {
      ledger = parent
      children = await childrenOf($, server, up)
    }
  }
  const isAlone = children.length === 0
  const units = isAlone ? [ledger] : children
  const project = named(ledger.project)

  const milestones =
    project === undefined
      ? []
      : issuesOf(await callLinear($, server, 'list_milestones', { project }))
          .map(one => named(one))
          .filter((one): one is string => one !== undefined)
  const headings = phasesInPlan(plan)
  const order = milestones.length > 0 ? milestones : headings

  const rows: PlanUnit[] = []
  for (const issue of units) {
    const id = text(issue.id) ?? key
    const title = text(issue.title) ?? 'untitled'
    const phase =
      named(issue.projectMilestone) ?? phaseInTitle(title) ?? (isAlone ? 'Plan' : NO_PHASE)
    const full = isAlone ? issue : await oneIssue($, server, id)
    const kids = isAlone ? [] : await childrenOf($, server, id)

    rows.push({
      key: id,
      title: untagged(title),
      summary: summaryOf(text(issue.description)),
      phase,
      tag: tagOf(phaseInTitle(title) ?? phase),
      phaseOrder: order.indexOf(phase) === -1 ? order.length : order.indexOf(phase),
      status: named(issue.status) ?? 'Unknown',
      statusType: text(issue.statusType) ?? 'backlog',
      url: text(issue.url),
      githubUrls: githubIn(full ?? issue),
      labels: labelsOf((full ?? issue).labels),
      subIssues: kids.flatMap((kid): PlanSub[] => {
        const subKey = text(kid.id)
        if (subKey === undefined) return []

        return [
          {
            key: subKey,
            title: untagged(text(kid.title) ?? 'untitled'),
            status: named(kid.status) ?? 'Unknown',
            statusType: text(kid.statusType) ?? 'backlog',
            url: text(kid.url),
          },
        ]
      }),
      source: 'linear',
    })
  }

  return {
    title: untagged(text(ledger.title) ?? '') || undefined,
    trackingKey: text(ledger.id) ?? key,
    project,
    units: sortUnits(rows),
    phases: phasesOf(rows),
    readAt: 0,
    isLoading: false,
  }
}

/** The units of a ledger's `**Waves**` list, each with its wave's number. */
export const wavesIn = (body: string): Map<string, number> => {
  const waves = new Map<string, number>()
  const at = body.search(/\*\*waves\*\*|^#+\s*waves/im)
  if (at === -1) return waves
  let isListing = false
  for (const line of body.slice(at).split('\n').slice(1)) {
    const item = /^\s*(\d+)\.\s+(.*)$/.exec(line)
    if (item === null) {
      if (isListing) break
      continue
    }
    isListing = true
    // A parenthesis names what comes later, not what starts in this wave.
    for (const unit of (item[2] ?? '').replace(/\([^)]*\)/g, '').match(/\bU\w+/g) ?? []) {
      if (!waves.has(unit)) waves.set(unit, Number(item[1]))
    }
  }

  return waves
}

async function ghJson(
  $: EngineInterface,
  args: string[],
  cwd: string,
): Promise<unknown> {
  try {
    const ran = await $.process.run(['gh', ...args], { cwd, timeoutMs: 20_000 })

    return ran.exitCode === 0 ? (JSON.parse(ran.stdout) as unknown) : undefined
  } catch {
    return undefined
  }
}

/**
 * Reads a GitHub ledger: the issues that name it and carry a unit tag are the
 * units, an open pull request that closes one marks it in progress.
 */
async function fromLedger(
  $: EngineInterface,
  cwd: string,
  ref: string,
): Promise<PlanState | undefined> {
  const [, repo, number] = GITHUB_REF.exec(ref) ?? []
  if (repo === undefined || number === undefined) return undefined
  const fields = 'number,title,state,url,body,labels'
  const ledger = (await ghJson(
    $,
    ['issue', 'view', number, '--repo', repo, '--json', fields],
    cwd,
  )) as GhIssue | undefined
  if (ledger === undefined) return undefined

  const naming = new RegExp(`#${number}\\b`)
  const found = (await ghJson(
    $,
    ['issue', 'list', '--repo', repo, '--state', 'all', '--limit', '100', '--search', `${number} in:body`, '--json', fields],
    cwd,
  )) as GhIssue[] | undefined
  const tagged = (found ?? []).filter(
    one => /^\s*\[\s*(?:phase|fase|u)\s*[0-9]/i.test(one.title ?? '') && naming.test(one.body ?? ''),
  )
  const prs = ((await ghJson(
    $,
    ['pr', 'list', '--repo', repo, '--state', 'all', '--limit', '100', '--json', 'number,title,state,url,body'],
    cwd,
  )) ?? []) as GhIssue[]
  const waves = wavesIn(ledger.body ?? '')

  const units: PlanUnit[] = (tagged.length > 0 ? tagged : [ledger]).map(row => {
    const title = row.title ?? 'untitled'
    const tag = /^\s*\[\s*(U\w+)/.exec(title)?.[1]
    const wave = tag === undefined ? undefined : waves.get(tag)
    const phase =
      wave !== undefined ? `Wave ${wave}` : (phaseInTitle(title) ?? (tagged.length > 0 ? 'Units' : 'Plan'))
    const closing = new RegExp(`(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?) #${row.number}\\b`, 'i')
    // Its Linear key is in the title or on the issue's `Linear:` line.
    const keys = refsIn(
      `${title}\n${/^\s*linear\s*:.*$/im.exec(row.body ?? '')?.[0] ?? ''}`,
    ).filter(one => !one.startsWith('#'))
    const own =
      row === ledger
        ? []
        : prs.filter(
            one =>
              closing.test(one.body ?? '') ||
              refsIn(one.title ?? '').some(ref => keys.includes(ref)),
          )
    const pr = own.find(one => (one.state ?? 'OPEN').toUpperCase() === 'OPEN')?.url
    const isClosed = row.state?.toUpperCase() === 'CLOSED'

    return {
      key: `#${row.number ?? number}`,
      title: untagged(title),
      summary: summaryOf(row.body),
      phase,
      phaseOrder: wave ?? 99,
      status: isClosed ? 'Closed' : pr === undefined ? 'Open' : 'In review',
      statusType: isClosed ? 'completed' : pr === undefined ? 'unstarted' : 'started',
      url: row.url,
      githubUrls: own.flatMap(one => (one.url === undefined ? [] : [one.url])),
      labels: ghLabels(row),
      tag: tagOf(phaseInTitle(title)),
      aliases: [
        ...keys,
        ...own.flatMap(one => (one.number === undefined ? [] : [`#${one.number}`])),
      ],
      subIssues: [],
      source: 'github' as const,
    }
  })

  // Work filed under the ledger after its phases were cut.
  const child = new RegExp(
    `(?:parte de|part of)\\s*:?\\s*\\**\\s*(?:[\\w.-]+/[\\w.-]+)?#${number}\\b`,
    'i',
  )
  const later: PlanUnit[] = (tagged.length > 0 ? (found ?? []) : [])
    .filter(one => !tagged.includes(one) && String(one.number) !== number && child.test(one.body ?? ''))
    .map(row => {
      const isClosed = row.state?.toUpperCase() === 'CLOSED'

      return {
        ...unitOf(`#${row.number}`, row.title ?? 'untitled', 'Follow-ups', 100, isClosed ? 'completed' : 'unstarted'),
        status: isClosed ? 'Closed' : 'Open',
        url: row.url,
        labels: ghLabels(row),
        aliases: refsIn(row.title ?? ''),
        source: 'github' as const,
      }
    })
  const every = [...units, ...later]

  return {
    title: untagged(ledger.title ?? '') || undefined,
    trackingKey: `#${number}`,
    project: repo,
    units: sortUnits(every),
    phases: phasesOf(every),
    readAt: 0,
    isLoading: false,
  }
}

type GhIssue = {
  number?: number
  title?: string
  state?: string
  url?: string
  body?: string
  labels?: { name?: string }[]
}

/**
 * A normal plan gets GitHub issues only, titled `[Phase N] <slice>`. Read
 * from the repo of the session's own directory.
 */
async function fromGithub(
  $: EngineInterface,
  cwd: string,
  plan: string,
): Promise<PlanState | undefined> {
  let rows: GhIssue[] = []
  try {
    const ran = await $.process.run(
      [
        'gh',
        'issue',
        'list',
        '--state',
        'all',
        '--limit',
        '60',
        '--search',
        'Phase OR Fase in:title',
        '--json',
        'number,title,state,url,body,labels',
      ],
      { cwd, timeoutMs: 20_000 },
    )
    if (ran.exitCode !== 0) return undefined
    rows = JSON.parse(ran.stdout) as GhIssue[]
  } catch {
    return undefined
  }

  const headings = phasesInPlan(plan)
  const units: PlanUnit[] = rows
    .filter(row => typeof row.title === 'string' && phaseInTitle(row.title) !== undefined)
    .map(row => {
      const title = row.title ?? 'untitled'
      const phase = phaseInTitle(title) ?? NO_PHASE
      const isClosed = row.state?.toUpperCase() === 'CLOSED'

      return {
        key: row.number === undefined ? '—' : `#${row.number}`,
        title: title.replace(/^\s*\[\s*(phase|fase)[^\]]*\]\s*/i, ''),
        summary: summaryOf(row.body),
        phase,
        tag: tagOf(phase),
        phaseOrder: headings.indexOf(phase) === -1 ? headings.length : headings.indexOf(phase),
        status: isClosed ? 'Closed' : 'Open',
        statusType: isClosed ? 'completed' : 'unstarted',
        url: row.url,
        githubUrls: row.url === undefined ? [] : [row.url],
        labels: ghLabels(row),
        subIssues: [],
        source: 'github' as const,
      }
    })

  if (units.length === 0) return undefined

  return {
    title: titleOf(plan),
    units: sortUnits(units),
    phases: phasesOf(units),
    readAt: 0,
    isLoading: false,
  }
}

const sortUnits = (units: PlanUnit[]): PlanUnit[] =>
  [...units].sort(
    (a, b) =>
      a.phaseOrder - b.phaseOrder ||
      a.phase.localeCompare(b.phase) ||
      (STATUS_ORDER[a.statusType] ?? 9) - (STATUS_ORDER[b.statusType] ?? 9) ||
      a.key.localeCompare(b.key),
  )

const phasesOf = (units: PlanUnit[]): string[] => {
  const seen: string[] = []
  for (const one of sortUnits(units)) {
    if (!seen.includes(one.phase)) seen.push(one.phase)
  }

  return seen
}

/**
 * The session's written plan when it has steps. Else the ledger the plan names
 * (GitHub or Linear), else the repo's `[Phase N]` GitHub issues, else a warning that nothing is linked.
 */
/** `#300` names an issue of the session's own repo: `acme/app#300`. */
async function fullRef($: EngineInterface, cwd: string, ref: string): Promise<string | undefined> {
  if (GITHUB_REF.test(ref)) return ref
  const repo = text(asObject(await ghJson($, ['repo', 'view', '--json', 'nameWithOwner'], cwd)).nameWithOwner)

  return repo === undefined ? undefined : `${repo}${ref}`
}

/**
 * The live phases of the ledger a loop filed its issues under, drawn as one
 * `Phases` group, or nothing when that ledger has no tagged issues.
 */
async function livePhases(
  $: EngineInterface,
  cwd: string,
  hint: string,
): Promise<PlanState | undefined> {
  const ref = await fullRef($, cwd, hint)
  if (ref === undefined) return undefined
  const found = await fromLedger($, cwd, ref)
  if (found === undefined || found.units.every(one => one.phase === 'Plan')) return undefined
  const units = found.units.map(one =>
    one.phase === 'Follow-ups'
      ? one
      : {
          ...one,
          title: one.phase.startsWith('Phase') || one.phase.startsWith('Wave') ? `${one.phase} · ${one.title}` : one.title,
          phase: 'Phases',
          phaseOrder: -1,
        },
  )
  const hasLater = units.some(one => one.phase === 'Follow-ups')

  return { ...found, units, phases: ['Phases', ...(hasLater ? ['Follow-ups'] : [])] }
}

/**
 * The plan as the pane draws it: its units, with the session's work hung under
 * the unit each piece belongs to.
 */
export async function loadPlan(
  $: EngineInterface,
  plan: string,
  cwd: string,
  tasks: readonly Task[] = [],
  hint?: string,
): Promise<PlanState> {
  return alignWork(await loadUnits($, plan, cwd, hint), tasks)
}

async function loadUnits(
  $: EngineInterface,
  plan: string,
  cwd: string,
  hint?: string,
): Promise<PlanState> {
  const now = await $.clock.now()
  if (!isPointer(plan)) {
    // The issues a loop filed carry its progress; the written plan does not.
    const live = hint === undefined ? undefined : await livePhases($, cwd, hint)
    if (live !== undefined || stepsOf(plan).length > 0) {
      const written = stepsPlan(plan)
      if (live === undefined) return { ...written, readAt: now }

      return {
        ...written,
        title: written.title ?? live.title,
        trackingKey: live.trackingKey,
        project: live.project,
        units: [...live.units, ...written.units],
        phases: [...live.phases, ...written.phases],
        readAt: now,
      }
    }
  }
  const key = ledgerOf(plan)
  // The plan's own title wins over its issue's, unless it only points at the ledger.
  const ownTitle = isPointer(plan) ? undefined : titleOf(plan)

  if (key !== undefined && key.includes('#')) {
    const found = await fromLedger($, cwd, key)
    if (found !== undefined) return { ...found, title: ownTitle ?? found.title, readAt: now }
  } else if (key !== undefined) {
    const server = await findLinear($)
    failure = undefined
    const found = server === undefined ? undefined : await fromLinear($, server, key, plan)
    if (found !== undefined) return { ...found, title: ownTitle ?? found.title, readAt: now }
    // A named ledger that cannot be read is said, never swapped for other issues.
    return {
      title: titleOf(plan),
      trackingKey: key,
      units: [],
      phases: [],
      warning:
        server === undefined
          ? `Linear is not connected, so ${key} cannot be read.`
          : `Could not read ${key} from Linear. ${failure ?? ''}`.trim(),
      readAt: now,
      isLoading: false,
    }
  }

  const viaGithub = await fromGithub($, cwd, plan)
  if (viaGithub !== undefined) return { ...viaGithub, readAt: now }

  return {
    title: titleOf(plan),
    trackingKey: key,
    units: [],
    phases: [],
    warning:
      key === undefined
        ? 'No issues linked to this plan yet.'
        : `No issues found under ${key}.`,
    readAt: now,
    isLoading: false,
  }
}

const BLOCKED = /\b(blocked|bloquead[oa]|on hold)\b/i

/** Whether a unit or sub-issue is marked blocked by its status or a label, and still open. */
export const isBlocked = (one: Pick<PlanSub, 'status' | 'statusType' | 'labels'>): boolean =>
  one.statusType !== 'completed' &&
  one.statusType !== 'canceled' &&
  (BLOCKED.test(one.status) || (one.labels ?? []).some(label => BLOCKED.test(label)))

/** The units and sub-issues the tracker marks blocked. */
export const blockedUnits = (state: PlanState): PlanBlocker[] => {
  const found: PlanBlocker[] = []
  const add = (one: PlanSub): void => {
    if (!isBlocked(one)) return
    // The status says it when it can; else the label that did.
    const why = BLOCKED.test(one.status) ? one.status : ((one.labels ?? []).find(label => BLOCKED.test(label)) ?? one.status)
    found.push({ key: one.key, title: one.title, source: 'unit', detail: why, url: one.url })
  }
  for (const unit of state.units) {
    add(unit)
    unit.subIssues.forEach(add)
  }

  return found
}

const OPENS = /^(?:BLOQUEADO|BLOCKED)\b/
const CLOSES = /^(?:DESBLOQUEADO|RESUELTO|UNBLOCKED|RESOLVED)\b/
const FILLER = new Set(['the', 'and', 'for', 'del', 'los', 'las', 'una', 'uno', 'por', 'con', 'que', 'para'])

const bare = (line: string): string => line.replace(/^[\s#*>-]+/, '')
const afterMark = (line: string, mark: RegExp): string =>
  plain(line.replace(mark, '')).replace(/^[\s:\u2014\u2013-]+/, '')

/** Lower case, no accents, split into words. */
const allWords = (line: string): string[] =>
  line
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(word => word.length > 0)

/** The words that carry meaning. */
const wordsOf = (line: string): string[] =>
  allWords(line).filter(word => word.length > 2 && !FILLER.has(word))

/** The first line at or after `from` with text in it, or `lines.length`. */
const nextFilled = (lines: readonly string[], from: number): number => {
  let to = from
  while (to < lines.length && plain(lines[to] ?? '').length === 0) to += 1

  return to
}

/**
 * What the assistant said it is blocked on: a line that opens with `BLOQUEADO`
 * or `BLOCKED` names one, a later `RESUELTO`/`DESBLOQUEADO` line that repeats
 * its first words lifts it, and an approved plan starts the list over.
 */
export const blockersIn = (messages: readonly Said[]): PlanBlocker[] => {
  let found = new Map<string, PlanBlocker>()
  for (const message of messages) {
    if ((message.toolUses ?? []).some(use => use.tool === 'ExitPlanMode')) found = new Map()
    const lines = message.text.split('\n')
    for (let at = 0; at < lines.length; at += 1) {
      const line = bare(lines[at] ?? '')
      if (CLOSES.test(line)) {
        const said = wordsOf(afterMark(line, CLOSES)).slice(0, 3)
        if (said.length === 0) continue
        for (const [key, one] of found) {
          const head = wordsOf(one.title).slice(0, 3)
          const size = Math.min(head.length, said.length)
          if (size > 0 && head.slice(0, size).every((word, index) => word === said[index])) found.delete(key)
        }
        continue
      }
      if (message.role !== 'assistant' || !OPENS.test(line)) continue
      const next = (from: number): number => nextFilled(lines, from)
      let title = afterMark(line, OPENS)
      let last = at
      if (title.length === 0) {
        last = next(at + 1)
        title = plain(bare(lines[last] ?? ''))
      }
      if (title.length === 0) continue
      const after = next(last + 1)
      const detail = after < lines.length ? plain(bare(lines[after] ?? '')).slice(0, 200) : ''
      const slug = allWords(title).slice(0, 6).join('-')
      if (slug.length === 0) continue
      // The same blocker said again keeps one row; the latest detail wins.
      found.set(`chat:${slug}`, {
        key: `chat:${slug}`,
        title: title.slice(0, 140),
        source: 'chat',
        detail: detail.length > 0 ? detail : undefined,
      })
    }
  }

  return [...found.values()]
}

// A heading that hands the person something to do: "Lo único que te toca (2 min):".
const YOURS =
  /\b(?:te toca|tu parte|lo que tienes que hacer|acci[oó]n tuya|acciones tuyas|you need to|your turn|on you)\b/i
// The person's reply that says it is done: "Ya lo importé", "listo", "hecho".
const DONE = /^(?:ya\b|listo|hecho|done|ok,? ya|importado|terminado|finished)/i
const ITEM = /^\s*(?:\d+[.)]|[-*•])\s+/
const LEAD =
  /(?:[,:;\s\u2014\u2013-]|(?<![\p{L}\p{N}])(?:lo|la|el|los|las|único|unico|que|esto|aquí|aqui|what|the|only|thing|is|this|here)(?![\p{L}\p{N}]))+$/iu

type Action = PlanBlocker & { accept?: string; turn: number }

/** The words before the trigger, without filler, timings or punctuation. */
const leadOf = (line: string, at: number): string =>
  line
    .slice(0, at)
    .replace(/\([^)]*\)/g, '')
    .replace(LEAD, '')
    .trim()

/**
 * What the assistant left for the person to do: a heading that says so ("lo
 * único que te toca:", "you need to:") with the step after it, or the question
 * its `wrap_up` asked. A reply from the person that says it is done ("ya",
 * "listo", or the first button's own words) lifts every one open, as does a
 * `RESUELTO` line naming it; "Después" leaves them open. An approved plan
 * starts the list over.
 */
export const actionsIn = (messages: readonly Said[]): PlanBlocker[] => {
  let found = new Map<string, Action>()
  // A turn runs from one message of the person to the next.
  let turn = 0
  let askKey: string | undefined
  const open = (one: Action): void => {
    found.set(one.key, one)
  }
  for (const message of messages) {
    const uses = message.toolUses ?? []
    if (uses.some(use => use.tool === 'ExitPlanMode')) {
      found = new Map()
      askKey = undefined
    }
    const said = message.text.trim()
    if (message.role === 'user') {
      // Tool results and commands carry no words of the person.
      if (said.length === 0 || said.startsWith('<')) continue
      turn += 1
      const first = (said.split('\n')[0] ?? '').trim()
      const accepted = [...found.values()].some(
        one => one.accept !== undefined && one.accept.toLowerCase() === first.toLowerCase(),
      )
      if (accepted || DONE.test(first)) {
        found = new Map()
        askKey = undefined
      }
    }
    const lines = message.text.split('\n')
    for (const raw of lines) {
      const line = bare(raw)
      if (!CLOSES.test(line)) continue
      const words = allWords(afterMark(line, CLOSES)).slice(0, 3)
      if (words.length === 0) continue
      for (const [key, one] of found) {
        // The words of its key: "H1" for "H1: Abre …", the question's own for a question.
        const head = key.replace(/^you:(?:ask:)?/, '').split('-').slice(0, 3)
        const size = Math.min(head.length, words.length)
        if (size > 0 && head.slice(0, size).every((word, index) => word === words[index])) found.delete(key)
      }
    }
    if (message.role !== 'assistant') continue
    for (const use of uses) {
      if (!use.tool.endsWith('__wrap_up')) continue
      const ask = (text(use.input.ask) ?? '').trim()
      if (ask.length === 0) continue
      const labels = asArray(use.input.actions)
        .map(one => (text(asObject(one).label) ?? '').trim())
        .filter(one => one.length > 0)
      const ours = [...found.values()].filter(one => one.turn === turn && !one.key.startsWith('you:ask:'))
      if (ours.length > 0) {
        // The heading already says what to do: the question only names the reply.
        for (const one of ours) one.accept = labels[0]
        continue
      }
      if (askKey !== undefined) found.delete(askKey)
      const slug = allWords(ask).slice(0, 6).join('-')
      if (slug.length === 0) continue
      askKey = `you:ask:${slug}`
      open({
        key: askKey,
        title: plain(ask).slice(0, 140),
        source: 'you',
        detail: labels.length > 0 ? labels.join(' · ') : undefined,
        accept: labels[0],
        turn,
      })
    }
    for (let at = 0; at < lines.length; at += 1) {
      const raw = lines[at] ?? ''
      const line = plain(bare(raw))
      const hit = YOURS.exec(line)
      if (hit === null) continue
      // Only a heading: a line that ends in a colon, or one set apart as a heading or in bold.
      const isHeading = /:\s*$/.test(line) || /^\s*#/.test(raw) || /^\s*\*\*.*\*\*\s*$/.test(raw.trim())
      const tail = afterMark(line.slice(hit.index), YOURS).replace(/^\([^)]*\)\s*/, '').replace(/^[:\s]+/, '').trim()
      const lead = leadOf(line, hit.index)
      // Outside a heading only a line that opens with it counts: "Te toca: importar el repo".
      if (!isHeading && (tail.length === 0 || allWords(lead).length > 4 || !/^[^:]{0,40}:/.test(line.slice(hit.index)))) {
        continue
      }
      const after = nextFilled(lines, at + 1)
      const nextLine = lines[after] ?? ''
      const step = after < lines.length && ITEM.test(nextLine) ? plain(nextLine.replace(ITEM, '')) : ''
      const what = tail.length > 0 ? tail : step
      if (what.length === 0 && lead.length === 0) continue
      const title = lead.length > 0 && what.length > 0 ? `${lead}: ${what}` : lead.length > 0 ? lead : what
      const slug = allWords(lead.length > 0 ? lead : what).slice(0, 6).join('-')
      if (slug.length === 0) continue
      // The question of this same turn is the same action: one row.
      if (askKey !== undefined && found.get(askKey)?.turn === turn) {
        const asked = found.get(askKey)
        found.delete(askKey)
        askKey = undefined
        open({
          key: `you:${slug}`,
          title: title.slice(0, 140),
          source: 'you',
          detail: step.length > 0 && step !== what ? step.slice(0, 200) : asked?.title,
          accept: asked?.accept,
          turn,
        })
        continue
      }
      open({
        key: `you:${slug}`,
        title: title.slice(0, 140),
        source: 'you',
        detail: step.length > 0 && step !== what ? step.slice(0, 200) : undefined,
        accept: found.get(`you:${slug}`)?.accept,
        turn,
      })
    }
  }

  return [...found.values()].map(({ accept: _accept, turn: _turn, ...one }) => one)
}
