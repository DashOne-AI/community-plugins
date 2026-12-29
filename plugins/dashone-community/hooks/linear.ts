import type { EngineInterface } from 'claude-code'

import type { ProjectIssue } from '../types'

/**
 * Linear ships two connectors. The older one lists with `list_issues` and
 * reads one issue with `get_issue`; the newer one has `ListIssues` and
 * `RetrieveEntities`, which brings an issue with everything under it in one
 * call. Both are read here into the same shape. Nothing here writes to Linear.
 */
type Server = { name: string; kind: 'retrieve' | 'list' }

export type LinearIssue = {
  key: string
  title: string
  description?: string
  status: string
  statusType: string
  url?: string
  dueDate?: string
  createdAt?: string
  /** What names its parent: a key or an id. */
  parent?: string
  milestone?: string
  project?: LinearProject
  labels: string[]
  /** Every link attached to it. */
  links: string[]
  children: LinearIssue[]
}

export type LinearProject = { id?: string; name: string; milestones: string[] }

export type LinearTree = { issue: LinearIssue; milestones: string[] }

/** What the two issue tabs draw from. */
export type ProjectRead = {
  id: string
  name: string
  url?: string
  due: ProjectIssue[]
  undated: ProjectIssue[]
  /** Linear holds more than the page read. */
  hasMoreDue: boolean
  hasMoreUndated: boolean
}

export const asObject = (value: unknown): Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}

export const asArray = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])

export const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim().length > 0 ? value.trim() : undefined

/** The name of a Linear field that comes back either as a string or `{ name }`. */
export const named = (value: unknown): string | undefined =>
  text(value) ?? text(asObject(value).name) ?? text(asObject(value).title)

/** A list, whether bare, `{ nodes }` or the newer connector's `{ page, items }`. */
const listOf = (value: unknown): unknown[] =>
  Array.isArray(value) ? value : asArray(asObject(value).items ?? asObject(value).nodes)

const namesOf = (value: unknown): string[] =>
  listOf(value).flatMap(one => {
    const name = named(one)

    return name === undefined ? [] : [name]
  })

// `list_issues` accepts these; attachments and labels come from `get_issue`
// alone, and asking the list for them fails the whole call. `id` is the key.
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
const ONE_FIELDS = [...LIST_FIELDS, 'attachments', 'labels']
const ROW_FIELDS = ['id', 'title', 'status', 'statusType', 'url', 'dueDate', 'createdAt']

const ROW_SELECT = {
  identifier: true,
  title: true,
  status: true,
  statusType: true,
  url: true,
  dueDate: true,
  createdAt: true,
  labels: true,
}
const UNIT_SELECT = {
  ...ROW_SELECT,
  description: { limit: 6 },
  projectMilestone: true,
  attachments: { select: { url: true } },
}
const TREE_SELECT = {
  ...UNIT_SELECT,
  parentIssue: true,
  project: {
    select: { name: true, milestones: { select: { name: true, sortOrder: true } } },
  },
  subIssues: {
    limit: 50,
    select: {
      ...UNIT_SELECT,
      subIssues: { limit: 20, select: ROW_SELECT },
    },
  },
}

const PAGE = 50
const OLD_PAGE = 250
const BATCH = 10
const FINISHED = ['completed', 'canceled', 'duplicate']

/** The Linear servers connected, one per workspace. */
let servers: Server[] = []
/** Which server answered for a team's keys (`DAS`), so it is asked first. */
const homeOf = new Map<string, string>()

// Why the last Linear call failed, for the warning the pane draws.
let failure: string | undefined

export const linearFailure = (): string | undefined => failure

/** Forgets what is connected, so the next read looks again. */
export const forgetLinear = (): void => {
  servers = []
  homeOf.clear()
}

export async function findLinear($: EngineInterface): Promise<Server[]> {
  if (servers.length > 0) return servers
  try {
    const names = new Set((await $.tool.list()).map(tool => tool.name))
    const found = new Map<string, Server>()
    for (const name of names) {
      const at = /^mcp__(.+)__(RetrieveEntities|list_issues)$/.exec(name)
      if (at?.[1] === undefined) continue
      if (at[2] === 'RetrieveEntities') {
        if (names.has(`mcp__${at[1]}__ListIssues`)) found.set(at[1], { name: at[1], kind: 'retrieve' })
        // GitHub servers list issues too; only Linear's also lists milestones.
      } else if (!found.has(at[1]) && names.has(`mcp__${at[1]}__list_milestones`)) {
        found.set(at[1], { name: at[1], kind: 'list' })
      }
    }
    // None found is not kept: a connector may still be connecting.
    servers = [...found.values()]
  } catch {
    // No Linear this time.
  }

  return servers
}

const reasonOf = (said: string): string => said.split('\n')[0]?.slice(0, 140) ?? ''

/** Reads an MCP tool's result as JSON: the first text block that is JSON. */
async function call(
  $: EngineInterface,
  server: Server,
  tool: string,
  args: Record<string, unknown>,
): Promise<unknown> {
  try {
    const answer = await $.mcp.call(server.name, tool, args as never)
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

const prefixOf = (key: string): string | undefined => /^([A-Z][A-Z0-9]*)-\d+$/.exec(key)?.[1]

/** The servers in the order worth asking for a key: the one that knew its team first. */
const orderFor = (all: readonly Server[], key: string): Server[] => {
  const home = homeOf.get(prefixOf(key) ?? '')

  return [...all].sort((a, b) => Number(b.name === home) - Number(a.name === home))
}

const remember = (key: string, server: Server): void => {
  const prefix = prefixOf(key)
  if (prefix !== undefined) homeOf.set(prefix, server.name)
}

/** A windowed text field opens and closes with how many lines it left out. */
const unwindowed = (value: string | undefined): string | undefined =>
  text(value?.replace(/^\[lines? [^\]]*\]\n?/, '').replace(/\n?\[\d+ more lines?\]$/, ''))

const issueOf = (row: Record<string, unknown>): LinearIssue | undefined => {
  const key = text(row.identifier) ?? text(row.id)
  if (key === undefined) return undefined
  const parent = asObject(row.parentIssue)
  const project = asObject(row.project)
  const projectName = named(row.project)
  const milestones = listOf(project.milestones)
    .map(asObject)
    .sort((a, b) => Number(a.sortOrder ?? 0) - Number(b.sortOrder ?? 0))

  return {
    key,
    title: text(row.title) ?? 'untitled',
    description: unwindowed(text(row.description)),
    status: named(row.status) ?? 'Unknown',
    statusType: text(row.statusType) ?? 'backlog',
    url: text(row.url),
    dueDate: text(row.dueDate)?.slice(0, 10),
    createdAt: text(row.createdAt),
    parent: text(row.parentId) ?? text(parent.identifier) ?? text(parent.id),
    milestone: named(row.projectMilestone),
    project:
      projectName === undefined
        ? undefined
        : { id: text(project.id), name: projectName, milestones: namesOf(milestones) },
    labels: namesOf(row.labels),
    links: listOf(row.attachments).flatMap(one => {
      const url = text(asObject(one).url)

      return url === undefined ? [] : [url]
    }),
    children: listOf(row.subIssues).flatMap(one => issueOf(asObject(one)) ?? []),
  }
}

/** Issues come back under `issues`, `nodes`, `entities` or as a bare array. */
const rowsOf = (value: unknown): Record<string, unknown>[] => {
  const holder = asObject(value)
  const list = Array.isArray(value)
    ? value
    : asArray(holder.issues ?? holder.entities ?? holder.nodes ?? holder.data ?? holder.milestones)

  return list.map(asObject).filter(one => Object.keys(one).length > 0)
}

async function retrieve(
  $: EngineInterface,
  server: Server,
  type: 'Issue' | 'Project',
  ids: readonly string[],
  select: Record<string, unknown>,
): Promise<Record<string, unknown>[] | undefined> {
  const answer = await call($, server, 'RetrieveEntities', {
    entities: ids.map(id => ({ type, id })),
    selectByType: { [type]: select },
  })

  return answer === undefined ? undefined : rowsOf(answer)
}

async function oldIssue(
  $: EngineInterface,
  server: Server,
  id: string,
  fields: readonly string[] = ONE_FIELDS,
): Promise<LinearIssue | undefined> {
  return issueOf(asObject(await call($, server, 'get_issue', { id, fields })))
}

async function oldChildren(
  $: EngineInterface,
  server: Server,
  parentId: string,
): Promise<LinearIssue[]> {
  const answer = await call($, server, 'list_issues', { parentId, fields: LIST_FIELDS, limit: 100 })

  return rowsOf(answer)
    .flatMap(one => issueOf(one) ?? [])
    .filter(one => one.parent === parentId)
}

/** One issue with its sub-issues and theirs, as that server gives it. */
async function readTree(
  $: EngineInterface,
  server: Server,
  id: string,
): Promise<LinearIssue | undefined> {
  if (server.kind === 'retrieve') {
    const rows = await retrieve($, server, 'Issue', [id], TREE_SELECT)

    return rows?.[0] === undefined ? undefined : issueOf(rows[0])
  }
  const issue = await oldIssue($, server, id)
  if (issue === undefined) return undefined
  const children: LinearIssue[] = []
  for (const child of await oldChildren($, server, issue.key)) {
    const full = await oldIssue($, server, child.key)
    children.push({
      ...child,
      labels: full?.labels ?? [],
      links: full?.links ?? [],
      children: await oldChildren($, server, child.key),
    })
  }

  return { ...issue, children }
}

/**
 * The ledger a key or id names, with its units. A key that is itself a unit
 * points at its parent, so the whole plan shows.
 */
export async function readLedger($: EngineInterface, id: string): Promise<LinearTree | undefined> {
  failure = undefined
  const all = orderFor(await findLinear($), id)
  for (const server of all) {
    let issue = await readTree($, server, id)
    if (issue === undefined) continue
    remember(issue.key, server)
    if (issue.children.length === 0 && issue.parent !== undefined) {
      issue = (await readTree($, server, issue.parent)) ?? issue
    }
    let milestones = issue.project?.milestones ?? []
    if (server.kind === 'list' && issue.project !== undefined) {
      milestones = namesOf(
        rowsOf(await call($, server, 'list_milestones', { project: issue.project.name })),
      )
    }

    return { issue, milestones }
  }

  return undefined
}

const rowOf = (one: LinearIssue): ProjectIssue => ({
  key: one.key,
  title: one.title,
  status: one.status,
  statusType: one.statusType,
  url: one.url,
  dueDate: one.dueDate,
  createdAt: one.createdAt === undefined ? undefined : Date.parse(one.createdAt) || undefined,
  labels: one.labels,
  ...(one.project === undefined ? {} : { project: one.project.id ?? one.project.name }),
})

/** The issues of these keys, whichever workspace holds each; one not found is left out. */
export async function readIssues(
  $: EngineInterface,
  keys: readonly string[],
): Promise<ProjectIssue[]> {
  const all = await findLinear($)
  const found = new Map<string, ProjectIssue>()
  const byTeam = new Map<string, string[]>()
  for (const key of keys) {
    const team = prefixOf(key) ?? ''
    byTeam.set(team, [...(byTeam.get(team) ?? []), key])
  }
  for (const wanted of byTeam.values()) {
    for (const server of orderFor(all, wanted[0] ?? '')) {
      const missing = wanted.filter(key => !found.has(key))
      if (missing.length === 0) break
      const read: LinearIssue[] = []
      if (server.kind === 'retrieve') {
        for (let at = 0; at < missing.length; at += BATCH) {
          const rows = await retrieve($, server, 'Issue', missing.slice(at, at + BATCH), {
            ...ROW_SELECT,
            project: true,
          })
          read.push(...(rows ?? []).flatMap(one => issueOf(one) ?? []))
        }
      } else {
        for (const key of missing) {
          const one = await oldIssue($, server, key, [...ROW_FIELDS, 'project', 'labels'])
          if (one !== undefined) read.push(one)
        }
      }
      for (const one of read) {
        if (!missing.includes(one.key)) continue
        remember(one.key, server)
        found.set(one.key, rowOf(one))
      }
    }
  }

  return [...found.values()]
}

/** The key of an issue known only by its id. */
export async function keyOfId($: EngineInterface, id: string): Promise<string | undefined> {
  for (const server of await findLinear($)) {
    if (server.kind !== 'retrieve') continue
    const [row] = (await retrieve($, server, 'Issue', [id], ROW_SELECT)) ?? []
    const key = row === undefined ? undefined : issueOf(row)?.key
    if (key !== undefined) return key
  }

  return undefined
}

const PROJECT_ID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i

/**
 * A project's issues due in `[from, to)` and its open ones with no due date.
 * `ref` is an id, a slug or a URL; `near` is a key of the same workspace.
 */
export async function readProject(
  $: EngineInterface,
  ref: string,
  range: { from: string; to: string },
  near?: string,
): Promise<ProjectRead | undefined> {
  failure = undefined
  for (const server of orderFor(await findLinear($), near ?? '')) {
    const read =
      server.kind === 'retrieve'
        ? await newProject($, server, ref, range)
        : await oldProject($, server, ref, range)
    if (read !== undefined) return read
  }

  return undefined
}

/** One page of a project's issues, for one tab. */
async function listRows(
  $: EngineInterface,
  server: Server,
  projectId: string,
  filter: Record<string, unknown>,
  orderBy: string,
): Promise<{ rows: ProjectIssue[]; hasMore: boolean } | undefined> {
  const answer = await call($, server, 'ListIssues', {
    view: { type: 'Project', projectId },
    filter,
    select: ROW_SELECT,
    orderBy,
    limit: PAGE,
  })
  if (answer === undefined) return undefined

  return {
    rows: rowsOf(answer).flatMap(one => issueOf(one) ?? []).map(rowOf),
    hasMore: asObject(asObject(answer).page).hasMore === true,
  }
}

async function newProject(
  $: EngineInterface,
  server: Server,
  ref: string,
  range: { from: string; to: string },
): Promise<ProjectRead | undefined> {
  const held = (await retrieve($, server, 'Project', [ref], { name: true, url: true }))?.[0]
  const id = text(held?.id)
  if (held === undefined || id === undefined) return undefined
  // The upper bound of `$within` is exclusive.
  const due = await listRows($, server, id, { dueDate: { $within: [range.from, range.to] } }, 'updatedAt')
  if (due === undefined) return undefined
  const undated = await listRows(
    $,
    server,
    id,
    { dueDate: { $is: 'missing' }, statusType: { $not: FINISHED } },
    'createdAt',
  )
  if (undated === undefined) return undefined

  return {
    id,
    name: text(held.name) ?? ref,
    url: text(held.url),
    due: due.rows,
    undated: undated.rows,
    hasMoreDue: due.hasMore,
    hasMoreUndated: undated.hasMore,
  }
}

/** The older connector has no due-date filter: one long page is read and split here. */
async function oldProject(
  $: EngineInterface,
  server: Server,
  ref: string,
  range: { from: string; to: string },
): Promise<ProjectRead | undefined> {
  // It takes a name, an id or a slug, but not a URL.
  const project = /\/project\/([^/?#]+)/.exec(ref)?.[1] ?? ref
  const answer = await call($, server, 'list_issues', {
    project,
    fields: ROW_FIELDS,
    limit: OLD_PAGE,
  })
  if (answer === undefined) return undefined
  const rows = rowsOf(answer).flatMap(one => issueOf(one) ?? []).map(rowOf)
  const hasMore = asObject(answer).hasNextPage === true

  return {
    id: project,
    name: PROJECT_ID.test(project) ? 'Project' : project,
    due: rows.filter(
      one => one.dueDate !== undefined && one.dueDate >= range.from && one.dueDate < range.to,
    ),
    undated: rows.filter(one => one.dueDate === undefined && !FINISHED.includes(one.statusType)),
    hasMoreDue: hasMore,
    hasMoreUndated: hasMore,
  }
}
