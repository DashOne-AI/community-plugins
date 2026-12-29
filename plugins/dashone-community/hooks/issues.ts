import type { IssuesState, ProjectIssue, WorkedIssue } from '../types'
import { workSaidIn } from './commands'
import { asArray, asObject, text } from './linear'

const KEY = /\b([A-Z][A-Z0-9]{1,9}-\d+)\b/g
const ONE_KEY = /^[A-Z][A-Z0-9]{1,9}-\d+$/
// Shaped like a key, but a standard's or an algorithm's name.
const NOT_TEAMS = /^(?:UTF|SHA|ISO|RFC|AES|CVE|HTTP|TLS|SSL|MD|EC|RSA|GPT|ES|WCAG|ANSI|IEEE|RS|HS)-/

/** The Linear keys a text names, in order and once each. */
export const keysIn = (said: string): string[] => [
  ...new Set([...said.matchAll(KEY)].map(one => one[1] ?? '').filter(key => !NOT_TEAMS.test(key))),
]

const WRITES =
  /__(?:CreateIssue|UpdateIssue|BulkUpdateIssue|PostComment|save_issue|create_issue|update_issue|save_comment|create_comment)$/

/** An MCP result as an object, whether parsed, a JSON string or text blocks. */
const parsed = (value: unknown): Record<string, unknown> => {
  if (typeof value === 'string') {
    try {
      return asObject(JSON.parse(value))
    } catch {
      return {}
    }
  }
  if (Array.isArray(value)) {
    for (const block of value) {
      const held = parsed(asObject(block).text)
      if (Object.keys(held).length > 0) return held
    }

    return {}
  }
  const held = asObject(value)

  return Array.isArray(held.content) ? parsed(held.content) : held
}

const keyOf = (value: unknown): string | undefined => {
  const row = asObject(value)
  const key = text(row.identifier) ?? text(row.id)

  return key !== undefined && ONE_KEY.test(key) ? key : undefined
}

/**
 * The issues one tool call worked on: created, edited, commented, closed, or
 * named by a commit, a branch or a pull request. Reading an issue counts for
 * nothing. A key comes from the result where the input holds only an id.
 */
export const workedIn = (tool: string, input: Record<string, unknown>, result?: unknown): string[] => {
  if (tool === 'Bash') return keysIn(workSaidIn(String(input.command ?? '')))
  if (!WRITES.test(tool)) return []
  const out = parsed(result)
  const found = [
    keyOf(out.issue),
    keyOf(out),
    ...asArray(out.issues).flatMap(one => [keyOf(asObject(one).issue), keyOf(one)]),
    ...[input.id, input.issueId, asObject(input.target).id].map(one =>
      typeof one === 'string' && ONE_KEY.test(one) ? one : undefined,
    ),
  ]

  return [...new Set(found.filter((one): one is string => one !== undefined))]
}

/** The id of the issue a comment went to, when the call names it by id alone. */
export const commentedOn = (tool: string, input: Record<string, unknown>): string | undefined => {
  const target = asObject(input.target)
  const id = text(target.id)

  return tool.endsWith('__PostComment') && target.type === 'Issue' && id !== undefined && !ONE_KEY.test(id)
    ? id
    : undefined
}

const WORKED_KEPT = 100

/** The record with these keys as the newest; the oldest fall off past a hundred. */
export const noteWorked = (
  was: readonly WorkedIssue[],
  keys: readonly string[],
  now: number,
  isInRepo = false,
): WorkedIssue[] => {
  if (keys.length === 0) return [...was]
  const inRepo = new Set(was.filter(one => one.isInRepo === true).map(one => one.key))
  const added = keys.map(
    (key): WorkedIssue => ({ key, at: now, ...(isInRepo || inRepo.has(key) ? { isInRepo: true } : {}) }),
  )

  return [...was.filter(one => !keys.includes(one.key)), ...added].slice(-WORKED_KEPT)
}

const day = (at: Date): string => {
  const two = (n: number): string => String(n).padStart(2, '0')

  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`
}

/** The local week `now` falls in: its Monday, its Sunday and the Monday after. */
export const weekOf = (now: number): { from: string; last: string; to: string } => {
  const at = new Date(now)
  const back = (at.getDay() + 6) % 7
  // Built from calendar parts, so a clock change inside the week moves nothing.
  const plus = (n: number): string =>
    day(new Date(at.getFullYear(), at.getMonth(), at.getDate() - back + n))

  return { from: plus(0), last: plus(6), to: plus(7) }
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

const partsOf = (iso: string): [number, number, number] => {
  const [y, m, d] = iso.split('-').map(Number)

  return [y ?? 0, m ?? 1, d ?? 1]
}

/** `2026-12-29` → `Tue 29`. */
export const dayLabel = (iso: string): string => {
  const [y, m, d] = partsOf(iso)

  return `${DAYS[new Date(y, m - 1, d).getDay()]} ${d}`
}

/** `28 Dec – 3 Jan`. */
export const weekLabel = (from: string, last: string): string => {
  const short = (iso: string): string => {
    const [, m, d] = partsOf(iso)

    return `${d} ${MONTHS[m - 1]}`
  }

  return `${short(from)} – ${short(last)}`
}

/** In progress, then open, then finished. */
const rankOf = (statusType: string): number =>
  statusType === 'started' ? 0 : ['completed', 'canceled', 'duplicate'].includes(statusType) ? 2 : 1

/** By state; then the nearest due date, or the newest when there is none. */
export const sortIssues = (issues: readonly ProjectIssue[]): ProjectIssue[] =>
  [...issues].sort(
    (a, b) =>
      rankOf(a.statusType) - rankOf(b.statusType) ||
      (a.dueDate ?? '').localeCompare(b.dueDate ?? '') ||
      (b.createdAt ?? 0) - (a.createdAt ?? 0) ||
      b.key.localeCompare(a.key, undefined, { numeric: true }),
  )

/**
 * The lists the two tabs draw, and the worked issues that fall in neither.
 * One of another project shows only when the plan holds it or a commit, a
 * branch or a pull request named it.
 */
export const splitIssues = (
  state: IssuesState,
  worked: readonly WorkedIssue[],
  planned: readonly string[] = [],
): { session: ProjectIssue[]; week: ProjectIssue[]; undated: ProjectIssue[] } => {
  const listed = new Set([...state.due, ...state.undated].map(one => one.key))
  const keys = new Set(worked.map(one => one.key))
  const related = new Set([...planned, ...worked.flatMap(one => (one.isInRepo === true ? [one.key] : []))])
  const belongs = (one: ProjectIssue): boolean =>
    state.project === undefined ||
    related.has(one.key) ||
    (one.project !== undefined && [state.projectId, state.project].includes(one.project))

  return {
    session: sortIssues(state.others.filter(one => keys.has(one.key) && !listed.has(one.key) && belongs(one))),
    week: sortIssues(state.due),
    undated: sortIssues(state.undated),
  }
}

/** What `.claude/linear-project.json` names: an id, a slug or a URL. */
export const projectIn = (json: string): string | undefined => {
  try {
    return text(asObject(JSON.parse(json)).project)
  } catch {
    return undefined
  }
}
