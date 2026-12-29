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

const octicon = (path: string, color: string): string =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16" fill="${color}"><path d="${path}"/></svg>`

const DRAFT = octicon(
  'M3.25 1A2.25 2.25 0 0 1 4 5.372v5.256a2.251 2.251 0 1 1-1.5 0V5.372A2.251 2.251 0 0 1 3.25 1Zm9.5 14a2.25 2.25 0 1 1 0-4.5 2.25 2.25 0 0 1 0 4.5ZM2.5 3.25a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0ZM3.25 12a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm9.5 0a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5ZM14 7.5a1.25 1.25 0 1 1-2.5 0 1.25 1.25 0 0 1 2.5 0Zm0-4.25a1.25 1.25 0 1 1-2.5 0 1.25 1.25 0 0 1 2.5 0Z',
  '#8b949e',
)

/**
 * GitHub's own pull request icons (Octicons, MIT License, GitHub Inc.) in
 * GitHub's colour for each state, where a surface draws SVG.
 */
export const PR_ICON: Record<PullRequest['state'], string> = {
  open: octicon(
    'M1.5 3.25a2.25 2.25 0 1 1 3 2.122v5.256a2.251 2.251 0 1 1-1.5 0V5.372A2.25 2.25 0 0 1 1.5 3.25Zm5.677-.177L9.573.677A.25.25 0 0 1 10 .854V2.5h1A2.5 2.5 0 0 1 13.5 5v5.628a2.251 2.251 0 1 1-1.5 0V5a1 1 0 0 0-1-1h-1v1.646a.25.25 0 0 1-.427.177L7.177 3.427a.25.25 0 0 1 0-.354ZM3.75 2.5a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm0 9.5a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm8.25.75a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Z',
    '#3fb950',
  ),
  draft: DRAFT,
  merged: octicon(
    'M5.45 5.154A4.25 4.25 0 0 0 9.25 7.5h1.378a2.251 2.251 0 1 1 0 1.5H9.25A5.734 5.734 0 0 1 5 7.123v3.505a2.25 2.25 0 1 1-1.5 0V5.372a2.25 2.25 0 1 1 1.95-.218ZM4.25 13.5a.75.75 0 1 0 0-1.5.75.75 0 0 0 0 1.5Zm8.5-4.5a.75.75 0 1 0 0-1.5.75.75 0 0 0 0 1.5ZM5 3.25a.75.75 0 1 0 0 .005V3.25Z',
    '#a78bfa',
  ),
  closed: octicon(
    'M3.25 1A2.25 2.25 0 0 1 4 5.372v5.256a2.251 2.251 0 1 1-1.5 0V5.372A2.251 2.251 0 0 1 3.25 1Zm9.5 5.5a.75.75 0 0 1 .75.75v3.378a2.251 2.251 0 1 1-1.5 0V7.25a.75.75 0 0 1 .75-.75Zm-2.03-5.273a.75.75 0 0 1 1.06 0l.97.97.97-.97a.748.748 0 0 1 1.265.332.75.75 0 0 1-.205.729l-.97.97.97.97a.751.751 0 0 1-.018 1.042.751.751 0 0 1-1.042.018l-.97-.97-.97.97a.749.749 0 0 1-1.275-.326.749.749 0 0 1 .215-.734l.97-.97-.97-.97a.75.75 0 0 1 0-1.06ZM2.5 3.25a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0ZM3.25 12a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm9.5 0a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Z',
    '#f85149',
  ),
  unknown: DRAFT,
}

/** Each repository's short name; `owner/name` where two owners share one. */
export const repoLabels = (all: readonly Pick<PullRequest, 'repo'>[]): Map<string, string> => {
  const repos = [...new Set(all.map(one => one.repo))]
  const short = (repo: string): string => repo.split('/').pop() ?? repo

  return new Map(
    repos.map(repo => [
      repo,
      repos.some(other => other !== repo && short(other) === short(repo)) ? repo : short(repo),
    ]),
  )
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
