import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type {
  Deploy,
  DeployStatus,
  Filters,
  IssuesState,
  OpenRow,
  BlockerAnswer,
  PlanBlocker,
  PlanState,
  PlanSub,
  PlanUnit,
  ProjectIssue,
  PullRequest,
  WorkedIssue,
} from '../types'
import {
  commentedOn,
  dayLabel,
  noteWorked,
  projectIn,
  splitIssues,
  weekLabel,
  weekOf,
  workedIn,
} from './issues'
import { findLinear, keyOfId, linearFailure, readIssues, readProject } from './linear'
import { clip, PR_ICON, prMark, prRefsIn, readPr, repoLabels, shownPrs } from './prs'

import { PR_COMMAND, prReposIn, reposFromCommand } from './repos'
import {
  alignWork,
  blockedUnits,
  blockersIn,
  actionsIn,
  isBlocked,
  ledgerHintIn,
  ledgerOf,
  loadPlan,
  mergeWork,
  planInMessages,
  workIn,
  workTitleIn,
} from './plan'

const LIVE = 'deploys'
const WEEK = 'deploys-week'
const UNDATED = 'deploys-undated'
const DONE = 'deploys-done'
const TITLE = 'Execution Plan'
const TABS = [LIVE, WEEK, UNDATED, DONE] as const
const IDLE_MS = 30_000
const BUSY_MS = 8_000
const PUSH_MS = 5_000
const SEEN_AFTER_MS = 900_000
const ACCENT = '#7B80FF'
// In progress: a turning arc over a faint ring, where a surface draws SVG.
export const SPINNER = `<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="${ACCENT}" stroke-width="2"><circle cx="6" cy="6" r="4.5" stroke-opacity="0.25"/><path d="M6 1.5a4.5 4.5 0 0 1 4.5 4.5" stroke-linecap="round"><animateTransform attributeName="transform" type="rotate" from="0 6 6" to="360 6 6" dur="0.9s" repeatCount="indefinite"/></path></svg>`
// The environment name's colour: dev white, staging pink, production a light
// blue that reads on the dark pane.
const ENV_DOT = { dev: '#FFFFFF', stg: '#FF69B4', prd: '#8A92FF' } as const
const KEEP = 200
const BACKFILL_MS = 300_000
const BACKFILL_ROWS = 3
// 40 sites every 8 seconds stays under Netlify's 500 requests a minute.
const NETLIFY_SITES = 40
const LOG_LINES = 8
// Finished builds kept in sight under the plan; the Done tab has them all.
const RECENT = 10
// Issues listed before More.
const ISSUES_SHOWN = 8
// Worked issues asked about, the newest first: three calls at most.
const WORKED_READ = 30
const ISSUES_EVERY_MS = 60_000
// A written issue reaches Linear's lists a moment later.
const ISSUES_AFTER_MS = 5_000
const ISSUE_WRITE = /__(?:CreateIssue|UpdateIssue|BulkUpdateIssue|save_issue)$/
const PROJECT_FILE = '.claude/linear-project.json'
// The key its button holds among the replies sent.
const SETUP = 'setup:linear-project'
const CALL_MS = 12_000
// A directory with no remote yet is asked again this often.
const REPO_RETRY_MS = 60_000

// Bump a shape tag when that value's fields change: it declines what an
// earlier version of this code stored, which outlives a reload.
const deploys = atom({ plugin: 'dashone-community', key: 'deploys' } as const, [], {
  shape: 'deploys-4',
})
const tokens = atom(
  { plugin: 'dashone-community', key: 'tokens' } as const,
  { vercel: false, netlify: false, github: false },
  { shape: 'tokens-2' },
)
const filters = atom(
  { plugin: 'dashone-community', key: 'filters' } as const,
  { provider: 'all', project: 'all', status: 'all' },
  { shape: 'filters-1' },
)
const opened = atom({ plugin: 'dashone-community', key: 'opened' } as const, null, {
  shape: 'opened-1',
})
const polledAt = atom({ plugin: 'dashone-community', key: 'polledAt' } as const, 0, {
  shape: 'polledAt-1',
})
const plan = atom(
  { plugin: 'dashone-community', key: 'plan' } as const,
  { units: [], phases: [], readAt: 0, isLoading: false },
  { shape: 'plan-3' },
)
// The session's tasks, kept so compacting the conversation loses none.
const work = atom({ plugin: 'dashone-community', key: 'work' } as const, [], {
  shape: 'work-1',
})
const planText = atom({ plugin: 'dashone-community', key: 'planText' } as const, '', {
  shape: 'planText-1',
})
// True once the person names a ledger by hand: it holds until a newer plan.
const isPinned = atom({ plugin: 'dashone-community', key: 'isPinned' } as const, false, {
  shape: 'isPinned-1',
})
const openUnit = atom({ plugin: 'dashone-community', key: 'openUnit' } as const, null, {
  shape: 'openUnit-1',
})
const openBlocker = atom({ plugin: 'dashone-community', key: 'openBlocker' } as const, null, {
  shape: 'openBlocker-1',
})
// Blockers already announced with a toast, so each is said once.
const seenBlockers = atom({ plugin: 'dashone-community', key: 'seenBlockers' } as const, [], {
  shape: 'seenBlockers-1',
})
// The reply sent from each blocker's buttons, by its key, until the turn it started ends.
const sentAnswers = atom({ plugin: 'dashone-community', key: 'sentAnswers' } as const, {}, {
  shape: 'sentAnswers-1',
})
// Directories the session was told about after it started, and the
// repositories every session directory points at.
const dirs = atom({ plugin: 'dashone-community', key: 'dirs' } as const, [], {
  shape: 'dirs-1',
})
const repos = atom({ plugin: 'dashone-community', key: 'repos' } as const, [], {
  shape: 'repos-1',
})
// Repositories the session works on beyond its directories: named by its
// `gh` commands (`-R`, `gh api repos/…`) or by the pull requests they touch.
const touched = atom({ plugin: 'dashone-community', key: 'touched' } as const, [], {
  shape: 'touched-1',
})
// Pull requests the session named or works on, with their last read state.
const prs = atom({ plugin: 'dashone-community', key: 'prs' } as const, [], {
  shape: 'prs-1',
})

const NO_ISSUES: IssuesState = {
  due: [],
  undated: [],
  others: [],
  hasMoreDue: false,
  hasMoreUndated: false,
  readAt: 0,
  isLoading: false,
}
// The Linear project's issues, as the This week and No date tabs draw them.
const issues = atom({ plugin: 'dashone-community', key: 'issues' } as const, NO_ISSUES, {
  shape: 'issues-2',
})
// What the session worked on, kept so compacting the conversation loses none.
const worked = atom({ plugin: 'dashone-community', key: 'worked' } as const, [], {
  shape: 'worked-2',
})
// The lists showing every row: `week`, `undated`.
const openIssues = atom({ plugin: 'dashone-community', key: 'openIssues' } as const, [], {
  shape: 'openIssues-1',
})

// Module state: starts over on every reload, so no token outlives the code
// that read it and no stale poll loop keeps running after an edit.
let generation = 0
const held: { vercel?: string; netlify?: string; github?: string } = {}
const prByBranch = new Map<string, number>()
// The last rows read for a project that the recent page leaves out.
const quietProjects = new Map<string, { at: number; rows: Record<string, unknown>[] }>()
let cwdHeld = '.'
let issuesTriedAt = 0
let isReadingIssues = false
// Asked for again while a read was running.
let isIssuesStale = false
// A directory's repository, `null` when it had none at `at`: a repository
// found stays, a missing one is asked for again later.
const repoByDir = new Map<string, { slug: string | null; at: number }>()

const TONE: Record<DeployStatus, string> = {
  building: 'warning',
  ready: 'success',
  error: 'error',
  canceled: 'inactive',
}

const PROVIDERS: Filters['provider'][] = ['all', 'vercel', 'netlify', 'github']
const STATUSES: Filters['status'][] = [
  'all',
  'building',
  'error',
  'ready',
  'canceled',
]

const VERCEL_STATUS: Record<string, DeployStatus> = {
  READY: 'ready',
  ERROR: 'error',
  CANCELED: 'canceled',
  DELETED: 'canceled',
  BUILDING: 'building',
  QUEUED: 'building',
  INITIALIZING: 'building',
  // Vercel never builds a BLOCKED deployment on its own (paused project,
  // author outside the team): it is terminal, not running.
  BLOCKED: 'canceled',
}

const NETLIFY_STATUS: Record<string, DeployStatus> = {
  ready: 'ready',
  error: 'error',
  skipped: 'canceled',
  rejected: 'canceled',
  new: 'building',
  pending_review: 'building',
  accepted: 'building',
  building: 'building',
  enqueued: 'building',
  retrying: 'building',
  processing: 'building',
  processed: 'building',
  uploading: 'building',
  uploaded: 'building',
  preparing: 'building',
  prepared: 'building',
}

/**
 * A provider state this pane does not know is treated as finished
 * (`canceled`), never as running: an unknown state left as `building` keeps
 * a spinner and an ever-growing timer on a deploy that will never move.
 */
export const vercelStatus = (state: unknown): DeployStatus =>
  VERCEL_STATUS[String(state)] ?? 'canceled'

export const netlifyStatus = (state: unknown): DeployStatus =>
  NETLIFY_STATUS[String(state)] ?? 'canceled'

const GITHUB_STATUS: Record<string, DeployStatus> = {
  QUEUED: 'building',
  PENDING: 'building',
  WAITING: 'building',
  IN_PROGRESS: 'building',
  SUCCESS: 'ready',
  ACTIVE: 'ready',
  INACTIVE: 'ready',
  ERROR: 'error',
  FAILURE: 'error',
  ABANDONED: 'canceled',
  DESTROYED: 'canceled',
}
// A deployment that never got a status stops counting as running after this.
const GITHUB_NO_STATUS_MS = 3_600_000

/** A GitHub deployment state; an unknown one counts as finished, like the others. */
export const githubStatus = (state: unknown): DeployStatus =>
  GITHUB_STATUS[String(state)] ?? 'canceled'

/** The environments GitHub deployments are named for that are not production. */
const GITHUB_NON_PROD = /^(?:dev|development|stg|staging|test|testing|qa|preview|sandbox)(?:$|[-_.])/i

const ago = (ms: number): string => {
  const s = Math.max(0, Math.round(ms / 1000))
  if (s < 60) return `${s}s`
  const m = Math.round(s / 60)
  if (m < 60) return `${m}m`
  const h = Math.round(m / 60)

  return h < 24 ? `${h}h` : `${Math.round(h / 24)}d`
}

/** A duration in its two largest units: `45s`, `1m 02s`, `2h 05m`, `3d 04h`. */
export const took = (ms: number | undefined): string | undefined => {
  if (ms === undefined || ms <= 0) return undefined
  const s = Math.round(ms / 1000)
  const two = (n: number): string => String(n).padStart(2, '0')
  if (s < 60) return `${s}s`
  if (s < 3_600) return `${Math.floor(s / 60)}m ${two(s % 60)}s`
  if (s < 86_400) {
    return `${Math.floor(s / 3_600)}h ${two(Math.floor((s % 3_600) / 60))}m`
  }

  return `${Math.floor(s / 86_400)}d ${two(Math.floor((s % 86_400) / 3_600))}h`
}

const subject = (text: string | undefined): string | undefined => {
  if (typeof text !== 'string') return undefined
  const line = (text.split('\n')[0] ?? '').trim().slice(0, 80)

  return line.length > 0 ? line : undefined
}

const join = (parts: (string | undefined)[]): string =>
  parts.filter((part): part is string => typeof part === 'string').join(' · ')

const cycle = <T,>(list: readonly T[], now: T): T => {
  const at = list.indexOf(now)

  return list[(at + 1) % list.length] as T
}

const passes = (one: Deploy, by: Filters): boolean =>
  (by.provider === 'all' || one.provider === by.provider) &&
  (by.project === 'all' || one.project === by.project) &&
  (by.status === 'all' || one.status === by.status)

const isBad = (line: string): boolean =>
  /error|failed|fatal|cannot|unable|exit code/i.test(line)

/** Runs a command and resolves its stdout, or undefined for any failure. */
const quiet = async (
  $: EngineInterface,
  argv: string[],
): Promise<string | undefined> => {
  try {
    const ran = await $.process.run(argv, { timeoutMs: CALL_MS })
    const text = ran.exitCode === 0 ? ran.stdout.trim() : ''

    return text.length > 0 ? text : undefined
  } catch {
    return undefined
  }
}

/**
 * Doppler is an opt-in fallback: it is read only when the person names a
 * project in `DEPLOYS_PANE_DOPPLER_PROJECT` (config in
 * `DEPLOYS_PANE_DOPPLER_CONFIG`, `dev` by default).
 */
const dopplerToken = async (
  $: EngineInterface,
  name: string,
): Promise<string | undefined> => {
  const project = await $.env.get('DEPLOYS_PANE_DOPPLER_PROJECT')
  if (project === undefined || project.length === 0) return undefined
  const config = (await $.env.get('DEPLOYS_PANE_DOPPLER_CONFIG')) || 'dev'

  return quiet($, [
    'doppler',
    'secrets',
    'get',
    name,
    '--project',
    project,
    '--config',
    config,
    '--plain',
  ])
}

const vercelToken = async (
  $: EngineInterface,
): Promise<string | undefined> => {
  if (held.vercel !== undefined) return held.vercel
  const found =
    (await $.env.get('VERCEL_TOKEN')) ??
    (await dopplerToken($, 'VERCEL_TOKEN'))
  if (found !== undefined) held.vercel = found

  return found
}

const netlifyToken = async (
  $: EngineInterface,
): Promise<string | undefined> => {
  if (held.netlify !== undefined) return held.netlify
  const found =
    (await $.env.get('NETLIFY_AUTH_TOKEN')) ??
    (await dopplerToken($, 'NETLIFY_AUTH_TOKEN'))
  if (found !== undefined) held.netlify = found

  return found
}

/**
 * Reads JSON from a provider. The token rides the Authorization header and is
 * never returned, logged or drawn: a failure resolves undefined, status only.
 */
const getJson = async (
  $: EngineInterface,
  url: string,
  token: string,
): Promise<unknown> => {
  try {
    const res = await $.http.fetch(url, {
      headers: { authorization: `Bearer ${token}`, accept: 'application/json' },
    })
    if (!res.ok) return undefined

    return JSON.parse(res.text) as unknown
  } catch {
    return undefined
  }
}

const asRows = (value: unknown): Record<string, unknown>[] =>
  Array.isArray(value) ? (value as Record<string, unknown>[]) : []

const str = (value: unknown): string | undefined =>
  typeof value === 'string' && value.length > 0 ? value : undefined

const num = (value: unknown): number | undefined => {
  const parsed = Number(value)

  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
}

/** `owner/name`, lower case, from any git remote or repository URL. */
export const slugOf = (url: string | undefined): string | undefined => {
  const found = url?.trim().match(/[:/]([^/:]+)\/([^/]+?)(?:\.git)?\/?$/)

  return found === undefined || found === null
    ? undefined
    : `${found[1]}/${found[2]}`.toLowerCase()
}

/** The directories listed under the system prompt's working-directory lines. */
export const dirsInPrompt = (text: string): string[] => {
  const found: string[] = []
  let isListing = false
  for (const line of text.split('\n')) {
    const head = /(?:primary |additional )?working director(?:y|ies):\s*(.*)$/i.exec(line)
    if (head !== null) {
      const inline = head[1]?.trim() ?? ''
      if (inline.startsWith('/')) found.push(inline)
      isListing = /additional/i.test(line)
      continue
    }
    const item = /^\s+(?:-\s+)?(\/.+?)\s*$/.exec(line)
    if (isListing && item?.[1] !== undefined) found.push(item[1])
    else isListing = false
  }

  return found
}

const words = (part: string): string[] =>
  (part.match(/"[^"]*"|'[^']*'|\S+/g) ?? []).map(word => word.replace(/^(['"])(.*)\1$/, '$2'))

/** `dir` as an absolute path; undefined when nothing here can resolve it. */
const resolveDir = (dir: string, cwd: string): string | undefined => {
  if (dir.startsWith('~') || (!dir.startsWith('/') && !cwd.startsWith('/'))) return undefined
  const out: string[] = []
  for (const part of (dir.startsWith('/') ? dir : `${cwd}/${dir}`).split('/')) {
    if (part === '' || part === '.') continue
    if (part === '..') out.pop()
    else out.push(part)
  }

  return `/${out.join('/')}`
}

/** The arguments that are neither a flag nor the value of one in `valued`. */
const positional = (args: string[], valued: readonly string[]): string[] => {
  const out: string[] = []
  for (let at = 0; at < args.length; at += 1) {
    const arg = args[at] as string
    if (arg === '--') return [...out, ...args.slice(at + 1)]
    if (!arg.startsWith('-')) out.push(arg)
    else if (valued.includes(arg)) at += 1
  }

  return out
}

/** The value of the first of `names` given, as `--flag value` or `--flag=value`. */
const flagValue = (args: string[], names: readonly string[]): string | undefined => {
  for (let at = 0; at < args.length; at += 1) {
    const arg = args[at] as string
    if (names.includes(arg)) return args[at + 1]
    const eq = arg.indexOf('=')
    if (eq > 0 && names.includes(arg.slice(0, eq))) return arg.slice(eq + 1)
  }

  return undefined
}

const repoName = (source: string): string | undefined => {
  const name = source.replace(/\/+$/, '').split(/[/:]/).pop()?.replace(/\.git$/, '')

  return name === undefined || name.length === 0 ? undefined : name
}

const GIT_CLONE_VALUED = [
  '-b', '--branch', '--depth', '-o', '--origin', '-u', '--upload-pack', '--reference',
  '--reference-if-able', '--separate-git-dir', '-j', '--jobs', '--filter', '-c', '--config',
  '--template', '--shallow-since', '--shallow-exclude', '--bundle-uri',
]
const GIT_INIT_VALUED = ['-b', '--initial-branch', '--template', '--separate-git-dir', '--object-format']
const GH_CREATE_VALUED = [
  '-d', '--description', '-h', '--homepage', '-t', '--team', '-p', '--template',
  '-g', '--gitignore', '-l', '--license', '-r', '--remote', '-s', '--source',
]

/**
 * The directories a shell command makes into a repository or points at a
 * remote: a clone, an init, a `gh repo create`, a `git remote add`.
 */
export const dirsFromCommand = (command: string, cwd: string): string[] => {
  const found: string[] = []
  const add = (dir: string | undefined, base: string): void => {
    const full = dir === undefined ? undefined : resolveDir(dir, base)
    if (full !== undefined && !found.includes(full)) found.push(full)
  }
  let base = cwd
  for (const part of command.split(/&&|\|\||[;\n|]/)) {
    const all = words(part)
    // `FOO=bar git clone …`: the assignments are not the command.
    while (all.length > 0 && /^\w+=/.test(all[0] as string)) all.shift()
    const [head, ...args] = all
    if (head === 'cd') {
      base = (args[0] === undefined ? undefined : resolveDir(args[0], base)) ?? base
      continue
    }
    if (head === 'git') {
      let at = base
      while (args[0] === '-C' || args[0] === '-c') {
        if (args[0] === '-C' && args[1] !== undefined) at = resolveDir(args[1], at) ?? at
        args.splice(0, 2)
      }
      const [verb, ...rest] = args
      if (verb === 'clone') {
        const [source, dest] = positional(rest, GIT_CLONE_VALUED)
        if (source !== undefined) add(dest ?? repoName(source), at)
      } else if (verb === 'init') {
        add(positional(rest, GIT_INIT_VALUED)[0] ?? '.', at)
      } else if (verb === 'remote' && (rest[0] === 'add' || rest[0] === 'set-url')) {
        add('.', at)
      }
      continue
    }
    if (head !== 'gh' || args[0] !== 'repo') continue
    const rest = args.slice(2)
    if (args[1] === 'clone') {
      // What follows `--` goes to git, not to gh.
      const end = rest.indexOf('--')
      const [source, dest] = positional(end < 0 ? rest : rest.slice(0, end), ['-u', '--upstream-remote-name'])
      if (source !== undefined) add(dest ?? repoName(source), base)
    } else if (args[1] === 'create') {
      const source = flagValue(rest, ['-s', '--source'])
      if (source !== undefined) add(source, base)
      else if (rest.includes('--clone') || rest.includes('-c')) {
        const name = positional(rest, GH_CREATE_VALUED)[0]
        if (name !== undefined) add(repoName(name), base)
      }
    }
  }

  return found
}

/** The repositories of the session's directories. */
// What each directory's `.claude/related-repos.json` held when last read.
const relatedByDir = new Map<string, { repos: string[]; at: number }>()

/**
 * `owner/name` entries, lower case and without repeats; anything that is not
 * that shape is dropped.
 */
export const repoList = (value: unknown): string[] => {
  const raw = Array.isArray(value) ? value : []
  const found = new Set<string>()
  for (const entry of raw) {
    if (typeof entry !== 'string') continue
    const slug = entry.trim().toLowerCase()
    if (/^[a-z0-9_.-]+\/[a-z0-9_.-]+$/.test(slug)) found.add(slug)
  }

  return [...found]
}

/** The repositories a directory names in `.claude/related-repos.json`; none for any failure. */
const relatedRepos = async ($: EngineInterface, dir: string, now: number): Promise<string[]> => {
  const held = relatedByDir.get(dir)
  if (held !== undefined && now - held.at < REPO_RETRY_MS) return held.repos
  let repos: string[] = []
  try {
    const text = await $.fs.read(`${dir.replace(/\/+$/, '')}/.claude/related-repos.json`)
    repos = repoList(JSON.parse(text))
  } catch {
    // Missing or not JSON: this directory names no related repository.
  }
  relatedByDir.set(dir, { repos, at: now })

  return repos
}

const sessionRepos = async ($: EngineInterface): Promise<string[]> => {
  const all = new Set<string>(await read($, dirs))
  if (cwdHeld !== '.') all.add(cwdHeld)
  try {
    const settings = await $.settings.read()
    const extra = (settings as { permissions?: { additionalDirectories?: unknown } })
      .permissions?.additionalDirectories
    if (Array.isArray(extra)) {
      for (const dir of extra) if (typeof dir === 'string') all.add(dir)
    }
  } catch {
    // No settings to read; the other sources still count.
  }

  const now = await $.clock.now()
  const found = new Set<string>()
  for (const dir of all) {
    let held = repoByDir.get(dir)
    // A new repository gets its remote later: a miss is asked again.
    if (held === undefined || (held.slug === null && now - held.at >= REPO_RETRY_MS)) {
      held = {
        slug: slugOf(await quiet($, ['git', '-C', dir, 'remote', 'get-url', 'origin'])) ?? null,
        at: now,
      }
      repoByDir.set(dir, held)
    }
    if (held.slug !== null) {
      found.add(held.slug)
      for (const related of await relatedRepos($, dir, now)) found.add(related)
    }
  }
  for (const slug of await read($, touched)) found.add(slug)
  for (const one of await read($, prs)) found.add(one.repo)

  return [...found].sort()
}

/**
 * The session's own deployments; every one of them when the session has no
 * repository with a deployment.
 */
const inScope = (rows: Deploy[], mine: readonly string[]): Deploy[] => {
  const own = rows.filter(one => one.repo !== undefined && mine.includes(one.repo))

  return own.length > 0 ? own : rows
}

/** Vercel does not always carry the PR on a deployment; GitHub always does. */
const resolvePr = async (
  $: EngineInterface,
  repo: string,
  branch: string,
): Promise<number | undefined> => {
  const at = `${repo}#${branch}`
  const hit = prByBranch.get(at)
  if (hit !== undefined) return hit === 0 ? undefined : hit
  const out = await quiet($, [
    'gh',
    'pr',
    'list',
    '--repo',
    repo,
    '--head',
    branch,
    '--state',
    'all',
    '--limit',
    '1',
    '--json',
    'number',
  ])
  let found: number | undefined
  if (out !== undefined) {
    try {
      found = num(asRows(JSON.parse(out))[0]?.number)
    } catch {
      found = undefined
    }
  }
  prByBranch.set(at, found ?? 0)

  return found
}

const fromVercel = async (
  $: EngineInterface,
  token: string,
  mine: readonly string[],
): Promise<Deploy[]> => {
  const scopes: (string | undefined)[] = [undefined]
  const teams = await getJson($, 'https://api.vercel.com/v2/teams?limit=20', token)
  for (const team of asRows((teams as { teams?: unknown })?.teams)) {
    const id = str(team.id)
    if (id !== undefined) scopes.push(id)
  }

  const now = await $.clock.now()
  const out: Deploy[] = []
  for (const teamId of scopes) {
    const scope = teamId === undefined ? '' : `&teamId=${teamId}`
    const page = await getJson(
      $,
      `https://api.vercel.com/v6/deployments?limit=100${scope}`,
      token,
    )
    const found = asRows((page as { deployments?: unknown })?.deployments)

    // A busy project fills the recent page by itself. Every other project is
    // read on its own, now and then: a new build there shows in the page above.
    const shown = new Set(found.map(row => str(row.name)))
    const listed = await getJson(
      $,
      `https://api.vercel.com/v9/projects?limit=100${scope}`,
      token,
    )
    const linked = new Map<string, string>()
    for (const project of asRows((listed as { projects?: unknown })?.projects)) {
      const link = (project.link ?? {}) as Record<string, unknown>
      const owner = str(link.org)
      const name = str(project.name)
      const source = str(link.repo)
      if (name !== undefined && owner !== undefined && source !== undefined) {
        linked.set(name, `${owner}/${source}`.toLowerCase())
      }
      const projectId = str(project.id)
      if (projectId === undefined || shown.has(str(project.name))) continue
      let held = quietProjects.get(projectId)
      // A session repository's project is read on every poll: its first
      // build must not wait out the backfill.
      const isMine = name !== undefined && mine.includes(linked.get(name) ?? '')
      if (held === undefined || isMine || now - held.at >= BACKFILL_MS) {
        const own = await getJson(
          $,
          `https://api.vercel.com/v6/deployments?projectId=${projectId}&limit=${BACKFILL_ROWS}${scope}`,
          token,
        )
        if (own !== undefined) {
          held = { at: now, rows: asRows((own as { deployments?: unknown }).deployments) }
          quietProjects.set(projectId, held)
        }
      }
      found.push(...(held?.rows ?? []))
    }

    for (const row of found) {
      const id = str(row.uid)
      if (id === undefined) continue
      const meta = (row.meta ?? {}) as Record<string, unknown>
      const status = vercelStatus(row.state)
      const createdAt = num(row.created) ?? num(row.buildingAt) ?? 0
      const finishedAt = status === 'building' ? undefined : num(row.ready)
      const org = str(meta.githubOrg)
      const repo = str(meta.githubRepo)
      const branch = str(meta.githubCommitRef)
      const sha = str(meta.githubCommitSha)
      const inspector = str(row.inspectorUrl)
      const slug = org === undefined || repo === undefined ? undefined : `${org}/${repo}`
      const prNumber =
        num(meta.githubPrId) ??
        (slug !== undefined && branch !== undefined
          ? await resolvePr($, slug, branch)
          : undefined)

      out.push({
        key: `vercel:${id}`,
        provider: 'vercel',
        id,
        project: str(row.name) ?? 'unknown',
        env: row.target === 'production' ? 'production' : 'preview',
        status,
        repo: slug?.toLowerCase() ?? linked.get(str(row.name) ?? ''),
        branch,
        sha: sha === undefined ? undefined : sha.slice(0, 7),
        message: subject(str(meta.githubCommitMessage)),
        author:
          str(meta.githubCommitAuthorName) ??
          str((row.creator as { username?: unknown } | undefined)?.username),
        prNumber,
        prUrl:
          prNumber === undefined || slug === undefined
            ? undefined
            : `https://github.com/${slug}/pull/${prNumber}`,
        createdAt,
        finishedAt,
        durationMs:
          finishedAt === undefined ? undefined : Math.max(0, finishedAt - createdAt),
        siteUrl: str(row.url) === undefined ? undefined : `https://${str(row.url)}`,
        pipelineUrl: inspector,
        projectUrl: inspector?.replace(/\/[^/]+$/, ''),
        teamId,
        isSeen: false,
      })
    }
  }

  return out
}

/** Whether `gh` is signed in; it is the only credential GitHub deployments use. */
const githubReady = async ($: EngineInterface): Promise<boolean> => {
  if (held.github !== undefined) return true
  const login = await quiet($, ['gh', 'api', 'user', '--jq', '.login'])
  if (login !== undefined) held.github = login

  return login !== undefined
}

const GITHUB_DEPLOYS_QUERY = `query($owner:String!,$name:String!){repository(owner:$owner,name:$name){deployments(first:10,orderBy:{field:CREATED_AT,direction:DESC}){nodes{databaseId environment createdAt ref{name} commit{abbreviatedOid messageHeadline author{name}} creator{login} latestStatus{state logUrl environmentUrl updatedAt}}}}}`

/**
 * The GitHub deployments of the repositories, through `gh`: the session's own
 * plus those named in `DEPLOYS_PANE_GITHUB_REPOS`. A repository whose deploy
 * jobs declare an `environment:` has them; a diff-only run makes none.
 */
const fromGithubDeploys = async (
  $: EngineInterface,
  mine: readonly string[],
  now: number,
): Promise<Deploy[]> => {
  const named = ((await $.env.get('DEPLOYS_PANE_GITHUB_REPOS')) ?? '')
    .split(',')
    .map(one => one.trim().toLowerCase())
  const slugs = [...new Set([...mine, ...named])].filter(one =>
    /^[\w.-]+\/[\w.-]+$/.test(one),
  )

  const out: Deploy[] = []
  for (const slug of slugs) {
    const [owner, name] = slug.split('/') as [string, string]
    const raw = await quiet($, [
      'gh',
      'api',
      'graphql',
      '-f',
      `query=${GITHUB_DEPLOYS_QUERY}`,
      '-F',
      `owner=${owner}`,
      '-F',
      `name=${name}`,
    ])
    if (raw === undefined) continue
    let nodes: Record<string, unknown>[] = []
    try {
      const data = JSON.parse(raw) as {
        data?: { repository?: { deployments?: { nodes?: unknown } } }
      }
      nodes = asRows(data.data?.repository?.deployments?.nodes)
    } catch {
      continue
    }

    for (const row of nodes) {
      const id = num(row.databaseId)
      if (id === undefined) continue
      const last = (row.latestStatus ?? {}) as Record<string, unknown>
      const createdAt = Date.parse(String(row.createdAt ?? '')) || 0
      const hasStatus = str(last.state) !== undefined
      const status: DeployStatus = hasStatus
        ? githubStatus(last.state)
        : now - createdAt > GITHUB_NO_STATUS_MS
          ? 'canceled'
          : 'building'
      const environment = str(row.environment) ?? 'deploy'
      const logUrl = str(last.logUrl)
      const commit = (row.commit ?? {}) as Record<string, unknown>
      const finishedAt =
        status === 'building'
          ? undefined
          : Date.parse(String(last.updatedAt ?? '')) || undefined

      out.push({
        key: `github:${id}`,
        provider: 'github',
        id: String(id),
        project: `${name}-${environment}`,
        env: GITHUB_NON_PROD.test(environment) ? 'preview' : 'production',
        status,
        repo: slug,
        branch: str((row.ref as { name?: unknown } | null)?.name),
        sha: str(commit.abbreviatedOid)?.slice(0, 7),
        message: subject(str(commit.messageHeadline)),
        author:
          str((commit.author as { name?: unknown } | null)?.name) ??
          str((row.creator as { login?: unknown } | null)?.login),
        createdAt,
        finishedAt,
        durationMs:
          finishedAt === undefined ? undefined : Math.max(0, finishedAt - createdAt),
        siteUrl: str(last.environmentUrl),
        pipelineUrl: logUrl,
        projectUrl: `https://github.com/${slug}/deployments`,
        runId: logUrl?.match(/\/actions\/runs\/(\d+)/)?.[1],
        isSeen: false,
      })
    }
  }

  return out
}

const fromNetlify = async (
  $: EngineInterface,
  token: string,
  mine: readonly string[],
): Promise<Deploy[]> => {
  const repoOf = (site: Record<string, unknown>): string | undefined =>
    slugOf(str((site.build_settings as { repo_url?: unknown } | undefined)?.repo_url))
  const isMine = (site: Record<string, unknown>): boolean => mine.includes(repoOf(site) ?? '')
  const known = asRows(
    await getJson(
      $,
      'https://api.netlify.com/api/v1/sites?filter=all&per_page=100',
      token,
    ),
  )
    .filter(site => str(site.id) !== undefined)
    .sort(
      (a, b) =>
        Date.parse(String(b.updated_at ?? 0)) - Date.parse(String(a.updated_at ?? 0)),
    )
  // The session's own sites always; the cut applies to the rest.
  const sites = [
    ...known.filter(isMine),
    ...known.filter(site => !isMine(site)).slice(0, NETLIFY_SITES),
  ]

  const out: Deploy[] = []
  for (const site of sites) {
    const siteId = str(site.id)
    if (siteId === undefined) continue
    const rows = asRows(
      await getJson(
        $,
        `https://api.netlify.com/api/v1/sites/${siteId}/deploys?per_page=5`,
        token,
      ),
    )
    for (const row of rows) {
      const id = str(row.id)
      if (id === undefined) continue
      // Netlify files a build it canceled itself under `error`.
      const isCanceled = /canceled build/i.test(str(row.error_message) ?? '')
      const status = isCanceled
        ? 'canceled'
        : netlifyStatus(row.state)
      const createdAt = Date.parse(String(row.created_at ?? '')) || 0
      const finishedAt =
        status === 'building'
          ? undefined
          : Date.parse(String(row.published_at ?? row.updated_at ?? '')) || undefined
      const commitUrl = str(row.commit_url)
      const slug = commitUrl?.match(/github\.com\/([^/]+\/[^/]+)\//)?.[1]
      const prNumber = num(row.review_id)
      const adminUrl = str(site.admin_url) ?? str(row.admin_url)
      const seconds = num(row.deploy_time)

      out.push({
        key: `netlify:${id}`,
        provider: 'netlify',
        id,
        project: str(site.name) ?? str(row.name) ?? 'unknown',
        env: row.context === 'production' ? 'production' : 'preview',
        status,
        repo: repoOf(site) ?? slug?.toLowerCase(),
        branch: str(row.branch),
        sha: str(row.commit_ref)?.slice(0, 7),
        message: subject(str(row.title)),
        author: str(row.committer),
        prNumber,
        prUrl:
          prNumber === undefined || slug === undefined
            ? undefined
            : `https://github.com/${slug}/pull/${prNumber}`,
        createdAt,
        finishedAt,
        durationMs:
          seconds !== undefined
            ? seconds * 1000
            : finishedAt === undefined
              ? undefined
              : Math.max(0, finishedAt - createdAt),
        siteUrl: str(row.deploy_ssl_url) ?? str(row.ssl_url),
        pipelineUrl: adminUrl === undefined ? undefined : `${adminUrl}/deploys/${id}`,
        projectUrl: adminUrl,
        siteId,
        isSeen: false,
      })
    }
  }

  return out
}

/**
 * Folds a fresh list into the one held: carries `isSeen` across, and reports
 * the builds that reached a terminal status since the last poll.
 */
export const merge = (
  before: Deploy[],
  fresh: Deploy[],
  now: number,
): { rows: Deploy[]; justFinished: Deploy[] } => {
  const was = new Map(before.map(one => [one.key, one]))
  const justFinished: Deploy[] = []
  // One deployment can come back under two scopes; keep the first copy only.
  const once = [...new Map(fresh.map(one => [one.key, one])).values()]
  const rows = once.map(one => {
    const old = was.get(one.key)
    const endedAt = one.finishedAt ?? one.createdAt

    if (old !== undefined && old.status === 'building' && one.status !== 'building') {
      justFinished.push(one)

      return { ...one, isSeen: false }
    }
    if (old !== undefined) return { ...one, isSeen: old.isSeen }

    return {
      ...one,
      isSeen: one.status !== 'building' && now - endedAt > SEEN_AFTER_MS,
    }
  })

  const aged = rows.map(one =>
    one.isSeen ||
    one.status === 'building' ||
    now - (one.finishedAt ?? one.createdAt) <= SEEN_AFTER_MS
      ? one
      : { ...one, isSeen: true },
  )

  return {
    rows: aged.sort((a, b) => b.createdAt - a.createdAt).slice(0, KEEP),
    justFinished,
  }
}

const fetchLog = async ($: EngineInterface, one: Deploy): Promise<string[]> => {
  if (one.provider === 'github') {
    if (one.runId === undefined || one.repo === undefined) {
      return ['No Actions run is linked to this deployment. Open the pipeline link.']
    }
    const out = await quiet($, [
      'gh',
      'run',
      'view',
      one.runId,
      '--repo',
      one.repo,
      '--log-failed',
    ])
    const lines = (out ?? '').split('\n').map(line => line.trim()).filter(Boolean)

    return lines.length > 0
      ? lines.slice(-LOG_LINES)
      : ['No failed-step log from gh. Open the pipeline link.']
  }
  if (one.provider === 'vercel') {
    const token = await vercelToken($)
    if (token === undefined) return ['VERCEL_TOKEN missing.']
    const events = asRows(
      await getJson(
        $,
        `https://api.vercel.com/v3/deployments/${one.id}/events?builds=1&limit=-1`,
        token,
      ),
    )
    const lines = events
      .map(event =>
        str((event.payload as { text?: unknown } | undefined)?.text) ?? str(event.text),
      )
      .filter((line): line is string => line !== undefined)
      .map(line => line.trim())
      .filter(line => line.length > 0)

    return lines.length > 0 ? lines.slice(-LOG_LINES) : ['No build log on this one.']
  }

  const token = await netlifyToken($)
  if (token === undefined) return ['NETLIFY_AUTH_TOKEN missing.']
  const row = (await getJson(
    $,
    `https://api.netlify.com/api/v1/deploys/${one.id}`,
    token,
  )) as
    | {
        error_message?: unknown
        summary?: { messages?: { title?: unknown; description?: unknown }[] }
      }
    | undefined

  const lines: string[] = []
  const failure = str(row?.error_message)
  if (failure !== undefined) {
    lines.push(...failure.split('\n').map(line => line.trim()).filter(Boolean))
  }
  for (const message of row?.summary?.messages ?? []) {
    const text = [str(message.title), str(message.description)]
      .filter((part): part is string => part !== undefined)
      .join(' — ')
    if (text.length > 0) lines.push(text)
  }

  // Netlify publishes no build-log endpoint; the pipeline link has the rest.
  return lines.length > 0
    ? lines.slice(-LOG_LINES)
    : ['Netlify serves no build log over its API. Open the pipeline link.']
}

const PR_READ_MS = 60_000
const PR_KEEP = 20
const PR_SHOWN = 6

// When each directory's branch was last asked for its pull request.
const branchPrAt = new Map<string, number>()

/** Adds the pull requests a text links to; each is read from GitHub on the next poll. */
const namePrs = async (
  $: EngineInterface,
  found: { repo: string; number: number }[],
): Promise<boolean> => {
  if (found.length === 0) return false
  const now = await $.clock.now()
  let isNew = false
  await update($, prs, was => {
    const have = new Set(was.map(one => one.key))
    const added: PullRequest[] = []
    for (const one of found) {
      const key = `${one.repo}#${one.number}`
      if (have.has(key)) continue
      have.add(key)
      added.push({
        key,
        repo: one.repo,
        number: one.number,
        url: `https://github.com/${one.repo}/pull/${one.number}`,
        state: 'unknown',
        // Named later, newer: the order they were said in.
        seenAt: now + added.length,
        readAt: 0,
      })
    }
    if (added.length === 0) return was
    isNew = true

    return [...was, ...added].sort((a, b) => b.seenAt - a.seenAt).slice(0, PR_KEEP)
  })

  return isNew
}

/** The pull requests the conversation links to, whoever said them. */
const scanPrs = async ($: EngineInterface): Promise<void> => {
  const said = await $.session.messages().catch(() => [])
  const found: { repo: string; number: number }[] = []
  for (const message of said) {
    if (message.role !== 'assistant' && message.role !== 'user') continue
    if (typeof message.text === 'string') found.push(...prRefsIn(message.text))
  }
  if (await namePrs($, found)) refreshSoon($)
}

const parseJson = (text: string | undefined): unknown => {
  if (text === undefined) return undefined
  try {
    return JSON.parse(text) as unknown
  } catch {
    return undefined
  }
}

/**
 * The pull request of each session directory's branch, then the state of every
 * one held that can still change. A finished one is read once.
 */
const refreshPrs = async ($: EngineInterface, now: number): Promise<void> => {
  for (const [dir, info] of repoByDir) {
    if (info.slug === null) continue
    const last = branchPrAt.get(dir)
    if (last !== undefined && now - last < PR_READ_MS) continue
    branchPrAt.set(dir, now)
    const branch = await quiet($, ['git', '-C', dir, 'branch', '--show-current'])
    if (branch === undefined || branch === 'main' || branch === 'master') continue
    const listed = asRows(
      parseJson(
        await quiet($, [
          'gh', 'pr', 'list', '--repo', info.slug, '--head', branch,
          '--state', 'all', '--limit', '1', '--json', 'number',
        ]),
      ),
    )
    const number = num(listed[0]?.number)
    if (number !== undefined) await namePrs($, [{ repo: info.slug, number }])
  }

  const due = (await read($, prs)).filter(
    one =>
      one.readAt === 0 ||
      (one.state !== 'merged' && one.state !== 'closed' && now - one.readAt >= PR_READ_MS),
  )
  for (const one of due) {
    const out = parseJson(
      await quiet($, [
        'gh', 'pr', 'view', String(one.number), '--repo', one.repo,
        '--json', 'state,isDraft,headRefName,baseRefName,title,url',
      ]),
    )
    const got = readPr(out)
    await update($, prs, was =>
      was.map(row =>
        row.key !== one.key
          ? row
          : got === undefined
            ? { ...row, readAt: now }
            : { ...row, ...got, url: got.url === '' ? row.url : got.url, readAt: now },
      ),
    )
  }
}

const poll = async ($: EngineInterface): Promise<boolean> => {
  const now = await $.clock.now()
  const vercel = await vercelToken($)
  const netlify = await netlifyToken($)
  const github = await githubReady($)
  await update($, tokens, () => ({
    vercel: vercel !== undefined,
    netlify: netlify !== undefined,
    github,
  }))

  // The session's repositories first: the providers read those in full.
  const own = await sessionRepos($)
  await update($, repos, () => own)

  const fresh: Deploy[] = []
  if (vercel !== undefined) fresh.push(...(await fromVercel($, vercel, own)))
  if (netlify !== undefined) fresh.push(...(await fromNetlify($, netlify, own)))
  if (github) fresh.push(...(await fromGithubDeploys($, own, now)))

  if (github) await refreshPrs($, now).catch(() => undefined)

  const before = await read($, deploys)
  const folded = merge(before, fresh, now)
  await update($, deploys, () => folded.rows)
  await update($, polledAt, () => now)

  const scoped = inScope(folded.rows, own)

  const building = scoped.filter(one => one.status === 'building')
  const failed = scoped.filter(one => one.status === 'error' && !one.isSeen)
  $.ui.status(
    building.length > 0
      ? `◐ ${building.length} building`
      : failed.length > 0
        ? `● ${failed.length} failed`
        : undefined,
  )

  const shown = new Set(scoped.map(one => one.key))
  for (const one of folded.justFinished.filter(done => shown.has(done.key))) {
    const line =
      one.status === 'ready'
        ? `${one.project} — ready in ${took(one.durationMs) ?? 'a moment'}`
        : one.status === 'error'
          ? `${one.project} — build failed`
          : `${one.project} — canceled`
    $.ui.toast(line)
    if (one.status === 'error' && one.env === 'production') {
      void $.ui.notify(line, { key: one.key }).catch(() => undefined)
    }
  }

  // Any build anywhere keeps the fast pace, so a scoped one is never late.
  return folded.rows.some(one => one.status === 'building')
}

/** Posts to a provider. The token rides the header and is never surfaced. */
const postJson = async (
  $: EngineInterface,
  url: string,
  token: string,
  body: Record<string, unknown>,
): Promise<{ ok: boolean; status: number }> => {
  try {
    const res = await $.http.fetch(url, {
      method: 'POST',
      headers: {
        authorization: `Bearer ${token}`,
        'content-type': 'application/json',
        accept: 'application/json',
      },
      body: JSON.stringify(body),
    })

    return { ok: res.ok, status: res.status }
  } catch {
    return { ok: false, status: 0 }
  }
}

const refreshSoon = ($: EngineInterface): void => {
  $.clock.after(PUSH_MS, () => {
    void poll($).catch(() => undefined)
  })
}

const report = (
  $: EngineInterface,
  done: { ok: boolean; status: number },
  line: string,
): void => {
  $.ui.toast(done.ok ? line : `Refused by the provider (${done.status}).`)
  if (done.ok) refreshSoon($)
}

/**
 * Builds this deployment's commit again. It asks first: a rebuild spends the
 * account's build minutes, and on a production target it replaces what the
 * site serves once it is ready.
 */
const rebuild = async ($: EngineInterface, one: Deploy): Promise<void> => {
  const answer = await $.ui.ask(
    `Rebuild ${one.project} on ${one.provider}? ${one.env}, branch ${one.branch ?? 'unknown'}, commit ${one.sha ?? 'unknown'}.`,
    ['Rebuild', 'Cancel'],
  )
  if (answer !== 'Rebuild') return

  if (one.provider === 'github') {
    if (one.runId === undefined || one.repo === undefined) {
      $.ui.toast('No Actions run is linked to this deployment.')

      return
    }
    const ran = await quiet($, [
      'gh',
      'run',
      'rerun',
      one.runId,
      '--repo',
      one.repo,
      ...(one.status === 'error' ? ['--failed'] : []),
    ])
    $.ui.toast(
      ran === undefined
        ? `${one.project} — gh could not rerun the workflow.`
        : `${one.project} — rerun started`,
    )

    return
  }

  if (one.provider === 'vercel') {
    const token = await vercelToken($)
    if (token === undefined) {
      $.ui.toast('VERCEL_TOKEN missing.')

      return
    }
    const scope = one.teamId === undefined ? '' : `?teamId=${one.teamId}`
    report(
      $,
      await postJson($, `https://api.vercel.com/v13/deployments${scope}`, token, {
        name: one.project,
        deploymentId: one.id,
        target: one.env === 'production' ? 'production' : undefined,
        meta: { action: 'redeploy' },
      }),
      `${one.project} — rebuild started`,
    )

    return
  }

  const token = await netlifyToken($)
  if (token === undefined) {
    $.ui.toast('NETLIFY_AUTH_TOKEN missing.')

    return
  }
  if (one.siteId === undefined) {
    $.ui.toast('No Netlify site on this row yet; wait for the next refresh.')

    return
  }
  report(
    $,
    await postJson(
      $,
      `https://api.netlify.com/api/v1/sites/${one.siteId}/builds`,
      token,
      { clear_cache: false },
    ),
    `${one.project} — rebuild started`,
  )
}

/**
 * Serves an older production build again. It asks first and names what it
 * replaces, because it changes what the site serves right now.
 */
const rollback = async ($: EngineInterface, one: Deploy): Promise<void> => {
  const answer = await $.ui.ask(
    `Serve this ${one.project} build in production again? It replaces what is live now: commit ${one.sha ?? 'unknown'} on branch ${one.branch ?? 'unknown'}.`,
    ['Roll back', 'Cancel'],
  )
  if (answer !== 'Roll back') return

  if (one.provider === 'vercel') {
    const token = await vercelToken($)
    if (token === undefined) {
      $.ui.toast('VERCEL_TOKEN missing.')

      return
    }
    const scope = one.teamId === undefined ? '' : `?teamId=${one.teamId}`
    report(
      $,
      await postJson(
        $,
        `https://api.vercel.com/v9/projects/${encodeURIComponent(one.project)}/rollback/${one.id}${scope}`,
        token,
        {},
      ),
      `${one.project} — rolling back to ${one.sha ?? 'that build'}`,
    )

    return
  }

  const token = await netlifyToken($)
  if (token === undefined) {
    $.ui.toast('NETLIFY_AUTH_TOKEN missing.')

    return
  }
  if (one.siteId === undefined) {
    $.ui.toast('No Netlify site on this row yet; wait for the next refresh.')

    return
  }
  report(
    $,
    await postJson(
      $,
      `https://api.netlify.com/api/v1/sites/${one.siteId}/deploys/${one.id}/restore`,
      token,
      {},
    ),
    `${one.project} — rolling back to ${one.sha ?? 'that build'}`,
  )
}

const tick = async ($: EngineInterface, mine: number): Promise<void> => {
  if (mine !== generation) return
  let isBusy = false
  try {
    isBusy = await poll($)
  } catch {
    // Leave the pane as it stands; the next tick tries again.
  }
  if (mine !== generation) return
  $.clock.after(isBusy ? BUSY_MS : IDLE_MS, () => {
    void tick($, mine)
  })
}

const toggleRow = async ($: EngineInterface, one: Deploy): Promise<void> => {
  const current = await read($, opened)
  if (current !== null && current.key === one.key) {
    // Seen on the way out, not on the way in: marking it seen while it is
    // open would move it to Done and pull the row out from under the person.
    await update($, opened, () => null)
    await update($, deploys, rows =>
      rows.map(row => (row.key === one.key ? { ...row, isSeen: true } : row)),
    )

    return
  }
  const wantsLog = one.status === 'error'
  await update($, opened, () => ({ key: one.key, isLoading: wantsLog }))
  if (!wantsLog) return

  let log: string[]
  try {
    log = await fetchLog($, one)
  } catch {
    log = ['Could not read the build log.']
  }
  await update($, opened, state =>
    state !== null && state.key === one.key
      ? { key: one.key, isLoading: false, log }
      : state,
  )
}

const sendToChat = async ($: EngineInterface, one: Deploy): Promise<void> => {
  const state = await read($, opened)
  const held =
    state !== null && state.key === one.key && state.log !== undefined
      ? state.log
      : await fetchLog($, one).catch(() => [])
  const head = `The ${one.provider} build for ${one.project} failed (${one.env}, branch ${one.branch ?? 'unknown'}, commit ${one.sha ?? 'unknown'}).`
  const body = held.length > 0 ? `\n\nLast build log lines:\n${held.join('\n')}` : ''
  void $.prompt.submit({
    text: `${head}${body}\n\nFind the cause and fix it.`,
  })
  $.ui.toast('Build failure sent to the chat.')
}

/** The plan text rides the ExitPlanMode result, not its input. */
const planTextIn = (ran: unknown): string | undefined => {
  if (ran === null || typeof ran !== 'object') return undefined
  const held = ran as Record<string, unknown>
  const direct = typeof held.plan === 'string' ? held.plan : undefined
  if (direct !== undefined && direct.trim().length > 0) return direct
  const nested = held.result
  if (nested !== null && typeof nested === 'object') {
    const inner = (nested as Record<string, unknown>).plan
    if (typeof inner === 'string' && inner.trim().length > 0) return inner
  }

  return undefined
}

const MAX_TOASTS = 3

/** Tracker and chat blockers in one list, each key once. */
const mergeBlockers = (...lists: PlanBlocker[][]): PlanBlocker[] => {
  const byKey = new Map<string, PlanBlocker>()
  for (const one of lists.flat()) byKey.set(one.key, one)

  return [...byKey.values()]
}

/**
 * One toast and one system notification for each blocker not announced yet,
 * three at most per read. With `isValid` (a read that succeeded), a blocker
 * announced before and gone now is resolved: its notification is taken back
 * and it may announce again if it returns.
 */
const announceBlockers = async (
  $: EngineInterface,
  blockers: PlanBlocker[],
  isValid = true,
): Promise<void> => {
  const seen = await read($, seenBlockers)
  const live = new Set(blockers.map(one => one.key))
  const gone = isValid ? seen.filter(key => !live.has(key)) : []
  const fresh = blockers.filter(one => !seen.includes(one.key)).slice(0, MAX_TOASTS)
  if (fresh.length === 0 && gone.length === 0) return
  await update($, seenBlockers, was => [
    ...was.filter(key => !gone.includes(key)),
    ...fresh.map(one => one.key),
  ])
  for (const key of gone) void $.ui.cancelNotify(`blocker:${key}`).catch(() => undefined)
  for (const one of fresh) {
    const label = one.source === 'you' ? 'Your turn' : 'Blocker'
    $.ui.toast(`${label}: ${one.title}`)
    const text = one.detail === undefined || one.detail === '' ? one.title : `${one.title}\n${one.detail}`
    void $.ui.notify(text, { title: label, key: `blocker:${one.key}` }).catch(() => undefined)
  }
}

/** `fresh` drops the tasks held: only what the conversation says now shows. */
const refreshPlan = async (
  $: EngineInterface,
  body: string,
  opts: { fresh?: boolean } = {},
): Promise<void> => {
  await update($, plan, was => ({ ...was, isLoading: true }))
  let found: PlanState
  // What the chat says is blocked, kept if the issues cannot be read.
  let chat: PlanBlocker[] | undefined
  let isRead = false
  try {
    // A conversation that cannot be read costs the task list, not the plan.
    const said = await $.session.messages().catch(() => [])
    // A compacted conversation no longer says the ledger: the one already
    // drawn stands. A newly approved plan starts with none drawn.
    const was = await read($, plan)
    const drawn =
      was.phases.includes('Phases') && was.project !== undefined && was.trackingKey !== undefined
        ? `${was.project}${was.trackingKey}`
        : was.phases.includes('Units') && was.units.some(one => one.source === 'linear')
          ? was.trackingKey
          : undefined
    const done = opts.fresh === true ? workIn(said) : mergeWork(await read($, work), workIn(said))
    await update($, work, () => done)
    chat = [...blockersIn(said), ...actionsIn(said)]
    const loaded = await loadPlan($, body, cwdHeld, done, ledgerHintIn(said) ?? drawn)
    found = { ...loaded, blockers: mergeBlockers(blockedUnits(loaded), chat) }
    isRead = loaded.warning === undefined
  } catch {
    const prior = (await read($, plan)).blockers ?? []
    found = {
      units: [],
      phases: [],
      warning: 'Could not read the plan issues.',
      blockers: chat ?? prior.filter(one => one.source !== 'unit'),
      readAt: await $.clock.now(),
      isLoading: false,
    }
  }
  await update($, plan, () => found)
  // A failed read keeps the blockers held: nothing is resolved by it.
  await announceBlockers($, found.blockers ?? [], isRead).catch(() => undefined)
}

/**
 * Takes up the plan the conversation already holds: one approved before this
 * code loaded, or a ledger the person named.
 */
const discoverPlan = async ($: EngineInterface): Promise<string | undefined> => {
  const found = planInMessages(await $.session.messages())
  if (found === undefined) return undefined
  if (found.path === undefined) return found.text
  // The file is the plan as it stands now, edits included.
  try {
    const saved = await $.fs.read(found.path)
    if (typeof saved === 'string' && saved.trim().length > 0) return saved
  } catch {
    // Gone or unreadable: the approved text still stands.
  }

  return found.text.length > 0 ? found.text : undefined
}

/**
 * Reads the plan again: the one pinned by hand, else the newest the
 * conversation holds, else the one already held.
 */
const syncPlan = async ($: EngineInterface): Promise<void> => {
  const held = await read($, planText)
  const found = (await read($, isPinned)) ? undefined : await discoverPlan($)
  const body = found ?? held
  if (body.length === 0) {
    // No plan: the work still shows.
    const said = await $.session.messages()
    const done = workIn(said)
    const blockers = [...blockersIn(said), ...actionsIn(said)]
    if (done.length === 0) {
      // Nothing to draw, but a blocker still shows.
      const was = await read($, plan)
      const same = JSON.stringify(was.blockers ?? []) === JSON.stringify(blockers)
      if (!same) await update($, plan, held => ({ ...held, blockers }))
      await announceBlockers($, blockers).catch(() => undefined)

      return
    }
    const now = await $.clock.now()
    const title = workTitleIn(said)
    await update($, plan, () => ({
      ...alignWork({ title, units: [], phases: [], readAt: now, isLoading: false }, done),
      blockers,
    }))
    await announceBlockers($, blockers).catch(() => undefined)

    return
  }
  if (body !== held) await update($, planText, () => body)
  await refreshPlan($, body)
}

/**
 * Drops everything held about the plan and reads it again from the
 * conversation, so a stale plan, pin or task cannot outlive a new one.
 */
const redefinePlan = async ($: EngineInterface, isQuiet = false): Promise<void> => {
  await update($, isPinned, () => false)
  await update($, planText, () => '')
  await update($, plan, () => ({ units: [], phases: [], readAt: 0, isLoading: false }))
  await update($, work, () => [])
  await update($, openUnit, () => null)
  await update($, openBlocker, () => null)
  const body = await discoverPlan($)
  if (body === undefined) {
    // No plan in the conversation: the work, title and blockers still show.
    await syncPlan($)
  } else {
    await update($, planText, () => body)
    await refreshPlan($, body, { fresh: true })
  }
  // The command answers in the chat; only the button needs a toast.
  if (!isQuiet) $.ui.toast('Plan redefined.')
}

/**
 * The project a session directory, or the root of its repository, names in
 * `.claude/linear-project.json`. When none does, the root it belongs in: the
 * session's own repository.
 */
const projectOnFile = async (
  $: EngineInterface,
): Promise<{ project?: string; missingIn?: string }> => {
  let missingIn: string | undefined
  for (const dir of [...new Set([cwdHeld, ...(await read($, dirs))])]) {
    if (dir === '.') continue
    const root = await quiet($, ['git', '-C', dir, 'rev-parse', '--show-toplevel'])
    if (dir === cwdHeld) missingIn = root
    for (const at of new Set([dir.replace(/\/+$/, ''), ...(root === undefined ? [] : [root])])) {
      try {
        const project = projectIn(await $.fs.read(`${at}/${PROJECT_FILE}`))
        if (project !== undefined) return { project }
      } catch {
        // This directory names none.
      }
    }
  }

  return { missingIn }
}

/** What the chat is asked, for the file that names the repository's project. */
const setupPrompt = (root: string, state: IssuesState): string =>
  [
    `Set up ${PROJECT_FILE} at the root of this repository (${root}).`,
    `It holds {"project": "<Linear id, slug or URL>"} and tells the Execution Plan pane which Linear project this repository belongs to.`,
    state.project === undefined
      ? 'Find the project in Linear from the repository name, its README and its recent issues. If more than one fits, ask me which.'
      : `This session is on the project "${state.project}" (${state.projectId ?? state.projectUrl ?? 'id unknown'}). Use its id if it is the project of the whole repository; if not, ask me which.`,
    'If the file is already there, fix it instead of replacing what else it holds.',
  ].join('\n')

/** Asks the chat to write that file, once until the turn it started ends. */
const setUpProject = async ($: EngineInterface, state: IssuesState): Promise<void> => {
  const root = state.missingIn
  if (root === undefined || SETUP in (await read($, sentAnswers))) return
  await update($, sentAnswers, was => ({ ...was, [SETUP]: 'set up' }))
  try {
    await $.prompt.submit({
      text: setupPrompt(root, state),
      asUser: true,
      consent: 'Pressed "Set up the Linear project"',
    })
  } catch {
    await update($, sentAnswers, was => Object.fromEntries(Object.entries(was).filter(([key]) => key !== SETUP)))
    $.ui.toast('The request was not sent. Try again.')
  }
}

/** Adds to the record of worked issues what the conversation still says. */
const recallWorked = async ($: EngineInterface): Promise<void> => {
  const said = await $.session.messages().catch(() => [])
  const held = await read($, worked)
  const known = new Set(held.map(one => one.key))
  let found: WorkedIssue[] = []
  for (const message of said) {
    for (const use of message.toolUses) {
      if (use.isError === true) continue
      const keys = workedIn(use.tool, use.input, use.result ?? use.text)
      // Older than what the pane saw happen, so it never outranks that.
      found = noteWorked(found, keys.filter(key => !known.has(key)), 0, use.tool === 'Bash')
    }
  }
  if (found.length > 0) await update($, worked, was => [...found, ...was])
}

/**
 * Reads the project's issues for the two issue tabs. The project is the
 * plan's, else the last worked issue's, else the one a file names. A read that
 * fails keeps the last lists and says why.
 */
const readIssueTabs = async ($: EngineInterface): Promise<void> => {
  if (isReadingIssues) {
    isIssuesStale = true

    return
  }
  isReadingIssues = true
  const mine = generation
  try {
    issuesTriedAt = await $.clock.now()
    await recallWorked($)
    const record = await read($, worked)
    const fail = (warning: string) =>
      update($, issues, was => ({ ...was, warning, isLoading: false }))
    if ((await findLinear($)).length === 0) {
      await fail('Linear is not connected.')

      return
    }
    await update($, issues, was => ({ ...was, isLoading: true }))
    const others = await readIssues($, record.slice(-WORKED_READ).map(one => one.key))
    const planned = await read($, plan)
    const onFile = await projectOnFile($)
    const missingIn = onFile.missingIn
    const byKey = new Map(others.map(one => [one.key, one]))
    const last = [...record].reverse().find(one => byKey.get(one.key)?.project !== undefined)
    const ref =
      (planned.units.some(one => one.source === 'linear')
        ? (planned.projectId ?? planned.project)
        : undefined) ??
      (last === undefined ? undefined : byKey.get(last.key)?.project) ??
      onFile.project
    const now = await $.clock.now()
    if (ref === undefined) {
      await update($, issues, () => ({ ...NO_ISSUES, missingIn, others, readAt: now }))

      return
    }
    const week = weekOf(now)
    const found = await readProject($, ref, week, planned.trackingKey ?? last?.key)
    if (mine !== generation) return
    if (found === undefined) {
      await fail(`Could not read the project from Linear. ${linearFailure() ?? ''}`.trim())

      return
    }
    await update($, issues, () => ({
      project: found.name,
      projectId: found.id,
      projectUrl: found.url,
      missingIn,
      from: week.from,
      last: week.last,
      due: found.due,
      undated: found.undated,
      others,
      hasMoreDue: found.hasMoreDue,
      hasMoreUndated: found.hasMoreUndated,
      readAt: now,
      isLoading: false,
    }))
  } catch {
    await update($, issues, was => ({
      ...was,
      warning: 'Could not read the issues.',
      isLoading: false,
    })).catch(() => undefined)
  } finally {
    isReadingIssues = false
    if (isIssuesStale) {
      isIssuesStale = false
      $.clock.after(ISSUES_AFTER_MS, () => {
        void readIssueTabs($).then(() => titleTabs($)).catch(() => undefined)
      })
    }
  }
}

/** The tab names, with how many issues each list holds. */
const tabTitle = (id: string, state: IssuesState): string => {
  const count = (n: number, hasMore: boolean): string => (n === 0 ? '' : ` ${n}${hasMore ? '+' : ''}`)
  if (id === WEEK) return `This week${count(state.due.length, state.hasMoreDue)}`
  if (id === UNDATED) return `No date${count(state.undated.length, state.hasMoreUndated)}`

  return id === DONE ? 'Done' : TITLE
}

/** Gives the issue tabs their counts; a tab the person closed stays closed. */
const titleTabs = async ($: EngineInterface): Promise<void> => {
  const state = await read($, issues)
  for (const pane of await $.ui.panes()) {
    if (pane.id !== WEEK && pane.id !== UNDATED) continue
    const title = tabTitle(pane.id, state)
    if (pane.title !== title) await $.ui.open({ id: pane.id, title })
  }
}

/** Reads the issue tabs and retitles them. */
const refreshIssues = ($: EngineInterface): void => {
  void readIssueTabs($).then(() => titleTabs($)).catch(() => undefined)
}

/** Opens the four tabs in their order, then brings the plan back to the front. */
const openTabs = async ($: EngineInterface): Promise<void> => {
  const state = await read($, issues)
  for (const id of TABS) await $.ui.open({ id, title: tabTitle(id, state) })
  await $.ui.open({ id: LIVE, title: TITLE, focus: true })
}

/** Brings the Done tab to the front. */
const showDone = async ($: EngineInterface): Promise<void> => {
  const open = () => $.ui.open({ id: DONE, title: 'Done', focus: true })
  const isShown = async () =>
    (await $.ui.panes()).some(pane => pane.id === DONE && pane.isShown)
  await open()
  if (await isShown()) return
  // A surface that will not raise an open tab shows a newly opened one.
  await $.ui.close({ id: DONE })
  await open()
  if (!(await isShown())) $.ui.toast('Open the Done tab to see every build.')
}

/**
 * Sends a blocker's reply to the chat as the person's own words: the label,
 * then what it said it would do, as the app's own box sends it. With more than
 * one question open it also names the one it answers. Once per question.
 */
const sendAnswer = async ($: EngineInterface, one: PlanBlocker, answer: BlockerAnswer): Promise<void> => {
  if (one.key in (await read($, sentAnswers))) return
  await update($, sentAnswers, was => ({ ...was, [one.key]: answer.label }))
  const open = ((await read($, plan)).blockers ?? []).filter(other => other.answers !== undefined)
  const text = [answer.label, answer.line, open.length > 1 ? `> ${one.title}` : undefined]
    .filter(part => part !== undefined)
    .join('\n')
  try {
    await $.prompt.submit({
      text,
      asUser: true,
      consent: `Pressed "${answer.label}" under Blockers`.slice(0, 4096),
    })
  } catch {
    // Not sent: the buttons come back.
    await update($, sentAnswers, was => Object.fromEntries(Object.entries(was).filter(([key]) => key !== one.key)))
    $.ui.toast('The reply was not sent. Try again, or type it in the chat.')
  }
}

/** Reads the chat's blockers again, so one the person answered leaves at once. */
const syncBlockers = async ($: EngineInterface): Promise<void> => {
  const said = await $.session.messages()
  const chat = [...blockersIn(said), ...actionsIn(said)]
  const was = await read($, plan)
  const blockers = mergeBlockers((was.blockers ?? []).filter(one => one.source === 'unit'), chat)
  if (JSON.stringify(was.blockers ?? []) !== JSON.stringify(blockers)) {
    await update($, plan, held => ({ ...held, blockers }))
  }
  if (Object.keys(await read($, sentAnswers)).length > 0) await update($, sentAnswers, () => ({}))
  await announceBlockers($, blockers).catch(() => undefined)
}

const toggleBlocker = async ($: EngineInterface, key: string): Promise<void> => {
  await update($, openBlocker, was => (was === key ? null : key))
}

const toggleUnit = async ($: EngineInterface, key: string): Promise<void> => {
  await update($, openUnit, was => (was === key ? null : key))
}

/**
 * Which environment a deployment points at. A project or branch named for one
 * wins over the provider's own production flag: a `-stg` project's production
 * is still staging.
 */
export const envOf = (
  one: Pick<Deploy, 'project' | 'branch' | 'env'>,
): keyof typeof ENV_DOT => {
  const kind = envKind(one)

  return kind === 'preview' ? 'dev' : kind
}

const envKind = (
  one: Pick<Deploy, 'project' | 'branch' | 'env'>,
): keyof typeof ENV_DOT | 'preview' => {
  const tagged = /(?:^|[-_.])(stg|staging|dev)(?:$|[-_.])/i
  const tag = tagged.exec(one.project)?.[1]?.toLowerCase()
  if (tag !== undefined) return tag === 'dev' ? 'dev' : 'stg'
  if (/^(?:stg|staging)$/i.test(one.branch ?? '')) return 'stg'

  return one.env === 'production' ? 'prd' : 'preview'
}

const ENV_NAME = {
  prd: 'Production',
  stg: 'Staging',
  dev: 'Development',
  preview: 'Preview',
} as const

/** The environment as a person reads it: Production, Staging, Development or Preview. */
export const envLabel = (one: Pick<Deploy, 'project' | 'branch' | 'env'>): string =>
  ENV_NAME[envKind(one)]

const deployMark = (status: DeployStatus): { glyph: string; tone: string } => {
  if (status === 'building') return { glyph: '◐', tone: 'warning' }
  if (status === 'ready') return { glyph: '✓', tone: 'success' }
  if (status === 'error') return { glyph: '●', tone: 'error' }

  return { glyph: '✕', tone: 'error' }
}

// A unit the tracker marks blocked says so before its status type does.
const markOf = (one: Pick<PlanSub, 'status' | 'statusType' | 'labels'>): { glyph: string; tone: string } =>
  isBlocked(one) ? { glyph: '⛔', tone: 'error' } : unitMark(one.statusType)

const unitMark = (statusType: string): { glyph: string; tone: string } => {
  if (statusType === 'started') return { glyph: '◐', tone: 'warning' }
  if (statusType === 'completed') return { glyph: '✓', tone: 'success' }
  if (statusType === 'canceled') return { glyph: '✕', tone: 'error' }
  // A written step: nothing records its progress, so it claims none.
  if (statusType === 'none') return { glyph: '·', tone: 'inactive' }

  return { glyph: '○', tone: 'inactive' }
}

const BAR = 9

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    generation += 1
    const mine = generation
    cwdHeld = e.cwd

    await $.command.register({
      name: 'deploys',
      description: 'Open or close the Execution Plan pane, or pin a ledger issue',
      argumentHint: '[refresh | DAS-123 | owner/repo#123]',
    })
    void openTabs($).catch(() => undefined)
    $.clock.after(1_000, () => {
      void tick($, mine)
    })
    $.clock.after(2_000, () => {
      // The issues need the plan's project, so they are read after it.
      void syncPlan($)
        .catch(() => undefined)
        .then(() => refreshIssues($))
      void scanPrs($).catch(() => undefined)
    })

    return next(e)
  })

  // Statuses move while the session works: read the plan again after a turn,
  // at most once a minute.
  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    try {
      void scanPrs($).catch(() => undefined)
      // A subagent's turn answers nothing the person was asked.
      const wasSetUp = SETUP in (await read($, sentAnswers))
      if (e.agentId === undefined) await syncBlockers($).catch(() => undefined)
      if (e.agentId === undefined && wasSetUp) refreshIssues($)
      const held = await read($, plan)
      if ((await $.clock.now()) - held.readAt > 60_000) {
        void syncPlan($).catch(() => undefined)
      }
      if ((await $.clock.now()) - issuesTriedAt > ISSUES_EVERY_MS) refreshIssues($)
    } catch {
      // The turn ends as it would.
    }

    return done
  })

  on('command.run', { command: 'deploys' }, async ($, e) => {
    const wanted = e.args.trim()
    if (wanted === 'refresh' || wanted === 'redefine') {
      await redefinePlan($, true)

      return { text: 'Plan redefined from the conversation.' }
    }
    if (wanted.length > 0) {
      const body = `Tracking issue: ${wanted}`
      if (ledgerOf(body) === undefined) {
        return { text: 'Use /deploys DAS-123 or /deploys owner/repo#123.' }
      }
      await update($, planText, () => body)
      await update($, isPinned, () => true)
      await openTabs($)
      void refreshPlan($, body)
        .catch(() => undefined)
        .then(() => refreshIssues($))

      return { text: `Reading the plan of ${wanted}.` }
    }
    const panes = await $.ui.panes()
    // With any tab gone, the command brings it back; it closes them only when
    // all are drawn. One a narrow terminal holds back counts as gone.
    if (TABS.every(id => panes.some(pane => pane.id === id && pane.isPlaced))) {
      for (const id of TABS) await $.ui.close({ id })

      return { text: 'Pane closed.' }
    }
    await openTabs($)

    return { text: 'Pane opened.' }
  })

  // The other tabs have no close of their own: the person's close mark leaves
  // them open. Closing the main tab takes them with it, so the pane can always
  // be put away.
  on('ui.close', async ($, e, next) => {
    if (e.origin.kind !== 'person') return next(e)
    if (e.id === WEEK || e.id === UNDATED || e.id === DONE) return { value: undefined }
    const closed = await next(e)
    if (e.id === LIVE) {
      for (const id of [WEEK, UNDATED, DONE]) void $.ui.close({ id }).catch(() => undefined)
    }

    return closed
  })

  // The system prompt names the session's working directories.
  on('prompt.section', async ($, e, next) => {
    const out = await next(e)
    try {
      const found = typeof out.text === 'string' ? dirsInPrompt(out.text) : []
      if (found.length > 0) {
        await update($, dirs, was => [...new Set([...was, ...found])])
      }
    } catch {
      // The prompt goes out as built either way.
    }

    return out
  }).catch(($, e, next) => next(e))

  on('classic.DirectoryAdded', async ($, e, next) => {
    await update($, dirs, was => [...new Set([...was, e.directory])])

    return next(e)
  })

  // Unmatched on purpose: narrowing `tool.call` by a `{ tool }` matcher costs
  // this build's declarations more type depth than tsc will follow, so the
  // tool is read off the event instead. The skill's own example hits it too.
  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    try {
      // A repository a `gh` command worked on, or whose pull request it
      // touched, joins the session's repositories; the pane polls soon.
      if (e.tool === 'Bash') {
        const named = reposFromCommand(e.command)
        if (PR_COMMAND.test(e.command)) {
          const seen = JSON.stringify([e.command, ran]).slice(0, 20_000)
          named.push(...prReposIn(seen))
          // A pull request this command made or showed.
          if (await namePrs($, prRefsIn(seen))) refreshSoon($)
        }
        const before = await read($, touched)
        if (named.some(slug => !before.includes(slug))) {
          await update($, touched, was => [...new Set([...was, ...named])])
          refreshSoon($)
        }
      }
      // A push means a build is about to start: poll once, soon, instead of
      // waiting out the idle interval. One shot, so the main loop stays single.
      if (e.tool === 'Bash' && /\bgit\s+push\b/.test(e.command)) {
        refreshSoon($)
      }
      // A repository cloned, made or given a remote mid-session joins the
      // session's own: its directory is read again, soon.
      if (e.tool === 'Bash') {
        const from = (e as { cwd?: unknown }).cwd
        const made = dirsFromCommand(e.command, typeof from === 'string' ? from : cwdHeld)
        if (made.length > 0) {
          await update($, dirs, was => [...new Set([...was, ...made])])
          for (const dir of made) repoByDir.delete(dir)
          refreshSoon($)
        }
      }
      // An issue written, or named by a commit, a branch or a pull request.
      if (ran.deny === undefined && ran.isError !== true) {
        const input = e as unknown as Record<string, unknown>
        const keys = workedIn(e.tool, input, ran.result ?? ran.text)
        const id = commentedOn(e.tool, input)
        if (id !== undefined) {
          // Asked apart, so the call is not held up by it.
          void keyOfId($, id)
            .then(async key => {
              if (key === undefined) return
              const now = await $.clock.now()
              await update($, worked, was => noteWorked(was, [key], now))
              refreshIssues($)
            })
            .catch(() => undefined)
        }
        if (keys.length > 0) {
          const now = await $.clock.now()
          await update($, worked, was => noteWorked(was, keys, now, e.tool === 'Bash'))
        }
        // An update that names only an id still changed what the tabs show.
        if (keys.length > 0 || ISSUE_WRITE.test(e.tool)) {
          $.clock.after(ISSUES_AFTER_MS, () => refreshIssues($))
        }
      }
      // The task list is the plan's progress: show it as it moves.
      if (
        e.tool === 'TodoWrite' ||
        e.tool === 'TaskCreate' ||
        e.tool === 'TaskUpdate' ||
        /__(?:update_plan|wrap_up)$/.test(e.tool)
      ) {
        $.clock.after(500, () => {
          void syncPlan($).catch(() => undefined)
        })
      }
      // A plan file written or edited: read the plan again from disk.
      if (e.tool === 'Write' || e.tool === 'Edit') {
        const path = (e as { file_path?: unknown }).file_path
        if (typeof path === 'string' && /\/plans\/[^/]+\.md$/.test(path)) {
          $.clock.after(500, () => {
            void syncPlan($).catch(() => undefined)
          })
        }
      }
      if (e.tool === 'ExitPlanMode') {
        const body = planTextIn(ran)
        if (body !== undefined) {
          await update($, planText, () => body)
          await update($, isPinned, () => false)
          await update($, plan, was => ({ ...was, units: [], phases: [] }))
          await update($, work, () => [])
          void refreshPlan($, body).catch(() => undefined)
        }
      }
    } catch {
      // Never hold up a tool call over the pane.
    }

    return ran
  }).catch(($, e, next) => next(e))

  on('ui.render', { component: 'Pane' }, async ($, e, next) => {
    const isDone = e.requestId === DONE
    const isIssues = e.requestId === WEEK || e.requestId === UNDATED
    if (!isDone && !isIssues && e.requestId !== LIVE) return next(e)

    const elements = $.ui.resolve(e)
    const { Box, Text, Button, Link } = elements
    // The terminal draws no SVG: its in-progress mark stays a character.
    const Svg = e.surface !== 'terminal' && 'Svg' in elements ? elements.Svg : undefined
    const rows = inScope(await read($, deploys), await read($, repos))
    const by = await read($, filters)
    const has = await read($, tokens)
    const open = await read($, opened)
    const last = await read($, polledAt)
    const planned = await read($, plan)
    const unit = await read($, openUnit)
    const pulls = shownPrs(await read($, prs), PR_SHOWN)
    const openedBlocker = await read($, openBlocker)
    const sent = await read($, sentAnswers)
    const now = await $.clock.now()

    const building = rows.filter(one => one.status === 'building').length
    const unseen = rows.filter(one => one.status === 'error' && !one.isSeen).length

    if (e.props.placement === 'widget' && !isIssues) {
      return (
        <Box gap={1}>
          {building > 0 && <Text color="warning">◐ {building}</Text>}
          {unseen > 0 && <Text color="error">● {unseen}</Text>}
          {building === 0 && unseen === 0 && <Text dimColor>no builds</Text>}
        </Box>
      )
    }

    // The terminal measures space in whole rows, so sub-line breathing is for
    // the surfaces that have it; there the rows stay tight.
    const roomy = e.surface !== 'terminal'
    const air = roomy ? 'sm' : 0
    const gap = roomy ? 'md' : 0
    const hair = roomy ? 'xs' : 0

    // The live tab always carries the Plan heading, with or without a plan.
    const hasPlan = !isDone
    const isUnplanned =
      !planned.isLoading && planned.units.length === 0 && planned.warning === undefined

    const matching = rows.filter(one => passes(one, by))
    const finished = matching.filter(one => one.status !== 'building')
    // The live tab keeps the last results in sight, passed and failed.
    const recent = finished
      .filter(one => one.status !== 'canceled')
      .sort((a, b) => (b.finishedAt ?? b.createdAt) - (a.finishedAt ?? a.createdAt))
      .slice(0, RECENT)
    const list = isDone
      ? finished
      : [...matching.filter(one => one.status === 'building'), ...recent]
    const more = isDone ? 0 : finished.length - recent.length

    // Rows run newest first, so a project's first ready production build is
    // the one serving now: rolling back to that one would change nothing.
    const serving = new Map<string, string>()
    for (const row of rows) {
      if (row.env === 'production' && row.status === 'ready' && !serving.has(row.project)) {
        serving.set(row.project, row.key)
      }
    }

    const statusMark = (
      mark: { glyph: string; tone: string },
      size?: 'footnote',
    ) => {
      if (mark.glyph !== '◐') {
        return (
          <Text color={mark.tone} size={size}>
            {mark.glyph}{' '}
          </Text>
        )
      }

      return Svg === undefined ? (
        <Text color={ACCENT} size={size}>
          ◐{' '}
        </Text>
      ) : (
        <Box marginRight={1} alignItems="center">
          <Svg source={SPINNER} alt="in progress" width={12} height={12} isInteractive />
        </Box>
      )
    }

    // The PR's icon, `#12`, its repository and `feature/x -> main`; only the branches are cut.
    const repoNames = repoLabels(pulls)
    const prRow = (one: PullRequest) => {
      const mark = prMark(one.state)

      return (
        <Box key={`pr:${one.key}`} alignItems="center">
          {Svg === undefined ? (
            <Text color={mark.tone}>{mark.glyph} </Text>
          ) : (
            <Box marginRight={1} flexShrink={0} alignItems="center">
              <Svg source={PR_ICON[one.state]} alt={`pull request ${one.state}`} width={16} height={16} />
            </Box>
          )}
          <Box flexShrink={0}>
            <Link href={one.url} label={`#${one.number}`} />
            <Text> {repoNames.get(one.repo)}</Text>
          </Box>
          <Text dimColor wrap="truncate-end">
            {' '}
            {clip(one.head)}
            {' -> '}
            {clip(one.base)}
          </Text>
        </Box>
      )
    }

    const detail = (one: Deploy) => {
      const log = open !== null && open.key === one.key ? open.log : undefined
      const isLoading = open !== null && open.key === one.key && open.isLoading

      return (
        <Box flexDirection="column" paddingLeft={2} paddingY={hair}>
          <Text dimColor size="footnote" wrap="truncate-end">
            {join([envLabel(one), one.branch, one.sha])}
          </Text>
          {one.message !== undefined && (
            <Text dimColor size="footnote" wrap="truncate-end">
              {one.message}
            </Text>
          )}
          {isLoading && (
            <Text dimColor size="footnote">
              loading log…
            </Text>
          )}
          {(log ?? []).map(line => (
            <Text
              color={isBad(line) ? 'error' : undefined}
              dimColor={!isBad(line)}
              size="footnote"
              wrap="truncate-end"
            >
              {line}
            </Text>
          ))}
          <Box gap={1}>
            {one.pipelineUrl !== undefined && (
              <Link href={one.pipelineUrl} label="pipeline" />
            )}
            {one.prUrl !== undefined && (
              <Link href={one.prUrl} label={`pr #${one.prNumber}`} />
            )}
            {one.siteUrl !== undefined && <Link href={one.siteUrl} label="site" />}
            {one.projectUrl !== undefined && (
              <Link href={one.projectUrl} label="project" />
            )}
          </Box>
          <Box gap={1}>
            {one.siteUrl !== undefined && (
              <Button
                key={`copy:${one.key}`}
                plain
                hotkey="c"
                dimColor
                onPress={press =>
                  void $.ui.copy({ text: one.siteUrl ?? '', surface: press.surface })
                }
              >
                copy url
              </Button>
            )}
            {one.status === 'error' && (
              <Button
                key={`fix:${one.key}`}
                plain
                hotkey="f"
                onPress={() => void sendToChat($, one)}
              >
                <Text color={ACCENT}>send to chat</Text>
              </Button>
            )}
            {one.status !== 'building' && (
              <Button
                key={`rebuild:${one.key}`}
                plain
                hotkey="u"
                dimColor
                onPress={() => void rebuild($, one)}
              >
                rebuild
              </Button>
            )}
            {one.env === 'production' &&
              one.provider !== 'github' &&
              one.status === 'ready' &&
              serving.get(one.project) !== one.key && (
                <Button
                  key={`rollback:${one.key}`}
                  plain
                  hotkey="b"
                  dimColor
                  onPress={() => void rollback($, one)}
                >
                  rollback
                </Button>
              )}
          </Box>
        </Box>
      )
    }

    const deployRow = (one: Deploy) => {
      const mark = deployMark(one.status)
      const isQuiet = one.status === 'ready' || one.status === 'canceled'

      return (
        <Box key={`row:${one.key}`} flexDirection="column">
          <Box justifyContent="space-between">
            <Box flexShrink={1}>
              {statusMark(mark)}
              <Button
                key={`open:${one.key}`}
                plain
                dimColor={isQuiet}
                onPress={() => void toggleRow($, one)}
              >
                {one.project}
              </Button>
              {one.prNumber !== undefined && (
                <Text dimColor size="footnote">
                  {' '}
                  #{one.prNumber}
                </Text>
              )}
              <Text color={ENV_DOT[envOf(one)]} size="footnote">
                {' '}
                {envLabel(one)}
              </Text>
              {one.author !== undefined && (
                <Text dimColor size="footnote" wrap="truncate-end">
                  {' '}
                  {one.author}
                </Text>
              )}
            </Box>
            <Text dimColor size="caption" tabular>
              {join([
                took(one.status === 'building' ? now - one.createdAt : one.durationMs) ?? '—',
                ago(now - one.createdAt),
              ])}
            </Text>
          </Box>
          {open !== null && open.key === one.key && detail(one)}
        </Box>
      )
    }

    const subRow = (sub: PlanSub) => {
      const subMark = markOf(sub)

      return (
        <Box key={`sub:${sub.key}`}>
          {statusMark(subMark, 'footnote')}
          {sub.url !== undefined && <Link href={sub.url} label={sub.key} />}
          <Text dimColor={sub.statusType !== 'started'} size="footnote" wrap="truncate-end">
            {sub.url === undefined ? '' : ' '}
            {sub.title}
          </Text>
        </Box>
      )
    }

    const unitRow = (one: PlanUnit) => {
      const mine = one.work ?? []
      const finishedWork = mine.filter(item => item.statusType === 'completed').length
      // Work still open stays in sight; a finished unit folds it away.
      const isShowing =
        unit === one.key ||
        one.statusType === 'started' ||
        mine.some(item => item.statusType === 'started' || item.statusType === 'unstarted')
      const mark = markOf(one)
      const isLive = one.statusType === 'started'
      const isQuiet =
        one.statusType === 'completed' ||
        one.statusType === 'canceled' ||
        one.statusType === 'backlog'

      return (
        <Box key={`unit:${one.key}`} flexDirection="column">
          <Box>
            {statusMark(mark)}
            <Button
              key={`u:${one.key}`}
              plain
              onPress={() => void toggleUnit($, one.key)}
            >
              <Text color={isLive ? ACCENT : undefined} dimColor={!isLive}>
                {one.key}
              </Text>
            </Button>
            <Text dimColor={isQuiet} wrap="truncate-end">
              {' '}
              {one.title}
            </Text>
            {mine.length > 0 && (
              <Text dimColor size="caption">
                {' '}
                {finishedWork}/{mine.length}
              </Text>
            )}
            {one.ref !== undefined && (
              <Text dimColor size="caption">
                {' '}
                {one.ref}
              </Text>
            )}
          </Box>
          {isShowing && mine.length > 0 && (
            <Box flexDirection="column" paddingLeft={2}>
              {mine.map(subRow)}
            </Box>
          )}
          {unit === one.key && (
            <Box flexDirection="column" paddingLeft={2} paddingY={hair}>
              {one.summary !== undefined && (
                <Text dimColor size="footnote" wrap="truncate-end">
                  {one.summary}
                </Text>
              )}
              <Box gap={1}>
                {one.url !== undefined && one.source !== 'plan' && (
                  <Link href={one.url} label={one.source === 'linear' ? 'linear' : 'github'} />
                )}
                {one.githubUrls.map(url => (
                  <Link href={url} label={`gh ${url.split('/').pop() ?? ''}`} />
                ))}
              </Box>
              {one.subIssues.map(subRow)}
            </Box>
          )}
        </Box>
      )
    }

    const blockerRow = (one: PlanBlocker) => (
      <Box key={`brow:${one.key}`} flexDirection="column">
        <Box justifyContent="space-between">
          <Box>
            {one.source === 'you' ? <Text color="warning">✋ </Text> : <Text color="error">⛔ </Text>}
            <Button key={`blocker:${one.key}`} plain onPress={() => void toggleBlocker($, one.key)}>
              <Text wrap="truncate-end">{one.title}</Text>
            </Button>
          </Box>
          <Text dimColor size="caption">
            {one.source === 'unit' ? one.key : one.source === 'you' ? 'you' : 'chat'}
          </Text>
        </Box>
        {openedBlocker === one.key && one.answers !== undefined && sent[one.key] === undefined && (
          <Box flexDirection="column" paddingLeft={2} paddingY={hair} gap={hair}>
            {one.answers.map((answer, at) => (
              <Box key={`answer-row:${one.key}:${at}`} columnGap={1} alignItems="center">
                <Box flexShrink={0}>
                  <Button key={`answer:${one.key}:${at}`} onPress={() => void sendAnswer($, one, answer)}>
                    {answer.label}
                  </Button>
                </Box>
                {answer.line !== undefined && (
                  <Text dimColor size="footnote" wrap="truncate-end">
                    {answer.line}
                  </Text>
                )}
              </Box>
            ))}
          </Box>
        )}
        {sent[one.key] !== undefined && (
          <Box paddingLeft={2}>
            <Text dimColor size="footnote" wrap="truncate-end">
              Sent: {sent[one.key]}
            </Text>
          </Box>
        )}
        {openedBlocker === one.key && (one.detail !== undefined || one.url !== undefined) && (
          <Box flexDirection="column" paddingLeft={2} paddingY={hair}>
            {one.detail !== undefined && (
              <Text dimColor size="footnote" wrap="truncate-end">
                {one.detail}
              </Text>
            )}
            {one.url !== undefined && <Link href={one.url} label={one.key} />}
          </Box>
        )}
      </Box>
    )

    const phaseLine = (name: string) => {
      const inPhase = planned.units.filter(one => one.phase === name)
      const done = inPhase.filter(one => one.statusType === 'completed').length
      const filled =
        inPhase.length === 0 ? 0 : Math.round((done / inPhase.length) * BAR)

      return (
        <Box justifyContent="space-between" marginTop={hair}>
          <Text color="subtle" size="footnote">
            {name}
          </Text>
          <Box>
            <Text color={ACCENT} size="footnote">
              {'━'.repeat(filled)}
            </Text>
            <Text dimColor size="footnote">
              {'━'.repeat(BAR - filled)}
            </Text>
          </Box>
        </Box>
      )
    }

    if (isIssues) {
      const state = await read($, issues)
      const record = await read($, worked)
      const mine = new Set(record.map(one => one.key))
      const inPlan = planned.units.flatMap(one => [
        one.key,
        ...(one.ref === undefined ? [] : [one.ref]),
        ...one.subIssues.map(sub => sub.key),
      ])
      const lists = splitIssues(state, record, [...inPlan, planned.trackingKey ?? ''])
      const isWeek = e.requestId === WEEK
      const which = isWeek ? 'week' : 'undated'
      const isOpen = (await read($, openIssues)).includes(which)

      const issueRow = (one: ProjectIssue) => {
        const isQuiet = ['completed', 'canceled', 'duplicate'].includes(one.statusType)
        const aside = isWeek
          ? one.dueDate === undefined
            ? undefined
            : dayLabel(one.dueDate)
          : one.createdAt === undefined
            ? undefined
            : ago(now - one.createdAt)

        return (
          <Box key={`issue:${one.key}`} justifyContent="space-between">
            <Box flexShrink={1} alignItems="center">
              <Box flexShrink={0} alignItems="center">
                {/* Fixed widths: each mark has its own, and the keys must line up. */}
                <Box width={2} flexShrink={0}>
                  <Text color={ACCENT}>{mine.has(one.key) ? '•' : ' '}</Text>
                </Box>
                <Box width={3} flexShrink={0} alignItems="center">
                  {statusMark(markOf(one))}
                </Box>
                {one.url === undefined ? <Text>{one.key}</Text> : <Link href={one.url} label={one.key} />}
              </Box>
              <Text dimColor={isQuiet} wrap="truncate-end">
                {' '}
                {one.title}
              </Text>
            </Box>
            {aside !== undefined && (
              <Text dimColor size="caption" tabular>
                {' '}
                {aside}
              </Text>
            )}
          </Box>
        )
      }

      const rows = isWeek ? lists.week : lists.undated
      const shown = isOpen ? rows : rows.slice(0, ISSUES_SHOWN)
      const isCut = isWeek ? state.hasMoreDue : state.hasMoreUndated
      const session = isWeek ? lists.session : []
      const isMarked = [...shown, ...session].some(one => mine.has(one.key))
      const range =
        state.from === undefined || state.last === undefined ? '' : weekLabel(state.from, state.last)

      return (
        <Box flexDirection="column">
          <Box justifyContent="space-between" marginBottom={air}>
            {state.project !== undefined && state.projectUrl !== undefined ? (
              <Link href={state.projectUrl} label={state.project} />
            ) : (
              <Text dimColor size="caption">
                {state.project ?? 'Linear'}
              </Text>
            )}
            <Text dimColor size="caption">
              {join([isWeek ? range || undefined : 'not finished', state.readAt > 0 ? ago(now - state.readAt) : undefined])}
            </Text>
          </Box>
          {state.warning !== undefined && (
            <Text color="warning" size="footnote">
              {state.warning}
            </Text>
          )}
          {session.length > 0 && (
            <Box flexDirection="column" marginBottom={gap}>
              <Box marginBottom={air}>
                <Text size="heading" weight="medium">
                  This session
                </Text>
              </Box>
              {session.map(issueRow)}
            </Box>
          )}
          {(state.project !== undefined || state.warning === undefined) && (
            <Box marginBottom={air}>
              <Text size="heading" weight="medium">
                {isWeek ? 'Due this week' : 'No due date'}
              </Text>
            </Box>
          )}
          {state.project === undefined && state.readAt === 0 && state.warning === undefined && (
            <Text dimColor size="footnote">
              reading issues…
            </Text>
          )}
          {state.project === undefined && state.readAt > 0 && (
            <Box flexDirection="column">
              <Text dimColor size="footnote">
                No Linear project found for this session.
              </Text>
              <Text dimColor size="caption">
                {`Set it in ${PROJECT_FILE}: {"project": "<id, slug or URL>"}`}
              </Text>
            </Box>
          )}
          {state.project !== undefined && rows.length === 0 && (
            <Text dimColor size="footnote">
              {isWeek ? 'Nothing due this week.' : 'Every open issue has a due date.'}
            </Text>
          )}
          {shown.map(issueRow)}
          {rows.length > ISSUES_SHOWN && (
            <Box marginTop={hair}>
              <Button
                key="more-issues"
                plain
                onPress={() =>
                  void update($, openIssues, was =>
                    was.includes(which) ? was.filter(one => one !== which) : [...was, which],
                  )
                }
              >
                <Text color={ACCENT} size="footnote">
                  {isOpen ? 'Less' : `More (${rows.length - ISSUES_SHOWN}${isCut ? '+' : ''})`}
                </Text>
              </Button>
            </Box>
          )}
          {state.missingIn !== undefined && (
            <Box flexDirection="column" marginTop={air}>
              {state.project !== undefined && (
                <Text dimColor size="caption">
                  This repository has no {PROJECT_FILE}.
                </Text>
              )}
              <Box>
                {sent[SETUP] === undefined ? (
                  <Button key="setup-project" onPress={() => void setUpProject($, state)}>
                    Set up the Linear project
                  </Button>
                ) : (
                  <Text dimColor size="footnote">
                    Sent to the chat.
                  </Text>
                )}
              </Box>
            </Box>
          )}
          {isCut && (isOpen || rows.length <= ISSUES_SHOWN) && (
            <Text dimColor size="caption">
              Linear has more than these {rows.length}.
            </Text>
          )}
          <Box justifyContent="space-between" marginTop={gap}>
            <Box>
              {isMarked && (
                <Text dimColor size="caption">
                  • worked on in this session
                </Text>
              )}
            </Box>
            <Button key="reload" plain hotkey="g" dimColor onPress={() => refreshIssues($)}>
              <Text dimColor size="caption">
                reload
              </Text>
            </Button>
          </Box>
        </Box>
      )
    }

    return (
      <Box flexDirection="column">
        <Box justifyContent="flex-end">
          <Text dimColor size="caption">
            {last > 0 ? ago(now - last) : '—'}
          </Text>
        </Box>

        {hasPlan && (
          <Box flexDirection="column">
            <Box justifyContent="space-between" marginBottom={air}>
              <Text
                color={planned.title !== undefined ? 'subtle' : undefined}
                size={planned.title !== undefined ? 'caption' : 'heading'}
                weight={planned.title !== undefined ? undefined : 'medium'}
              >
                Plan
              </Text>
              {planned.trackingKey !== undefined && (
                <Text dimColor size="caption">
                  {planned.trackingKey}
                </Text>
              )}
            </Box>
            {planned.title !== undefined && (
              <Box marginBottom={air}>
                <Text size="heading" weight="medium">
                  {planned.title}
                </Text>
              </Box>
            )}
            {planned.isLoading && planned.units.length === 0 && (
              <Text dimColor size="footnote">
                reading issues…
              </Text>
            )}
            {isUnplanned && (
              <Box flexDirection="column">
                <Text dimColor size="footnote">
                  No plan yet.
                </Text>
                <Text dimColor size="caption" wrap="truncate-end">
                  Approve a plan to see its phases here.
                </Text>
              </Box>
            )}
            {planned.warning !== undefined && (
              <Text color="warning" size="footnote">
                {planned.warning}
              </Text>
            )}
            {planned.phases.map(name => (
              <Box key={`group:${name}`} flexDirection="column">
                {phaseLine(name)}
                {(name === 'Tasks' || name === 'Other work') && (planned.hidden ?? 0) > 0 && (
                  <Text dimColor size="caption">
                    +{planned.hidden} earlier done
                  </Text>
                )}
                {planned.units.filter(one => one.phase === name).map(unitRow)}
              </Box>
            ))}
          </Box>
        )}

        {hasPlan && (planned.blockers ?? []).length > 0 && (
          <Box flexDirection="column" marginTop={gap}>
            <Box justifyContent="space-between" marginBottom={air}>
              <Text size="heading" weight="medium">
                Blockers
              </Text>
              <Text color="error">{(planned.blockers ?? []).length}</Text>
            </Box>
            {(planned.blockers ?? []).map(blockerRow)}
          </Box>
        )}

        {hasPlan && pulls.length > 0 && (
          <Box flexDirection="column" marginTop={gap}>
            <Box marginBottom={air}>
              <Text size="heading" weight="medium">
                Pull requests
              </Text>
            </Box>
            {pulls.map(prRow)}
          </Box>
        )}

        <Box flexDirection="column" marginTop={hasPlan ? gap : 0}>
          <Box marginBottom={air}>
            <Text size="heading" weight="medium">
              Deploys
            </Text>
          </Box>
          {list.length === 0 && (
            <Text dimColor size="footnote">
              {by.provider !== 'all' || by.project !== 'all' || by.status !== 'all'
                ? 'No builds match these filters. Press r to reset.'
                : isDone
                  ? 'Nothing finished yet.'
                  : 'No builds running.'}
            </Text>
          )}
          {list.map(deployRow)}
          {more > 0 && (
            <Box marginTop={hair}>
              <Button key="more" plain onPress={() => void showDone($)}>
                <Text color={ACCENT} size="footnote">
                  More ({more}) →
                </Text>
              </Button>
            </Box>
          )}
        </Box>

        {(!has.vercel || !has.netlify || !has.github) && (
          <Box flexDirection="column" marginTop={air}>
            {!has.vercel && (
              <Text color="warning" size="footnote">
                VERCEL_TOKEN missing
              </Text>
            )}
            {!has.netlify && (
              <Text color="warning" size="footnote">
                NETLIFY_AUTH_TOKEN missing
              </Text>
            )}
            {!has.github && (
              <Text color="warning" size="footnote">
                gh not signed in (GitHub deployments)
              </Text>
            )}
          </Box>
        )}

        <Box gap={1} marginTop={gap}>
          <Button
            key="by:provider"
            plain
            hotkey="p"
            onPress={() =>
              void update($, filters, was => ({
                ...was,
                provider: cycle(PROVIDERS, was.provider),
              }))
            }
          >
            <Text
              color={by.provider === 'all' ? undefined : ACCENT}
              dimColor={by.provider === 'all'}
              size="caption"
            >
              {by.provider === 'all' ? 'provider' : by.provider}
            </Text>
          </Button>
          <Button
            key="by:project"
            plain
            hotkey="j"
            onPress={() =>
              void (async () => {
                const names = [
                  'all',
                  ...[...new Set(rows.map(one => one.project))].sort(),
                ]
                await update($, filters, was => ({
                  ...was,
                  project: cycle(names, was.project),
                }))
              })()
            }
          >
            <Text
              color={by.project === 'all' ? undefined : ACCENT}
              dimColor={by.project === 'all'}
              size="caption"
            >
              {by.project === 'all' ? 'project' : by.project}
            </Text>
          </Button>
          <Button
            key="by:status"
            plain
            hotkey="s"
            onPress={() =>
              void update($, filters, was => ({
                ...was,
                status: cycle(STATUSES, was.status),
              }))
            }
          >
            <Text
              color={by.status === 'all' ? undefined : ACCENT}
              dimColor={by.status === 'all'}
              size="caption"
            >
              {by.status === 'all' ? 'status' : by.status}
            </Text>
          </Button>
          <Button
            key="by:reset"
            plain
            hotkey="r"
            onPress={() =>
              void update($, filters, () => ({
                provider: 'all' as const,
                project: 'all',
                status: 'all' as const,
              }))
            }
          >
            <Text dimColor size="caption">
              reset
            </Text>
          </Button>
          <Button
            key="redefine"
            plain
            hotkey="n"
            dimColor
            onPress={() => void redefinePlan($).catch(() => undefined)}
          >
            <Text dimColor size="caption">
              redefine
            </Text>
          </Button>
          <Button
            key="reload"
            plain
            hotkey="g"
            dimColor
            onPress={() =>
              void (async () => {
                await poll($).catch(() => false)
                await syncPlan($)
                refreshIssues($)
              })()
            }
          >
            <Text dimColor size="caption">
              reload
            </Text>
          </Button>
        </Box>
      </Box>
    )
  })
}
