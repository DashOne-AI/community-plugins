import type { PullRequest } from '../types'

/** Characters of a branch the PR row shows. */
export const BRANCH_CHARS = 30

const PR_URL = /github\.com\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)\/pull\/(\d+)/g

/** The pull requests a text links to, repository in lower case, each once. */
export const prRefsIn = (text: string): { repo: string; number: number }[] => {
  const found = new Map<string, { repo: string; number: number }>()
  for (const hit of text.matchAll(PR_URL)) {
    const repo = (hit[1] ?? '').toLowerCase()
    const number = Number(hit[2])
    if (repo !== '' && Number.isSafeInteger(number) && number > 0) {
      found.set(`${repo}#${number}`, { repo, number })
    }
  }

  return [...found.values()]
}

/** A branch name cut to `BRANCH_CHARS`, the last of them an ellipsis when it was longer. */
export const clip = (name: string | undefined): string => {
  if (name === undefined || name === '') return '?'

  return name.length > BRANCH_CHARS ? `${name.slice(0, BRANCH_CHARS - 1)}…` : name
}

/** The status icon of a PR and the colour Claude Code gives it: open green, draft grey, merged purple, closed red. */
export const prMark = (state: PullRequest['state']): { glyph: string; tone: string } => {
  if (state === 'open') return { glyph: '●', tone: 'success' }
  if (state === 'draft') return { glyph: '○', tone: 'subtle' }
  if (state === 'merged') return { glyph: '●', tone: 'merged' }
  if (state === 'closed') return { glyph: '✕', tone: 'error' }

  return { glyph: '○', tone: 'subtle' }
}

/** What `gh pr view --json state,isDraft,...` says, as the PR's fields; undefined when it is not a PR. */
export const readPr = (
  json: unknown,
): Pick<PullRequest, 'state' | 'head' | 'base' | 'title' | 'url'> | undefined => {
  if (json === null || typeof json !== 'object') return undefined
  const row = json as Record<string, unknown>
  const text = (value: unknown): string | undefined =>
    typeof value === 'string' && value !== '' ? value : undefined
  const raw = String(row.state ?? '').toUpperCase()
  if (raw !== 'OPEN' && raw !== 'MERGED' && raw !== 'CLOSED') return undefined
  const state: PullRequest['state'] =
    raw === 'MERGED' ? 'merged' : raw === 'CLOSED' ? 'closed' : row.isDraft === true ? 'draft' : 'open'

  return {
    state,
    head: text(row.headRefName),
    base: text(row.baseRefName),
    title: text(row.title),
    url: text(row.url) ?? '',
  }
}

const RANK: Record<PullRequest['state'], number> = {
  open: 0,
  draft: 0,
  unknown: 1,
  merged: 2,
  closed: 2,
}

/**
 * The rows the pane shows: live PRs first, then finished ones, the newest named
 * first, `max` at most. One GitHub could not read (not a PR, or no access) is left out.
 */
export const shownPrs = (all: readonly PullRequest[], max: number): PullRequest[] =>
  all
    .filter(one => one.state !== 'unknown' || one.readAt === 0)
    .sort((a, b) => RANK[a.state] - RANK[b.state] || b.seenAt - a.seenAt)
    .slice(0, max)
