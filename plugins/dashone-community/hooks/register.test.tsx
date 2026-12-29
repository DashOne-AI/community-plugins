import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'
import type { Engine } from 'claude-code/testing'
import { prReposIn, reposFromCommand } from './repos'
import {
  dayLabel,
  keysIn,
  noteWorked,
  projectIn,
  sortIssues,
  splitIssues,
  weekLabel,
  weekOf,
  workedIn,
} from './issues'
import { BRANCH_CHARS, clip, PR_ICON, prMark, prRefsIn, readPr, repoLabels, shownPrs } from './prs'

import {
  alignWork,
  blockedUnits,
  blockersIn,
  actionsIn,
  ledgerHintIn,
  ledgerOf,
  planInMessages,
  stepsOf,
  tasksIn,
  titleOf,
  wavesIn,
  workIn,
  workTitleIn,
  writtenPlan,
} from './plan'
import {
  dirsFromCommand,
  dirsInPrompt,
  envLabel,
  envOf,
  githubStatus,
  merge,
  repoList,
  slugOf,
  took,
} from './register'
import type { Deploy, PlanState, PlanUnit, ProjectIssue, PullRequest } from '../types'

const NOW = 1_700_000_000_000

// The four tabs in order, then the plan again so it ends in front.
const OPENED = ['deploys', 'deploys-week', 'deploys-undated', 'deploys-done', 'deploys']

const PANE = {
  plugin: 'dashone-community',
  component: 'Pane',
  props: {
    title: 'Deploys',
    isFocused: false,
    bodyColumns: 44,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 24 },
    view: {},
  },
} as const

const vercelBody = (state: string, createdAt: number): string =>
  JSON.stringify({
    deployments: [
      {
        uid: 'dpl_1',
        name: 'dashone-web',
        url: 'dashone-web-abc.vercel.app',
        state,
        target: null,
        created: createdAt,
        ready: state === 'READY' ? createdAt + 62_000 : undefined,
        inspectorUrl: 'https://vercel.com/dashone/dashone-web/dpl_1',
        meta: {
          githubOrg: 'Acme-Corp',
          githubRepo: 'example.com',
          githubCommitRef: 'feat/cors',
          githubCommitSha: 'a1b2c3d4e5f6',
          githubCommitMessage: 'Fix CORS allowlist for staging',
          githubCommitAuthorName: 'Sam Example',
          githubPrId: '428',
        },
      },
    ],
  })

const NETLIFY_SITES = JSON.stringify([
  {
    id: 'site_1',
    name: 'tesey-portal',
    admin_url: 'https://app.netlify.com/sites/tesey-portal',
    updated_at: '2026-11-25T00:00:00.000Z',
  },
])

const netlifyDeploys = (createdAt: number): string =>
  JSON.stringify([
    {
      id: 'dep_1',
      state: 'ready',
      context: 'deploy-preview',
      branch: 'chore/deps',
      commit_ref: '4c81aa0f1234',
      commit_url: 'https://github.com/tesey/portal/commit/4c81aa0f1234',
      title: 'Bump vite to 7.1',
      committer: 'Ada Example',
      created_at: new Date(createdAt).toISOString(),
      published_at: new Date(createdAt + 124_000).toISOString(),
      deploy_time: 124,
      deploy_ssl_url: 'https://tesey-portal-dep1.netlify.app',
      review_id: 341,
    },
  ])

/** Answers both providers' endpoints; `state` drives the Vercel one. */
const serve =
  (state: string, createdAt: number) =>
  (url: string): string => {
    if (url.includes('/v2/teams')) return JSON.stringify({ teams: [] })
    if (url.includes('/v6/deployments')) return vercelBody(state, createdAt)
    if (url.includes('/sites?filter=all')) return NETLIFY_SITES
    if (url.includes('/deploys?per_page')) return netlifyDeploys(createdAt)

    return JSON.stringify([])
  }

test('merge carries isSeen across and reports what just finished', () => {
  const one: Deploy = {
    key: 'vercel:a',
    provider: 'vercel',
    id: 'a',
    project: 'web',
    env: 'preview',
    status: 'building',
    createdAt: NOW - 10_000,
    isSeen: false,
  }

  const first = merge([], [one], NOW)
  expect(first.justFinished).toEqual([])
  expect(first.rows[0]?.isSeen).toBe(false)

  const done = { ...one, status: 'ready' as const, finishedAt: NOW }
  const second = merge(first.rows, [done], NOW)
  expect(second.justFinished.length).toBe(1)
  expect(second.rows[0]?.isSeen).toBe(false)

  // Seen once, it stays seen through later polls.
  const seen = second.rows.map(row => ({ ...row, isSeen: true }))
  expect(merge(seen, [done], NOW).rows[0]?.isSeen).toBe(true)

  // A build this code has never held, finished long ago, is already history.
  const old = { ...done, key: 'vercel:b', createdAt: NOW - 3_600_000, finishedAt: NOW - 3_600_000 }
  expect(merge([], [old], NOW).rows[0]?.isSeen).toBe(true)
})

test('a running build lists with its pull request, on every surface', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v', NETLIFY_AUTH_TOKEN: 'n' })
  const body = serve('BUILDING', NOW - 40_000)

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('http.fetch', (_, e) => ({
    value: { status: 200, ok: true, headers: {}, text: body(e.url) },
  }))

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
    const live = await $.ui.mount({ ...PANE, surface, requestId: 'deploys' })

    expect((await live.find({ type: 'Button', key: 'open:vercel:dpl_1' })) !== undefined).toBe(true)
    expect((await live.find({ type: 'Text', text: /#428/ }))?.text).toBe(' #428')
    // A running build spins; the terminal, with no SVG, keeps a character.
    const spinner = await live.find({ type: 'Svg' })
    expect(spinner !== undefined).toBe(surface !== 'terminal')
    await live.unmount()

    const done = await $.ui.mount({ ...PANE, surface, requestId: 'deploys-done' })
    // The ready build is history at once; the running one is not.
    expect((await done.find({ type: 'Button', key: 'open:netlify:dep_1' })) !== undefined).toBe(true)
    expect(await done.find({ type: 'Button', key: 'open:vercel:dpl_1' })).toBe(undefined)
    await done.unmount()
  }
})

test('a build that finishes raises one toast and waits in the live tab', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  const toasts: string[] = []
  let state = 'BUILDING'

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', () => ({ value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', (_, e) => {
    toasts.push(e.text)

    return { value: undefined }
  })
  on('http.fetch', (_, e) => ({
    value: {
      status: 200,
      ok: true,
      headers: {},
      text: serve(state, NOW - 40_000)(e.url),
    },
  }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(1_000)
  expect(toasts).toEqual([])

  state = 'READY'
  await clock.advance(8_000)

  expect(toasts.length).toBe(1)
  expect(toasts[0]).toBe('dashone-web — ready in 1m 02s')

  const live = await $.ui.mount({ ...PANE, surface: 'terminal', requestId: 'deploys' })
  expect((await live.find({ type: 'Button', key: 'open:vercel:dpl_1' })) !== undefined).toBe(true)
  await live.unmount()
})

test('a missing token is named in the pane and the other provider still lists', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', () => ({ value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
  on('ui.status', () => ({ value: undefined }))
  on('http.fetch', (_, e) => ({
    value: {
      status: 200,
      ok: true,
      headers: {},
      text: serve('BUILDING', NOW - 40_000)(e.url),
    },
  }))

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })

  expect((await live.find({ type: 'Text', text: /NETLIFY_AUTH_TOKEN missing/ })) !== undefined).toBe(true)
  expect((await live.find({ type: 'Text', text: /VERCEL_TOKEN missing/ })) === undefined).toBe(true)
  expect((await live.find({ type: 'Button', key: 'open:vercel:dpl_1' })) !== undefined).toBe(true)
  await live.unmount()
})

test('a finished build belongs to the Done tab once it is old', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { NETLIFY_AUTH_TOKEN: 'n' })

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', () => ({ value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
  on('ui.status', () => ({ value: undefined }))
  on('http.fetch', (_, e) => ({
    value: {
      status: 200,
      ok: true,
      headers: {},
      text: serve('BUILDING', NOW - 3_600_000)(e.url),
    },
  }))

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const done = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-done' })
  expect((await done.find({ type: 'Button', key: 'open:netlify:dep_1' })) !== undefined).toBe(true)
  await done.unmount()

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  // It stays in sight on the live tab too, as one of the last results.
  expect((await live.find({ type: 'Button', key: 'open:netlify:dep_1' })) !== undefined).toBe(true)
  expect(await live.find({ type: 'Button', key: 'more' })).toBe(undefined)
  await live.unmount()
})

/** Two ready production builds: the older one is the only rollback target. */
const TWO_PROD = (createdAt: number): string =>
  JSON.stringify({
    deployments: [
      {
        uid: 'dpl_new',
        name: 'dashone-web',
        url: 'dashone-web.vercel.app',
        state: 'READY',
        target: 'production',
        created: createdAt,
        ready: createdAt + 30_000,
        inspectorUrl: 'https://vercel.com/dashone/dashone-web/dpl_new',
        meta: { githubCommitRef: 'main', githubCommitSha: 'bbbbbbbb' },
      },
      {
        uid: 'dpl_old',
        name: 'dashone-web',
        url: 'dashone-web-old.vercel.app',
        state: 'READY',
        target: 'production',
        created: createdAt - 60_000,
        ready: createdAt - 30_000,
        inspectorUrl: 'https://vercel.com/dashone/dashone-web/dpl_old',
        meta: { githubCommitRef: 'main', githubCommitSha: 'aaaaaaaa' },
      },
    ],
  })

const prodOnly = (createdAt: number) => (url: string): string => {
  if (url.includes('/v2/teams')) return JSON.stringify({ teams: [{ id: 'team_1' }] })
  if (url.includes('/v6/deployments')) return TWO_PROD(createdAt)

  return JSON.stringify([])
}

test('rebuild asks first and posts nothing when it is declined', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  const posts: string[] = []
  const asked: string[] = []

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('tool.call', (_, e, next) => {
    // Unmatched: a { tool } matcher costs this build's types more depth than
    // tsc follows, so the tool is read off the event.
    if (e.tool !== 'AskUserQuestion') return next(e)
    const question = e.questions[0]?.question ?? ''
    asked.push(question)

    return { result: { questions: e.questions, answers: { [question]: 'Cancel' } } }
  })
  on('http.fetch', (_, e) => {
    if (e.init?.method === 'POST') posts.push(e.url)

    return {
      value: {
        status: 200,
        ok: true,
        headers: {},
        text: serve('ERROR', NOW - 40_000)(e.url),
      },
    }
  })

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  await live.press({ key: 'open:vercel:dpl_1' })
  await live.press({ key: 'rebuild:vercel:dpl_1' })

  expect(asked.length).toBe(1)
  expect(/Rebuild dashone-web on vercel/.test(asked[0] ?? '')).toBe(true)
  expect(posts).toEqual([])
  await live.unmount()
})

test('rebuild posts a redeploy once it is confirmed', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  const posts: string[] = []

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('tool.call', (_, e, next) => {
    // Unmatched: a { tool } matcher costs this build's types more depth than
    // tsc follows, so the tool is read off the event.
    if (e.tool !== 'AskUserQuestion') return next(e)
    const question = e.questions[0]?.question ?? ''

    return { result: { questions: e.questions, answers: { [question]: 'Rebuild' } } }
  })
  on('http.fetch', (_, e) => {
    if (e.init?.method === 'POST') posts.push(e.url)

    return {
      value: {
        status: 200,
        ok: true,
        headers: {},
        text: serve('ERROR', NOW - 40_000)(e.url),
      },
    }
  })

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  await live.press({ key: 'open:vercel:dpl_1' })
  await live.press({ key: 'rebuild:vercel:dpl_1' })

  expect(posts.length).toBe(1)
  expect(posts[0]?.startsWith('https://api.vercel.com/v13/deployments')).toBe(true)
  await live.unmount()
})

test('rollback is offered on the older production build only', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  const posts: string[] = []

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('tool.call', (_, e, next) => {
    // Unmatched: a { tool } matcher costs this build's types more depth than
    // tsc follows, so the tool is read off the event.
    if (e.tool !== 'AskUserQuestion') return next(e)
    const question = e.questions[0]?.question ?? ''

    return { result: { questions: e.questions, answers: { [question]: 'Roll back' } } }
  })
  on('http.fetch', (_, e) => {
    if (e.init?.method === 'POST') posts.push(e.url)

    return {
      value: {
        status: 200,
        ok: true,
        headers: {},
        text: prodOnly(NOW - 3_600_000)(e.url),
      },
    }
  })

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const done = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-done' })

  // The build serving now offers no rollback: it would change nothing.
  await done.press({ key: 'open:vercel:dpl_new' })
  expect((await done.find({ key: 'rollback:vercel:dpl_new' })) === undefined).toBe(true)

  await done.press({ key: 'open:vercel:dpl_old' })
  expect((await done.find({ key: 'rollback:vercel:dpl_old' })) !== undefined).toBe(true)

  await done.press({ key: 'rollback:vercel:dpl_old' })
  expect(posts.length).toBe(1)
  expect(posts[0]).toBe(
    'https://api.vercel.com/v9/projects/dashone-web/rollback/dpl_old?teamId=team_1',
  )
  await done.unmount()
})

const PLAN_TEXT = [
  'Execution mode: multi-agent',
  'Tracking issue: DAS-317',
  '',
  '## Phase 1 — Discovery',
  '## Phase 2 — Rollout',
].join('\n')

const LEDGER = {
  id: 'DAS-317',
  title: 'CORS allowlist',
  project: { name: 'CORS' },
}

const PROJECT_ISSUES = {
  issues: [
    LEDGER,
    {
      id: 'DAS-318',
      title: '[Phase 1] Origin-reflective CORS',
      parentId: 'DAS-317',
      status: { name: 'Done' },
      statusType: 'completed',
      projectMilestone: { name: 'Discovery' },
      url: 'https://linear.app/x/issue/DAS-318',
    },
    {
      id: 'DAS-319',
      title: 'Allowlist por ambiente',
      description: 'Refleja el origen solo si calza con el dominio base.',
      parentId: 'DAS-317',
      status: { name: 'In Progress' },
      statusType: 'started',
      projectMilestone: { name: 'Discovery' },
      url: 'https://linear.app/x/issue/DAS-319',
      attachments: [{ url: 'https://github.com/Acme-Corp/example.com/issues/412' }],
    },
    {
      id: 'DAS-321',
      title: 'Migrar staging',
      parentId: 'DAS-317',
      status: { name: 'Todo' },
      statusType: 'unstarted',
      projectMilestone: { name: 'Rollout' },
    },
    {
      id: 'DAS-331',
      title: 'Normalizar el patrón',
      parentId: 'DAS-319',
      status: { name: 'Done' },
      statusType: 'completed',
      url: 'https://linear.app/x/issue/DAS-331',
    },
  ],
}

const MILESTONES = { milestones: [{ name: 'Discovery' }, { name: 'Rollout' }] }

const linearBlock = (value: unknown) => ({
  value: {
    isError: false,
    content: [{ type: 'text' as const, text: JSON.stringify(value) }],
  },
})

/** Answers the three Linear reads the plan loader makes. */
const wireLinear = (on: On) => {
  on('tool.list', () => ({
    value: [
      { name: 'mcp__linear__list_issues', description: 'Linear issues', mcp: true },
      { name: 'mcp__linear__list_milestones', description: '', mcp: true },
    ],
  }))
  on('mcp.call', (_, e) => {
    if (e.tool === 'get_issue') {
      return linearBlock(PROJECT_ISSUES.issues.find(one => one.id === e.args.id) ?? LEDGER)
    }
    if (e.tool === 'list_issues') return linearBlock(PROJECT_ISSUES)
    if (e.tool === 'list_milestones') return linearBlock(MILESTONES)

    return linearBlock({})
  })
}

const wireQuiet = (on: On, body: object = {}, root?: string) => {
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('process.run', (_, e) => ({
    value: {
      exitCode: root !== undefined && e.argv.includes('--show-toplevel') ? 0 : 1,
      stdout: root === undefined ? '' : `${root}\n`,
      stderr: '',
      isStdoutTruncated: false,
      isStderrTruncated: false,
    },
  }))
  on('http.fetch', () => ({
    value: { status: 200, ok: true, headers: {}, text: JSON.stringify(body) },
  }))
}

test('the plan lists its units by phase, sub-issues behind the parent', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  wireLinear(on)
  on('tool.call', (_, e, next) => {
    if (e.tool !== 'ExitPlanMode') return next(e)

    return { result: { plan: PLAN_TEXT, isAgent: false } }
  })

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)
  // `$.tool.call` narrows across every tool's input union, which costs this
  // build's declarations more type depth than tsc will follow; the kit still
  // checks what comes back.
  await ($.tool.call as unknown as (args: { tool: string }) => Promise<unknown>)({
    tool: 'ExitPlanMode',
  })
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })

  expect((await pane.find({ type: 'Text', text: /^Plan$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Discovery/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Rollout/ })) !== undefined).toBe(true)

  // The `[Phase 1]` prefix is taken off the title the pane draws.
  expect((await pane.find({ type: 'Text', text: /Origin-reflective CORS/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /\[Phase 1\]/ })) === undefined).toBe(true)

  // A sub-issue is the level below: not drawn until its parent is opened.
  expect((await pane.find({ type: 'Text', text: /Normalizar/ })) === undefined).toBe(true)

  await pane.press({ key: 'u:DAS-319' })

  expect((await pane.find({ type: 'Text', text: /Normalizar/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /dominio base/ })) !== undefined).toBe(true)

  await pane.press({ key: 'u:DAS-319' })
  expect((await pane.find({ type: 'Text', text: /Normalizar/ })) === undefined).toBe(true)
  await pane.unmount()
})

test('a plan with no tracking issue shows its own steps', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  wireLinear(on)
  on('tool.call', (_, e, next) => {
    if (e.tool !== 'ExitPlanMode') return next(e)

    return { result: { plan: 'Build the thing.\n\n## Phase 1 — Do it', isAgent: false } }
  })

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)
  // `$.tool.call` narrows across every tool's input union, which costs this
  // build's declarations more type depth than tsc will follow; the kit still
  // checks what comes back.
  await ($.tool.call as unknown as (args: { tool: string }) => Promise<unknown>)({
    tool: 'ExitPlanMode',
  })
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  // No ledger and no issues: the written step is what shows.
  expect((await pane.find({ type: 'Text', text: /Do it/ })) !== undefined).toBe(true)
  await pane.unmount()
})

test('with no plan the Plan heading says there is none yet', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /^Plan$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /^No plan yet\.$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /^Deploys$/ })) !== undefined).toBe(true)
  await pane.unmount()
})

test('a project the recent page leaves out is still listed', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  const asked: string[] = []
  on('http.fetch', (_, e) => {
    asked.push(e.url)
    let body: unknown = {}
    if (e.url.includes('/v9/projects')) {
      body = { projects: [{ id: 'prj_quiet', name: 'quiet-app' }] }
    } else if (e.url.includes('projectId=prj_quiet')) {
      body = {
        deployments: [
          { uid: 'dpl_q', name: 'quiet-app', state: 'BUILDING', created: NOW - 5_000 },
        ],
      }
    }

    return { value: { status: 200, ok: true, headers: {}, text: JSON.stringify(body) } }
  })

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await live.find({ type: 'Button', key: 'open:vercel:dpl_q' })) !== undefined).toBe(true)
  await live.unmount()

  // The per-project read is held between polls.
  await clock.advance(8_000)
  expect(asked.filter(url => url.includes('projectId=prj_quiet')).length).toBe(1)
})

test('a build Netlify canceled itself is not drawn as a failure', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { NETLIFY_AUTH_TOKEN: 'n' })
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('http.fetch', (_, e) => {
    const body = e.url.includes('/sites?filter=all')
      ? NETLIFY_SITES
      : JSON.stringify([
          {
            id: 'dep_c',
            state: 'error',
            error_message: "Failed during stage 'checking build content for changes': Canceled build due to no content change",
            created_at: new Date(NOW - 5_000).toISOString(),
          },
        ])

    return { value: { status: 200, ok: true, headers: {}, text: body } }
  })

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const done = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-done' })
  expect((await done.find({ type: 'Text', text: /✕/ })) !== undefined).toBe(true)
  await done.unmount()
})

test('/deploys reopens a missing tab and closes only when all four are open', async ($, on) => {
  const opened: string[] = []
  const closed: string[] = []
  let panes = ['deploys']
  const row = (id: string) => ({ id, title: id, isShown: true, isFocused: false, isPlaced: true })
  on('ui.panes', () => ({ value: panes.map(row) }))
  on('ui.open', (_, e) => {
    opened.push(e.id)

    return { value: { isPlaced: true } }
  })
  on('ui.close', (_, e) => {
    closed.push(e.id)

    return { value: undefined }
  })
  const run = () =>
    ($.command.run as unknown as (args: object) => Promise<unknown>)({
      command: 'deploys',
      args: '',
    })

  await run()
  expect(opened).toEqual(OPENED)
  expect(closed).toEqual([])

  panes = ['deploys', 'deploys-done']
  await run()
  expect(closed).toEqual([])

  panes = ['deploys', 'deploys-week', 'deploys-undated', 'deploys-done']
  await run()
  expect(closed).toEqual(panes)
})

test('repository slugs and prompt directories are read', () => {
  expect(slugOf('git@github.com:Acme-Corp/example.com.git')).toBe('acme-corp/example.com')
  expect(slugOf('https://github.com/tesey/portal')).toBe('tesey/portal')
  expect(slugOf(undefined)).toBe(undefined)
  expect(
    dirsInPrompt(
      [' - Primary working directory: /tmp/scratch', ' - Additional working directories:', '  - /work/a', '  - /work/my repo', ' - Platform: darwin'].join('\n'),
    ),
  ).toEqual(['/tmp/scratch', '/work/a', '/work/my repo'])
})

const scopeCase = (remote: string, shows: boolean) => async ($: Engine, on: On) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v', NETLIFY_AUTH_TOKEN: 'n' })
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('process.run', () => ({
    value: { exitCode: 0, stdout: remote, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('http.fetch', (_, e) => ({
    value: { status: 200, ok: true, headers: {}, text: serve('BUILDING', NOW - 40_000)(e.url) },
  }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  const done = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-done' })
  expect((await live.find({ type: 'Button', key: 'open:vercel:dpl_1' })) !== undefined).toBe(true)
  // The Netlify build of another repository.
  const other =
    (await live.find({ type: 'Button', key: 'open:netlify:dep_1' })) ??
    (await done.find({ type: 'Button', key: 'open:netlify:dep_1' }))
  expect(other !== undefined).toBe(shows)
  await live.unmount()
  await done.unmount()
}

test('only the session repository deploys show', scopeCase('git@github.com:Acme-Corp/example.com.git', false))

test('a session repository with no deploys shows them all', scopeCase('git@github.com:someone/else.git', true))

test('reset puts every filter back to all', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('http.fetch', (_, e) => ({
    value: { status: 200, ok: true, headers: {}, text: serve('BUILDING', NOW - 40_000)(e.url) },
  }))

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  const row = { key: 'open:vercel:dpl_1' }

  await pane.press({ key: 'by:provider' })
  await pane.press({ key: 'by:provider' })
  expect((await pane.find({ type: 'Button', ...row })) === undefined).toBe(true)

  expect((await pane.find({ type: 'Text', text: /match these filters/ })) !== undefined).toBe(true)

  await pane.press({ key: 'by:reset' })
  expect((await pane.find({ type: 'Button', ...row })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /^provider$/ })) !== undefined).toBe(true)
  await pane.unmount()
})

test('a plan already in the conversation is found, newest first', () => {
  const said = [
    { role: 'user', text: 'Plan and ledger: GitHub issue acme/app#854. Read it.', toolUses: [] },
    { role: 'assistant', text: '', toolUses: [{ tool: 'ExitPlanMode', input: { plan: '# Plan · DAS-995\n\ntext' } }] },
  ]
  expect(ledgerOf(planInMessages(said)?.text ?? '')).toBe('DAS-995')
  expect(ledgerOf(planInMessages(said.slice(0, 1))?.text ?? '')).toBe('acme/app#854')
  // A written plan wins over a later message that only names a ledger.
  expect(ledgerOf(planInMessages([...said].reverse())?.text ?? '')).toBe('DAS-995')
  expect(planInMessages([{ role: 'user', text: 'hola', toolUses: [] }])).toBe(undefined)
})

test('waves are read from a ledger, parentheses aside', () => {
  const waves = wavesIn('**Waves** (max 4):\n1. U0, U1 (then U5c as slots free up).\n2. U2 and U9, which need U0.\n\n## Next')
  expect([waves.get('U0'), waves.get('U2'), waves.get('U9'), waves.get('U5c')]).toEqual([1, 2, 2, undefined])
})

test('a ledger with no sub-issues shows itself, never the rest of the project', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('session.messages', () => ({
    value: [{ role: 'user' as const, text: 'Tracking issue: DAS-321', toolUses: [] }],
  }))
  on('tool.list', () => ({
    value: [
      { name: 'mcp__linear__list_issues', description: '', mcp: true },
      { name: 'mcp__linear__list_milestones', description: '', mcp: true },
    ],
  }))
  on('mcp.call', (_, e) => {
    if (e.tool === 'get_issue') {
      return linearBlock({ id: 'DAS-995', title: 'Rebuild the portal', status: 'In Progress', statusType: 'started' })
    }

    return linearBlock(e.tool === 'list_issues' ? { issues: [{ id: 'DAS-1', title: 'Unrelated', parentId: null }] } : {})
  })

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Button', key: 'u:DAS-995' })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Unrelated/ })) === undefined).toBe(true)
  await pane.unmount()
})

test('the environment dot follows the project or branch name, then production', () => {
  expect(envOf({ project: 'web', branch: 'main', env: 'production' })).toBe('prd')
  expect(envOf({ project: 'web', branch: 'staging', env: 'preview' })).toBe('stg')
  expect(envOf({ project: 'api-stg', branch: 'main', env: 'production' })).toBe('stg')
  expect(envOf({ project: 'api-dev', branch: 'main', env: 'production' })).toBe('dev')
  expect(envOf({ project: 'devtools', branch: 'feat/x', env: 'preview' })).toBe('dev')
})

test('a ledger Linear refuses is warned about with the reason', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('session.messages', () => ({
    value: [{ role: 'user' as const, text: 'Tracking issue: DAS-995', toolUses: [] }],
  }))
  on('tool.list', () => ({
    value: [
      { name: 'mcp__linear__list_issues', description: '', mcp: true },
      { name: 'mcp__linear__list_milestones', description: '', mcp: true },
    ],
  }))
  on('mcp.call', () => ({
    value: { isError: true, content: [{ type: 'text' as const, text: 'no such server' }] },
  }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect(
    (await pane.find({ type: 'Text', text: /DAS-995.*get_issue: no such server/ })) !== undefined,
  ).toBe(true)
  await pane.unmount()
})

test('a duration reads in its two largest units', () => {
  const seconds = [45, 62, 3_599, 3_600, 7_500, 86_399, 86_400, 273_600]
  expect(seconds.map(s => took(s * 1000))).toEqual([
    '45s', '1m 02s', '59m 59s', '1h 00m', '2h 05m', '23h 59m', '1d 00h', '3d 04h',
  ])
  expect(took(0)).toBe(undefined)
})

const WRITTEN = [
  '# Plan · Update DAS-995 and fix the 404',
  '',
  '## Context',
  'The plan in Linear (`Plan · DAS-995`) is out of date.',
  '',
  '## Pasos',
  '',
  '### 0. Add the review to the Linear plan',
  'The tables go in the document.',
  '### 1. Update the plan document',
  '- Rewrite **P5** with `save_document`',
  '- Sync `DAS-995`',
  '',
  '## Verification',
  '1. Read it back',
].join('\n')

test('a written plan gives its own steps, not the ledger it mentions', () => {
  const steps = stepsOf(WRITTEN)
  expect(steps.map(one => `${one.number} ${one.title}`)).toEqual([
    '0 Add the review to the Linear plan',
    '1 Update the plan document',
  ])
  expect(steps[1]?.bullets).toEqual(['Rewrite P5 with save_document', 'Sync DAS-995'])
  expect(stepsOf('# P\n\n## Steps\n1. One\n2. Two\n').map(one => one.title)).toEqual(['One', 'Two'])
})

test('the task list follows its updates', () => {
  const call = (input: Record<string, unknown>) => ({
    role: 'assistant',
    text: '',
    toolUses: [{ tool: 'mcp__ccd_turn__update_plan', input }],
  })
  const tasks = tasksIn([
    call({ items: [{ content: 'a', status: 'in_progress' }, { content: 'b', status: 'pending' }, { content: 'c', status: 'pending' }] }),
    call({ advance: true }),
    call({ done: [2], start: 3 }),
  ])
  expect(tasks.map(one => one.status)).toEqual(['completed', 'completed', 'in_progress'])
})

test('wrap_up checks off the task in progress, as the app does', () => {
  const call = (tool: string, input: Record<string, unknown>) => ({
    role: 'assistant',
    text: '',
    toolUses: [{ tool, input }],
  })
  const tasks = tasksIn([
    call('mcp__ccd_turn__update_plan', {
      items: [{ content: 'a', status: 'completed' }, { content: 'b', status: 'in_progress' }, { content: 'c', status: 'pending' }],
    }),
    call('mcp__ccd_turn__wrap_up', { recap: 'b done' }),
  ])
  expect(tasks.map(one => one.status)).toEqual(['completed', 'completed', 'pending'])
})

test('the ledger a loop names in its issues is found, newest last wins', () => {
  const bash = (command: string) => ({
    role: 'assistant',
    text: '',
    toolUses: [{ tool: 'Bash', input: { command } }],
  })
  const filed = (body: string) => bash(`gh issue create --body "${body}"`)
  expect(ledgerHintIn([filed('Parte de: #300\\nLinear: x')])).toBe('#300')
  expect(ledgerHintIn([filed('Part of: acme/app#12'), filed('Parte de: **#300**')])).toBe('#300')
  expect(ledgerHintIn([filed('Parte de: acme/app#12')])).toBe('acme/app#12')
  // The same words outside an issue call, or before a newer plan, name nothing.
  expect(ledgerHintIn([bash('echo "Parte de: #300"')])).toBe(undefined)
  const approved = { role: 'assistant', text: '', toolUses: [{ tool: 'ExitPlanMode', input: {} }] }
  expect(ledgerHintIn([filed('Parte de: #300'), approved])).toBe(undefined)
  // A template with no number names nothing.
  expect(ledgerHintIn([{ role: 'user', text: 'Parte de: <owner>/<repo>#<main-issue-number>', toolUses: [] }])).toBe(undefined)
})

test('a written plan shows the live phases of its ledger above its own steps', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('session.messages', () => ({
    value: [
      { role: 'assistant' as const, text: '', toolUses: [{ tool_use_id: '1', tool: 'ExitPlanMode', input: { plan: WRITTEN } }] },
      {
        role: 'assistant' as const,
        text: '',
        toolUses: [{ tool_use_id: '2', tool: 'Bash', input: { command: 'gh issue create --body "Parte de: #300"' } }],
      },
      {
        role: 'assistant' as const,
        text: '',
        toolUses: [
          {
            tool_use_id: '3',
            tool: 'mcp__ccd_turn__update_plan',
            input: { items: [{ content: 'Fase 6: review the diff', status: 'in_progress' }] },
          },
        ],
      },
    ],
  }))
  const ran: string[] = []
  on('process.run', (_, e) => {
    const args = e.argv.join(' ')
    ran.push(args)
    const out = (value: unknown) => ({
      value: { exitCode: 0, stdout: JSON.stringify(value), stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
    })
    if (args.startsWith('gh repo view')) return out({ nameWithOwner: 'acme/app' })
    if (args.startsWith('gh issue view 300')) return out({ number: 300, title: 'Portal', state: 'OPEN', url: 'u', body: '' })
    if (args.startsWith('gh issue list')) {
      return out([
        { number: 310, title: '[Fase 1] Routes without 404', state: 'CLOSED', url: 'u310', body: 'Parte de: #300' },
        { number: 315, title: '[Fase 6] Desktop hierarchy', state: 'OPEN', url: 'u315', body: 'Parte de: #300' },
        { number: 330, title: 'Follow-up: drawer focus', state: 'OPEN', url: 'u330', body: 'Parte de: #300' },
      ])
    }
    if (args.startsWith('gh pr list')) return out([])

    return { value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /Phase 1 · Routes without 404/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Phase 6 · Desktop hierarchy/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /^Phases$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Fase 6: review the diff/ })) !== undefined).toBe(true)
  expect(await pane.find({ type: 'Text', text: /^(Tasks|Other work)$/ })).toBe(undefined)
  expect((await pane.find({ type: 'Text', text: /Follow-up: drawer focus/ })) !== undefined).toBe(true)
  // The written steps stay, below, with no status the plan cannot give.
  expect((await pane.find({ type: 'Text', text: /Add the review to the Linear plan/ })) !== undefined).toBe(true)
  expect(ran.some(one => one.startsWith('gh issue view 300 --repo acme/app'))).toBe(true)
  await pane.unmount()
})

test('a written plan step carries no invented status', () => {
  const state = writtenPlan(WRITTEN, [])
  expect(state.units.map(one => one.statusType)).toEqual(['none', 'none'])
})

test('the pane draws the written plan and never asks Linear for it', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  const asked: string[] = []
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('mcp.call', (_, e) => {
    asked.push(e.tool)

    return linearBlock({})
  })
  on('session.messages', () => ({
    value: [
      { role: 'assistant' as const, text: '', toolUses: [{ tool_use_id: '1', tool: 'ExitPlanMode', input: { plan: WRITTEN } }] },
      { role: 'user' as const, text: 'Tracking issue: DAS-995', toolUses: [] },
    ],
  }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /Add the review to the Linear plan/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /fix the 404/ })) !== undefined).toBe(true)
  await pane.press({ key: 'u:1' })
  expect((await pane.find({ type: 'Text', text: /Rewrite P5 with save_document/ })) !== undefined).toBe(true)
  expect(asked).toEqual([])
  await pane.unmount()
})

test('the live tab keeps the last ten results and More opens Done', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  const opened: string[] = []
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', (_, e) => {
    opened.push(`${e.id}:${e.focus === true}`)

    return { value: { isPlaced: true } }
  })
  on('ui.panes', () => ({
    value: [{ id: 'deploys-done', title: 'Done', isShown: true, isFocused: true, isPlaced: true }],
  }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  const many = Array.from({ length: 13 }, (_, n) => ({
    uid: `d${n}`,
    name: 'web',
    state: n % 2 === 0 ? 'READY' : 'ERROR',
    created: NOW - (n + 1) * 3_600_000,
    ready: NOW - (n + 1) * 3_600_000 + 60_000,
  }))
  on('http.fetch', (_, e) => ({
    value: {
      status: 200,
      ok: true,
      headers: {},
      text: JSON.stringify(e.url.includes('/v6/deployments') ? { deployments: many } : {}),
    },
  }))

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await live.find({ type: 'Button', key: 'open:vercel:d9' })) !== undefined).toBe(true)
  expect(await live.find({ type: 'Button', key: 'open:vercel:d10' })).toBe(undefined)
  expect((await live.find({ type: 'Text', text: /More \(3\)/ })) !== undefined).toBe(true)
  await live.press({ key: 'more' })
  expect(opened).toContain('deploys-done:true')
  await live.unmount()

  const done = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-done' })
  expect((await done.find({ type: 'Button', key: 'open:vercel:d12' })) !== undefined).toBe(true)
  await done.unmount()
})

const phase = (n: number, key: string, aliases: string[]): PlanUnit => ({
  key,
  title: `Phase ${n}`,
  phase: 'Phases',
  phaseOrder: -1,
  status: 'Open',
  statusType: 'unstarted',
  githubUrls: [],
  subIssues: [],
  tag: `phase:${n}`,
  aliases,
  source: 'github',
})

test('tasks hang under the issue they belong to, the rest below', () => {
  const state: PlanState = {
    units: [phase(1, '#310', ['DAS-1041']), phase(6, '#315', ['DAS-1046', '#321'])],
    phases: ['Phases'],
    readAt: 0,
    isLoading: false,
  }
  const call = (tool: string, input: Record<string, unknown>) => ({
    role: 'assistant',
    text: '',
    toolUses: [{ tool, input }],
  })
  const list = (...items: [string, string][]) =>
    call('mcp__ccd_turn__update_plan', { items: items.map(([content, status]) => ({ content, status })) })
  const work = workIn([
    list(['Fase 1: gate', 'completed'], ['Fases 5 y 6: summary', 'completed']),
    // No number in the words: the commit made meanwhile names the issue.
    list(['Fix the More menu', 'completed']),
    call('Bash', { command: 'git commit -m "fix: sheets (DAS-1046)"' }),
    list(['Merge MAE#321', 'in_progress'], ['Tidy the notes', 'pending']),
  ])
  expect(work.map(one => one.content)).toEqual([
    'Fase 1: gate',
    'Fix the More menu',
    'Merge MAE#321',
    'Tidy the notes',
  ])

  const drawn = alignWork(state, work)
  const of = (key: string) => drawn.units.find(one => one.key === key)
  expect(of('#310')?.work?.map(one => one.title)).toEqual(['Fase 1: gate'])
  expect(of('#315')?.work?.map(one => one.title)).toEqual(['Fix the More menu', 'Merge MAE#321'])
  expect(of('#315')?.statusType).toBe('started')
  expect(drawn.phases).toEqual(['Phases', 'Other work'])
  expect(drawn.units.filter(one => one.phase === 'Other work').map(one => one.title)).toEqual(['Tidy the notes'])
})

test('the pane opens on Execution Plan, with the other tabs behind it', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  const opened: { id: string; focus?: boolean }[] = []

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', (_, e) => {
    opened.push({ id: e.id, focus: e.focus })

    return { value: { isPlaced: true } }
  })
  on('ui.panes', () => ({ value: [] }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(10)
  expect(opened.map(one => one.id)).toEqual(OPENED)
  expect(opened.at(-1)?.focus).toBe(true)

  opened.length = 0
  await $.command.run({ command: 'deploys', args: '' } as never)
  expect(opened.map(one => one.id)).toEqual(OPENED)
  expect(opened.at(-1)?.focus).toBe(true)

  opened.length = 0
  await $.command.run({ command: 'deploys', args: 'acme/app#12' } as never)
  expect(opened.map(one => one.id)).toEqual(OPENED)
  expect(opened.at(-1)?.focus).toBe(true)
})

test('titleOf takes the first heading and drops the Plan prefix', () => {
  expect(titleOf('# Plan · DAS-995: Fix the **404**\n\nBody')).toBe('DAS-995: Fix the 404')
  expect(titleOf('Intro\n# Ship the pane\n## Later')).toBe('Ship the pane')
  expect(titleOf('No heading here\n## Phase 1')).toBe(undefined)
  expect(titleOf('# Plan · ')).toBe(undefined)
})

test('workTitleIn is the first thing the person asked for', () => {
  const user = (text: string) => ({ role: 'user', text, toolUses: [] })
  const said = { role: 'assistant', text: 'On it', toolUses: [] }
  expect(workTitleIn([said, user('Fix the **CORS** list\nmore detail'), user('later')])).toBe('Fix the CORS list')
  expect(workTitleIn([user('<command-message>init</command-message>'), user('\n\n# Add `retries`')])).toBe('Add retries')
  expect(workTitleIn([user(`${'a'.repeat(100)}`)])).toBe(`${'a'.repeat(79)}…`)
  expect(workTitleIn([user('x'.repeat(80))])).toBe('x'.repeat(80))
  expect(workTitleIn([said])).toBe(undefined)
  expect(workTitleIn([])).toBe(undefined)
})

test('the plan block shows the issue title under a small Plan label', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  wireLinear(on)
  on('tool.call', (_, e, next) => {
    if (e.tool !== 'ExitPlanMode') return next(e)

    return { result: { plan: PLAN_TEXT, isAgent: false } }
  })

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)
  await ($.tool.call as unknown as (args: { tool: string }) => Promise<unknown>)({
    tool: 'ExitPlanMode',
  })
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /^Plan$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /^CORS allowlist$/ })) !== undefined).toBe(true)
  await pane.unmount()
})

test('work with no plan is titled by the first request', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  on('session.messages', () => ({
    value: [
      { role: 'user' as const, text: 'Make the deploy list scroll', toolUses: [] },
      {
        role: 'assistant' as const,
        text: '',
        toolUses: [
          {
            tool_use_id: '1',
            tool: 'mcp__ccd_turn__update_plan',
            input: { items: [{ content: 'Wire the scroll', status: 'in_progress' }] },
          },
        ],
      },
    ],
  }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /^Make the deploy list scroll$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Wire the scroll/ })) !== undefined).toBe(true)
  await pane.unmount()
})

const said = (role: 'assistant' | 'user', text: string, toolUses: unknown[] = []) => ({
  role,
  text,
  toolUses,
})

test('blockersIn reads BLOQUEADO and BLOCKED lines from the assistant', () => {
  const found = blockersIn([
    said('assistant', '**BLOQUEADO:** falta el token de Vercel\nSin él no hay deploys.') as never,
    said('assistant', '## BLOCKED\n\nNeed the staging database URL\nAsk Ada for it.') as never,
  ])
  expect(found.map(one => one.title)).toEqual([
    'falta el token de Vercel',
    'Need the staging database URL',
  ])
  expect(found[0]?.key).toBe('chat:falta-el-token-de-vercel')
  expect(found[0]?.detail).toBe('Sin él no hay deploys.')
  expect(found[1]?.detail).toBe('Ask Ada for it.')
  expect(found.every(one => one.source === 'chat')).toBe(true)
})

test('blockersIn ignores the user and DESBLOQUEADO opens nothing', () => {
  expect(blockersIn([said('user', 'BLOQUEADO: falta X') as never])).toEqual([])
  expect(blockersIn([said('assistant', 'DESBLOQUEADO: falta el token') as never])).toEqual([])
})

test('blockersIn lifts a blocker a later line resolves, and an approved plan resets', () => {
  const open = said('assistant', 'BLOQUEADO: falta el token de Vercel') as never
  expect(blockersIn([open, said('user', 'RESUELTO: falta el token de Vercel, ya está') as never])).toEqual([])
  // Accents and case do not matter; an empty marker lifts nothing.
  expect(blockersIn([open, said('assistant', 'UNBLOCKED: Falta él TOKEN') as never])).toEqual([])
  expect(blockersIn([open, said('assistant', 'RESUELTO:') as never]).length).toBe(1)
  expect(blockersIn([open, said('assistant', 'RESUELTO: otra cosa distinta') as never]).length).toBe(1)
  expect(
    blockersIn([
      open,
      said('assistant', 'Plan ready', [{ tool: 'ExitPlanMode', input: {} }]) as never,
    ]),
  ).toEqual([])
})

test('blockersIn keeps one row for a repeated title, with the latest detail', () => {
  const found = blockersIn([
    said('assistant', 'BLOQUEADO: falta el token\nprimero') as never,
    said('assistant', 'BLOQUEADO: falta el token\nsegundo') as never,
  ])
  expect(found.length).toBe(1)
  expect(found[0]?.detail).toBe('segundo')
})

const sub = (key: string, status: string, statusType: string, labels?: string[]) => ({
  key,
  title: `title ${key}`,
  status,
  statusType,
  url: `https://example.com/${key}`,
  labels,
})

const unitOf = (
  key: string,
  status: string,
  statusType: string,
  labels?: string[],
  subIssues: PlanUnit['subIssues'] = [],
): PlanUnit => ({
  ...sub(key, status, statusType, labels),
  phase: 'Plan',
  phaseOrder: 0,
  githubUrls: [],
  subIssues,
  source: 'linear',
})

test('blockedUnits flags units and sub-issues by status or label, never a finished one', () => {
  const state: PlanState = {
    units: [
      unitOf('DAS-1', 'Blocked', 'started'),
      unitOf('DAS-2', 'In Progress', 'started', ['bloqueado']),
      unitOf('DAS-3', 'In Progress', 'started', [], [sub('DAS-4', 'On Hold', 'unstarted')]),
      unitOf('DAS-5', 'Blocked', 'completed'),
      unitOf('DAS-6', 'Todo', 'unstarted', ['ui']),
    ],
    phases: ['Plan'],
    readAt: NOW,
    isLoading: false,
  }
  const found = blockedUnits(state)
  expect(found.map(one => one.key)).toEqual(['DAS-1', 'DAS-2', 'DAS-4'])
  expect(found.every(one => one.source === 'unit')).toBe(true)
  expect(found[0]?.detail).toBe('Blocked')
  expect(found[0]?.url).toBe('https://example.com/DAS-1')
})

const blockedChat = [
  { role: 'user' as const, text: 'Ship it', toolUses: [] },
  {
    role: 'assistant' as const,
    text: '**BLOQUEADO:** falta el token de Vercel\nSin él no hay deploys.',
    toolUses: [],
  },
]

test('the pane draws a Blockers section and opens a blocker', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  on('session.messages', () => ({ value: blockedChat }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /^Blockers$/ })) !== undefined).toBe(true)
  expect(
    (await pane.find({ type: 'Button', key: 'blocker:chat:falta-el-token-de-vercel' })) !== undefined,
  ).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Sin él no hay deploys/ })) === undefined).toBe(true)
  await pane.press({ key: 'blocker:chat:falta-el-token-de-vercel' })
  expect((await pane.find({ type: 'Text', text: /Sin él no hay deploys/ })) !== undefined).toBe(true)
  await pane.unmount()
})

test('with no blockers there is no Blockers section', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /^Blockers$/ })) === undefined).toBe(true)
  await pane.unmount()
})

test('a blocker raises one toast however many times the plan is read', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  const toasts: string[] = []
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', (_, e) => {
    toasts.push(e.text)

    return { value: undefined }
  })
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('http.fetch', () => ({
    value: { status: 200, ok: true, headers: {}, text: JSON.stringify({}) },
  }))
  on('session.messages', () => ({ value: blockedChat }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect(toasts.filter(one => one.startsWith('Blocker:'))).toEqual([
    'Blocker: falta el token de Vercel',
  ])
  await pane.unmount()
})

type NotifyCall = { text: string; title?: string; key?: string }

/** Quiet wiring plus a recorder for notify and cancelNotify. */
const wireBlockers = (on: On, notify: () => unknown = () => ({ value: { isSent: true, channel: 'client' } })) => {
  const sent: NotifyCall[] = []
  const cancelled: string[] = []
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('ui.notify', (_, e) => {
    sent.push({ text: e.text, title: e.title, key: e.key })

    return notify() as never
  })
  on('ui.cancelNotify', (_, e) => {
    cancelled.push(e.key)

    return { value: { isSent: true } }
  })
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('http.fetch', () => ({
    value: { status: 200, ok: true, headers: {}, text: JSON.stringify({}) },
  }))

  return { sent, cancelled }
}

test('a new blocker raises one system notification, and a second read does not repeat it', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  const { sent } = wireBlockers(on)
  on('session.messages', () => ({ value: blockedChat }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect(sent.length).toBe(1)
  expect(sent[0]?.title).toBe('Blocker')
  expect(sent[0]?.key).toBe('blocker:chat:falta-el-token-de-vercel')
  expect(sent[0]?.text).toBe('falta el token de Vercel\nSin él no hay deploys.')
  await pane.unmount()
})

test('a resolved blocker takes its notification back and may announce again', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  const { sent, cancelled } = wireBlockers(on)
  let said: unknown[] = [...blockedChat]
  on('session.messages', () => ({ value: said as never }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()
  expect(sent.length).toBe(1)
  expect(cancelled).toEqual([])

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  said = [...blockedChat, { role: 'assistant', text: 'RESUELTO: falta el token de Vercel', toolUses: [] }]
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect(cancelled).toEqual(['blocker:chat:falta-el-token-de-vercel'])

  said = [...blockedChat]
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect(sent.length).toBe(2)
  await pane.unmount()
})

const H1 = [
  'Listo el resto.',
  '',
  '**H1, lo único que te toca (2 min):**',
  '',
  '1. Abre [vercel.com/new](https://vercel.com/new/import) y elige el repo',
  '2. Dale Deploy.',
].join('\n')
const wrap = (ask: string, labels: string[]) => ({
  tool: 'mcp__ccd_turn__wrap_up',
  input: { recap: 'r', ask, actions: labels.map(label => ({ label })) },
})

test('actionsIn reads a "te toca" heading with its first step', () => {
  const found = actionsIn([said('assistant', H1) as never])
  expect(found.length).toBe(1)
  expect(found[0]?.key).toBe('you:h1')
  expect(found[0]?.source).toBe('you')
  expect(found[0]?.title).toBe('H1: Abre vercel.com/new y elige el repo')
})

test('actionsIn ignores the phrase mid-sentence and the person', () => {
  expect(actionsIn([said('assistant', 'Luego te toca revisar el PR cuando puedas.') as never])).toEqual([])
  expect(
    actionsIn([
      said('assistant', 'Falta probarlo en vivo: recarga el mod y espera el siguiente "te toca" en una sesión.') as never,
    ]),
  ).toEqual([])
  expect(actionsIn([said('assistant', 'Te toca: rotar el token de Vercel') as never]).map(one => one.title)).toEqual([
    'rotar el token de Vercel',
  ])
  expect(actionsIn([said('user', '**Lo que te toca:**\n1. algo') as never])).toEqual([])
})

test('actionsIn reads the wrap_up question, and a newer question replaces it', () => {
  const first = said('assistant', '', [wrap('¿Importas el repo en Vercel?', ['Ya lo importé', 'Después'])])
  const found = actionsIn([first as never])
  expect(found.map(one => one.title)).toEqual(['¿Importas el repo en Vercel?'])
  expect(found[0]?.answers).toEqual([{ label: 'Ya lo importé' }, { label: 'Después' }])
  const second = said('assistant', '', [wrap('¿Rotas el token?', ['Ya', 'Luego'])])
  expect(actionsIn([first as never, second as never]).map(one => one.title)).toEqual(['¿Rotas el token?'])
})

test('a heading and the wrap_up question of one turn make one row', () => {
  const found = actionsIn([
    said('user', 'sigue') as never,
    said('assistant', '', [wrap('¿Importas el repo?', ['Ya lo importé', 'Después'])]) as never,
    said('assistant', H1) as never,
  ])
  expect(found.map(one => one.key)).toEqual(['you:h1'])
})

test('the person saying it is done lifts the actions; "Después" does not', () => {
  const turn = [
    said('assistant', H1, [wrap('¿Importas el repo?', ['Ya lo importé', 'Después'])]) as never,
  ]
  expect(actionsIn([...turn, said('user', 'Ya lo importé') as never])).toEqual([])
  expect(actionsIn([...turn, said('user', 'listo, sigue') as never])).toEqual([])
  expect(actionsIn([...turn, said('user', 'Después') as never]).length).toBe(1)
  expect(actionsIn([...turn, said('assistant', 'RESUELTO: H1 importado') as never])).toEqual([])
  expect(
    actionsIn([...turn, said('assistant', 'Plan', [{ tool: 'ExitPlanMode', input: {} }]) as never]),
  ).toEqual([])
})

test('any reply but a later one lifts the question that offered it', () => {
  const asked = said('assistant', '', [wrap('¿Cómo se ve?', ['Se ve bien', 'Falta un ajuste', 'Después'])]) as never
  expect(actionsIn([asked, said('user', 'Falta un ajuste\nMe mandas captura') as never])).toEqual([])
  expect(actionsIn([asked, said('user', 'Después') as never]).length).toBe(1)
  expect(actionsIn([asked, said('user', 'otra cosa') as never]).length).toBe(1)
})

test('a blocker sends the reply pressed to the chat, once, and leaves when the turn ends', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireBlockers(on)
  const prompts: { text: string }[] = []
  on('prompt.submit', (_, e) => {
    prompts.push({ text: e.text })

    return { text: e.text } as never
  })
  const ask = {
    role: 'assistant',
    text: '',
    toolUses: [
      {
        tool: 'mcp__ccd_turn__wrap_up',
        input: { ask: '¿Cómo se ve?', actions: [{ label: 'Se ve bien', line: 'Mergeo el PR.' }, { label: 'Falta un ajuste' }] },
      },
    ],
  }
  let chat: unknown[] = [ask]
  on('session.messages', () => ({ value: chat as never }))
  on('turn.complete', () => ({ text: 'ok' }) as never)

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  const key = 'answer:you:ask:como-se-ve'
  // The replies stay folded until the question is opened.
  expect(await pane.find({ type: 'Button', key: `${key}:1` })).toBe(undefined)
  await pane.press({ key: 'blocker:you:ask:como-se-ve' })
  expect((await pane.find({ type: 'Button', key: `${key}:1` })) !== undefined).toBe(true)
  await pane.press({ key: `${key}:0` })
  await clock.settle()
  expect(prompts.map(one => one.text)).toEqual(['Se ve bien\nMergeo el PR.'])
  expect((await pane.find({ type: 'Button', key: `${key}:0` })) === undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Sent: Se ve bien/ })) !== undefined).toBe(true)

  chat = [ask, { role: 'user', text: prompts[0]?.text, toolUses: [] }]
  await $.turn.complete({ answer: 'ok' } as never)
  await clock.settle()
  expect((await pane.find({ type: 'Text', text: /^Blockers$/ })) === undefined).toBe(true)
  await pane.unmount()
})

test('an action of the person shows in Blockers with its own mark and notification', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  const { sent } = wireBlockers(on)
  on('session.messages', () => ({
    value: [{ role: 'user', text: 'Ship it', toolUses: [] }, { role: 'assistant', text: H1, toolUses: [] }] as never,
  }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /^Blockers$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Button', key: 'blocker:you:h1' })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /✋/ })) !== undefined).toBe(true)
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect(sent.length).toBe(1)
  expect(sent[0]?.title).toBe('Your turn')
  await pane.unmount()
})

test('a notify that rejects or is not sent breaks nothing', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireBlockers(on, () => {
    throw new Error('no channel')
  })
  on('session.messages', () => ({ value: blockedChat }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect((await pane.find({ type: 'Text', text: /^Blockers$/ })) !== undefined).toBe(true)
  await pane.unmount()
})

const planOf = (title: string, step: string): string =>
  [`# Plan · ${title}`, '', '## Pasos', '', `### 1. ${step}`, '- do it'].join('\n')

const approvedMessages = (...texts: string[]) =>
  texts.map((plan, at) => ({
    role: 'assistant' as const,
    text: '',
    toolUses: [{ tool_use_id: `p${at}`, tool: 'ExitPlanMode', input: { plan } }],
  }))

const oldWork = {
  role: 'assistant' as const,
  text: '',
  toolUses: [
    {
      tool_use_id: 'w1',
      tool: 'mcp__ccd_turn__update_plan',
      input: { items: [{ content: 'Old task from plan A', status: 'completed' }] },
    },
  ],
}

test('redefine drops the tasks and plan held, where reload keeps the tasks', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  let said: unknown[] = [...approvedMessages(planOf('Plan A', 'Step of A')), oldWork]
  on('session.messages', () => ({ value: said as never }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /Old task from plan A/ })) !== undefined).toBe(true)

  // The conversation now holds plan B and none of the old tasks.
  said = approvedMessages(planOf('Plan B', 'Step of B'))
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect((await pane.find({ type: 'Text', text: /Step of B/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Old task from plan A/ })) !== undefined).toBe(true)

  await pane.press({ key: 'redefine' })
  await clock.settle()
  expect((await pane.find({ type: 'Text', text: /^Plan B$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /Step of B/ })) !== undefined).toBe(true)
  expect(await pane.find({ type: 'Text', text: /Old task from plan A/ })).toBe(undefined)
  expect(await pane.find({ type: 'Text', text: /Step of A/ })).toBe(undefined)
  await pane.unmount()
})

test('/deploys refresh unpins a ledger and takes the conversation plan', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  on('session.messages', () => ({ value: approvedMessages(planOf('Plan B', 'Step of B')) as never }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()
  await $.command.run({ command: 'deploys', args: 'DAS-1' } as never)
  await clock.settle()

  // Pinned: a sync keeps the ledger, so the written plan does not show.
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /Step of B/ })).toBe(undefined)

  const out = await $.command.run({ command: 'deploys', args: 'refresh' } as never)
  await clock.settle()
  expect(out).toEqual({ text: 'Plan redefined from the conversation.' })
  expect((await pane.find({ type: 'Text', text: /Step of B/ })) !== undefined).toBe(true)
  // Unpinned: a later sync keeps following the conversation.
  await pane.press({ key: 'reload' })
  await clock.settle()
  expect((await pane.find({ type: 'Text', text: /Step of B/ })) !== undefined).toBe(true)
  await pane.unmount()
})

test('writing a plan file reads the plan again; another file does not', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  const PATH = '/x/.claude/plans/p.md'
  let onDisk = planOf('Plan A', 'Step of A')
  on('session.messages', () => ({
    value: [
      {
        role: 'assistant' as const,
        text: '',
        toolUses: [
          { tool_use_id: 'p', tool: 'ExitPlanMode', input: { plan: onDisk, planFilePath: PATH } },
        ],
      },
    ] as never,
  }))
  on('fs.read', () => ({ value: onDisk as never }))
  on('tool.call', () => ({ result: {} }))

  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await pane.find({ type: 'Text', text: /Step of A/ })) !== undefined).toBe(true)

  const call = $.tool.call as unknown as (args: object) => Promise<unknown>
  onDisk = planOf('Plan A', 'Step of A edited')
  await call({ tool: 'Write', file_path: '/x/notes.md', content: 'x' })
  await clock.advance(500)
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /Step of A edited/ })).toBe(undefined)

  await call({ tool: 'Edit', file_path: PATH, old_string: 'a', new_string: 'b' })
  await clock.advance(500)
  await clock.settle()
  expect((await pane.find({ type: 'Text', text: /Step of A edited/ })) !== undefined).toBe(true)
  await pane.unmount()
})

test('dirsFromCommand finds the directories a command makes into a repository', () => {
  const at = (command: string): string[] => dirsFromCommand(command, '/work')
  expect(at('git clone git@github.com:acme/new.git')).toEqual(['/work/new'])
  expect(at('git clone https://github.com/acme/new')).toEqual(['/work/new'])
  expect(at('git clone https://github.com/acme/new.git site')).toEqual(['/work/site'])
  expect(at('git clone git@github.com:acme/new.git /abs/site')).toEqual(['/abs/site'])
  // Flags and their values are not the source or the destination.
  expect(
    at('git clone --depth 1 -b main --recurse-submodules --branch=x git@github.com:acme/new.git'),
  ).toEqual(['/work/new'])
  expect(at('git clone --branch main https://github.com/acme/new.git ../side')).toEqual(['/side'])
  expect(at('gh repo clone acme/new')).toEqual(['/work/new'])
  expect(at('gh repo clone https://github.com/acme/new.git here -- --depth 1')).toEqual(['/work/here'])
  expect(at('gh repo create acme/fresh --private --clone')).toEqual(['/work/fresh'])
  expect(at('gh repo create fresh --public --description "a b" --clone')).toEqual(['/work/fresh'])
  expect(at('gh repo create acme/fresh --private --source . --push')).toEqual(['/work'])
  expect(at('gh repo create fresh --source=apps/web --remote origin')).toEqual(['/work/apps/web'])
  // Created on GitHub only: nothing local to read.
  expect(at('gh repo create acme/fresh --private')).toEqual([])
  expect(at('git init')).toEqual(['/work'])
  expect(at('git init -b main app')).toEqual(['/work/app'])
  expect(at('git remote add origin git@github.com:acme/new.git')).toEqual(['/work'])
  expect(at('git remote set-url origin git@github.com:acme/new.git')).toEqual(['/work'])
  expect(at('git -C sub remote add origin git@github.com:acme/new.git')).toEqual(['/work/sub'])
  expect(at('git -C /abs remote set-url origin x')).toEqual(['/abs'])
  // A leading cd moves the rest; chained commands are read one by one.
  expect(at('cd /tmp/x && git clone git@github.com:acme/new.git')).toEqual(['/tmp/x/new'])
  expect(at('cd app; git init && git remote add origin x')).toEqual(['/work/app'])
  expect(at('mkdir a && git clone u/one.git && gh repo clone acme/two')).toEqual([
    '/work/one',
    '/work/two',
  ])
  expect(at('git status')).toEqual([])
  expect(at('echo git clone git@github.com:acme/new.git')).toEqual([])
  expect(at('git remote -v')).toEqual([])
  expect(at('git push origin main')).toEqual([])
  expect(at('')).toEqual([])
  // No absolute directory to resolve against.
  expect(dirsFromCommand('git init', '.')).toEqual([])
})

const RAN = { stderr: '', isStdoutTruncated: false, isStderrTruncated: false }

test('a directory with no remote at first joins the scope once it has one', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v', NETLIFY_AUTH_TOKEN: 'n' })
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  let remote: string | undefined
  let asked = 0
  on('process.run', (_, e) => {
    if (e.argv.includes('get-url')) asked += 1

    return {
      value:
        remote === undefined
          ? { exitCode: 1, stdout: '', ...RAN }
          : { exitCode: 0, stdout: remote, ...RAN },
    }
  })
  on('http.fetch', (_, e) => ({
    value: { status: 200, ok: true, headers: {}, text: serve('BUILDING', NOW - 40_000)(e.url) },
  }))

  const other = async (): Promise<boolean> => {
    const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
    const done = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-done' })
    const found =
      (await live.find({ type: 'Button', key: 'open:netlify:dep_1' })) ??
      (await done.find({ type: 'Button', key: 'open:netlify:dep_1' }))
    await live.unmount()
    await done.unmount()

    return found !== undefined
  }

  await $.session.start({ cwd: '/late', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)
  // No repository yet: every build shows.
  expect(await other()).toBe(true)
  expect(asked).toBe(1)

  // The remote arrives; the miss is held for a minute, then asked again.
  remote = 'git@github.com:Acme-Corp/example.com.git'
  await clock.advance(16_000)
  expect(asked).toBe(1)
  expect(await other()).toBe(true)

  await clock.advance(48_000)
  expect(asked).toBe(2)
  expect(await other()).toBe(false)

  // Found, it is not asked for again.
  await clock.advance(64_000)
  expect(asked).toBe(2)
})

test('a clone in the session adds its directory and polls five seconds later', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v', NETLIFY_AUTH_TOKEN: 'n' })
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  const read: string[] = []
  on('process.run', (_, e) => {
    const dir = e.argv[0] === 'git' && e.argv[1] === '-C' ? e.argv[2] : undefined
    if (dir !== undefined) read.push(dir)

    return {
      value:
        dir === '/work/new'
          ? { exitCode: 0, stdout: 'git@github.com:Acme-Corp/example.com.git', ...RAN }
          : { exitCode: 1, stdout: '', ...RAN },
    }
  })
  let polls = 0
  on('http.fetch', (_, e) => {
    if (e.url.includes('/v2/teams')) polls += 1

    return { value: { status: 200, ok: true, headers: {}, text: serve('READY', NOW - 40_000)(e.url) } }
  })
  on('tool.call', () => ({ result: {} }))

  const other = async (): Promise<boolean> => {
    const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
    const found = await live.find({ type: 'Button', key: 'open:netlify:dep_1' })
    await live.unmount()

    return found !== undefined
  }

  await $.session.start({ cwd: '/work', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)
  expect(polls).toBe(1)
  expect(read).toEqual(['/work'])
  expect(await other()).toBe(true)

  const call = $.tool.call as unknown as (args: object) => Promise<unknown>
  await call({ tool: 'Bash', command: 'git status' })
  await clock.advance(5_000)
  expect(polls).toBe(1)

  await call({ tool: 'Bash', command: 'git clone git@github.com:acme/new.git' })
  await clock.advance(4_999)
  expect(polls).toBe(1)
  await clock.advance(1)
  expect(polls).toBe(2)
  expect(read).toEqual(['/work', '/work/new'])
  // The clone's repository is the session's now: the other one's build goes.
  expect(await other()).toBe(false)
})

test('a session repository project off the recent page is read on every poll', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('process.run', (_, e) => ({
    value: e.argv.includes('get-url')
      ? { exitCode: 0, stdout: 'git@github.com:Acme/New.git', ...RAN }
      : { exitCode: 1, stdout: '', ...RAN },
  }))
  const asked: string[] = []
  on('http.fetch', (_, e) => {
    asked.push(e.url)
    let body: unknown = {}
    if (e.url.includes('/v9/projects')) {
      body = {
        projects: [
          { id: 'prj_own', name: 'own-app', link: { org: 'Acme', repo: 'New' } },
          { id: 'prj_quiet', name: 'quiet-app', link: { org: 'someone', repo: 'else' } },
        ],
      }
    } else if (e.url.includes('projectId=prj_own')) {
      body = {
        deployments: [{ uid: 'dpl_o', name: 'own-app', state: 'BUILDING', created: NOW - 5_000 }],
      }
    }

    return { value: { status: 200, ok: true, headers: {}, text: JSON.stringify(body) } }
  })

  await $.session.start({ cwd: '/own', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)
  const count = (id: string): number => asked.filter(url => url.includes(`projectId=${id}`)).length
  expect(count('prj_own')).toBe(1)
  expect(count('prj_quiet')).toBe(1)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await live.find({ type: 'Button', key: 'open:vercel:dpl_o' })) !== undefined).toBe(true)
  await live.unmount()

  // The next poll reads the session's project again; the other one is held.
  await clock.advance(8_000)
  expect(count('prj_own')).toBe(2)
  expect(count('prj_quiet')).toBe(1)
})

test('a session repository site past the Netlify cut is still listed', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { NETLIFY_AUTH_TOKEN: 'n' })
  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('process.run', (_, e) => ({
    value: e.argv.includes('get-url')
      ? { exitCode: 0, stdout: 'git@github.com:acme/new.git', ...RAN }
      : { exitCode: 1, stdout: '', ...RAN },
  }))
  // 44 busier sites, then the session's own, updated longest ago.
  const sites = [
    ...Array.from({ length: 44 }, (_, at) => ({
      id: `site_${at}`,
      name: `busy-${at}`,
      updated_at: new Date(NOW - at * 60_000).toISOString(),
    })),
    {
      id: 'site_own',
      name: 'own-site',
      updated_at: new Date(NOW - 86_400_000).toISOString(),
      build_settings: { repo_url: 'https://github.com/Acme/New' },
    },
  ]
  const read: string[] = []
  on('http.fetch', (_, e) => {
    const siteId = /\/sites\/([^/]+)\/deploys/.exec(e.url)?.[1]
    if (siteId !== undefined) read.push(siteId)
    const body =
      siteId === undefined
        ? sites
        : [{ id: `dep_${siteId}`, state: 'building', created_at: new Date(NOW - 5_000).toISOString() }]

    return { value: { status: 200, ok: true, headers: {}, text: JSON.stringify(body) } }
  })

  await $.session.start({ cwd: '/own', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  // The session's site, then the forty most recent of the rest.
  expect(read.length).toBe(41)
  expect(read[0]).toBe('site_own')
  expect(read.includes('site_39')).toBe(true)
  expect(read.includes('site_40')).toBe(false)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await live.find({ type: 'Button', key: 'open:netlify:dep_site_own' })) !== undefined).toBe(true)
  // Its repository is the session's, so the other sites' builds stay out.
  expect(await live.find({ type: 'Button', key: 'open:netlify:dep_site_0' })).toBe(undefined)
  await live.unmount()
})

const GH_REPO = 'Acme-Corp/acmeco-aws-infrastructure'

const githubGraphql = (): string =>
  JSON.stringify({
    data: {
      repository: {
        deployments: {
          nodes: [
            {
              databaseId: 901,
              environment: 'dashone',
              createdAt: new Date(NOW - 300_000).toISOString(),
              ref: { name: 'main' },
              commit: {
                abbreviatedOid: 'abc1234',
                messageHeadline: 'Add queue stack',
                author: { name: 'Sam Example' },
              },
              creator: { login: 'ada' },
              latestStatus: {
                state: 'FAILURE',
                logUrl: `https://github.com/${GH_REPO}/actions/runs/777/job/1`,
                environmentUrl: null,
                updatedAt: new Date(NOW - 200_000).toISOString(),
              },
            },
            {
              databaseId: 902,
              environment: 'dev',
              createdAt: new Date(NOW - 60_000).toISOString(),
              ref: { name: 'main' },
              commit: { abbreviatedOid: 'def5678', messageHeadline: 'Tune alarms', author: null },
              creator: { login: 'ada' },
              latestStatus: { state: 'IN_PROGRESS', logUrl: null, environmentUrl: null, updatedAt: null },
            },
          ],
        },
      },
    },
  })

test('githubStatus maps deployment states and treats an unknown one as finished', () => {
  expect(githubStatus('IN_PROGRESS')).toBe('building')
  expect(githubStatus('QUEUED')).toBe('building')
  expect(githubStatus('SUCCESS')).toBe('ready')
  expect(githubStatus('ACTIVE')).toBe('ready')
  expect(githubStatus('FAILURE')).toBe('error')
  expect(githubStatus('ABANDONED')).toBe('canceled')
  expect(githubStatus('SOMETHING_NEW')).toBe('canceled')
})

test('GitHub deployments of a named repository list, with their environment and run', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { DEPLOYS_PANE_GITHUB_REPOS: GH_REPO })
  const asked: string[] = []
  const ran: string[][] = []

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('process.run', (_, e) => {
    const argv = e.argv as string[]
    ran.push(argv)
    const out = argv.includes('graphql')
      ? githubGraphql()
      : argv[1] === 'api' && argv[2] === 'user'
        ? 'ada'
        : ''

    return { value: { exitCode: 0, stdout: out, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('tool.call', (_, e, next) => {
    if (e.tool !== 'AskUserQuestion') return next(e)
    const question = e.questions[0]?.question ?? ''
    asked.push(question)

    return { result: { questions: e.questions, answers: { [question]: 'Rebuild' } } }
  })
  on('http.fetch', () => ({ value: { status: 200, ok: true, headers: {}, text: '[]' } }))

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await live.find({ type: 'Button', key: 'open:github:901' })) !== undefined).toBe(true)
  expect((await live.find({ type: 'Button', key: 'open:github:902' })) !== undefined).toBe(true)
  expect((await live.find({ type: 'Text', text: /gh not signed in/ })) === undefined).toBe(true)

  // A failed one asks before it reruns, and reruns only the failed jobs of its run.
  await live.press({ key: 'open:github:901' })
  expect((await live.find({ type: 'Button', key: 'rollback:github:901' })) === undefined).toBe(true)
  await live.press({ key: 'rebuild:github:901' })
  expect(asked.length).toBe(1)
  expect(/Rebuild acmeco-aws-infrastructure-dashone on github/.test(asked[0] ?? '')).toBe(true)
  expect(
    ran.some(
      argv =>
        argv.join(' ') ===
        `gh run rerun 777 --repo ${GH_REPO.toLowerCase()} --failed`,
    ),
  ).toBe(true)
  await live.unmount()
})

test('GitHub deployments name a missing gh sign-in and list nothing', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { DEPLOYS_PANE_GITHUB_REPOS: GH_REPO })

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('process.run', () => ({
    value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('http.fetch', () => ({ value: { status: 200, ok: true, headers: {}, text: '[]' } }))

  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await live.find({ type: 'Text', text: /gh not signed in/ })) !== undefined).toBe(true)
  expect((await live.find({ type: 'Button', key: 'open:github:901' })) === undefined).toBe(true)
  await live.unmount()
})

test('reposFromCommand finds the repositories a gh command works on', () => {
  expect(reposFromCommand('gh workflow run deploy-dev.yml -R Acme-Corp/acmeco-aws-infrastructure')).toEqual([
    'acme-corp/acmeco-aws-infrastructure',
  ])
  expect(reposFromCommand('gh run list --repo=acme/infra && gh pr view 3 --repo "acme/app"')).toEqual([
    'acme/infra',
    'acme/app',
  ])
  expect(reposFromCommand("gh api 'repos/Acme/Infra/deployments?per_page=5' -q '.[]'")).toEqual(['acme/infra'])
  expect(reposFromCommand('gh api /repos/acme/infra/actions/runs')).toEqual(['acme/infra'])
  // Not gh, a bare name, or a placeholder: nothing.
  expect(reposFromCommand('curl https://api.github.com/repos/acme/infra')).toEqual([])
  expect(reposFromCommand('gh pr list --repo infra')).toEqual([])
  expect(reposFromCommand('gh api repos/{owner}/{repo}/pulls')).toEqual([])
})

test('prReposIn names the repositories of linked pull requests, once each', () => {
  expect(
    prReposIn('https://github.com/Acme-Corp/Infra/pull/12 y github.com/acme-corp/infra/pull/13, github.com/acme/app/issues/4'),
  ).toEqual(['acme-corp/infra'])
})

const pr = (state: PullRequest['state'], seenAt: number, extra: Partial<PullRequest> = {}): PullRequest => ({
  key: `acme/app#${seenAt}`,
  repo: 'acme/app',
  number: seenAt,
  url: `https://github.com/acme/app/pull/${seenAt}`,
  state,
  seenAt,
  readAt: 1,
  ...extra,
})

test('prRefsIn finds the pull requests a text links to, once each, in lower case', () => {
  expect(
    prRefsIn(
      'PR https://github.com/Acme-Corp/Infra/pull/10 y https://github.com/acme/app/pull/3/files, otra vez github.com/acme-corp/infra/pull/10',
    ),
  ).toEqual([
    { repo: 'acme-corp/infra', number: 10 },
    { repo: 'acme/app', number: 3 },
  ])
  expect(prRefsIn('https://github.com/acme/app/pull/new/feat-x, https://github.com/acme/app/issues/4')).toEqual([])
})

test('clip cuts a branch at 30 characters and keeps a short one whole', () => {
  expect(BRANCH_CHARS).toBe(30)
  expect(clip('feat/short')).toBe('feat/short')
  expect(clip('a'.repeat(30))).toBe('a'.repeat(30))
  const cut = clip('claude/acme-checkout-whatsapp-gateway-351d96')
  expect(cut).toHaveLength(30)
  expect(cut.endsWith('…')).toBe(true)
  expect(clip(undefined)).toBe('?')
})

test('a PR mark carries the state colour Claude Code uses', () => {
  expect(prMark('open')).toEqual({ glyph: '●', tone: 'success' })
  expect(prMark('draft')).toEqual({ glyph: '○', tone: 'subtle' })
  expect(prMark('merged')).toEqual({ glyph: '●', tone: 'merged' })
  expect(prMark('closed')).toEqual({ glyph: '✕', tone: 'error' })
})

test('readPr reads gh pr view, a draft apart from an open one', () => {
  const base = { headRefName: 'feat/x', baseRefName: 'main', title: 'T', url: 'https://github.com/a/b/pull/1' }
  expect(readPr({ ...base, state: 'OPEN', isDraft: false })?.state).toBe('open')
  expect(readPr({ ...base, state: 'OPEN', isDraft: true })?.state).toBe('draft')
  expect(readPr({ ...base, state: 'MERGED', isDraft: false })).toMatchObject({ state: 'merged', head: 'feat/x', base: 'main' })
  expect(readPr({ ...base, state: 'CLOSED' })?.state).toBe('closed')
  expect(readPr({ state: 'WHAT' })).toBe(undefined)
  expect(readPr(null)).toBe(undefined)
})

test('shownPrs puts live PRs first, then finished ones, newest first, and drops an unreadable one', () => {
  const rows = [
    pr('merged', 5),
    pr('open', 1),
    pr('draft', 3),
    pr('closed', 4),
    pr('unknown', 6, { readAt: 0 }),
    pr('unknown', 7, { readAt: 99 }),
  ]
  expect(shownPrs(rows, 10).map(one => one.number)).toEqual([3, 1, 6, 5, 4])
  expect(shownPrs(rows, 2).map(one => one.number)).toEqual([3, 1])
})

const OPEN_PR = {
  state: 'OPEN',
  isDraft: false,
  headRefName: 'feat/pr-section',
  baseRefName: 'main',
  title: 'PR section',
  url: 'https://github.com/acme/infra/pull/12',
}

/**
 * Boots the pane with a signed-in gh: `gh pr view <n>` answers from `prs`, the
 * session directory sits on `branch` and `gh pr list --head` finds `branchPr`.
 * A Bash call answers with `bash`.
 */
const bootPrs = async (
  $: Engine,
  on: On,
  options: {
    prs?: Record<number, Record<string, unknown>>
    branch?: string
    branchPr?: number
    bash?: unknown
    /** GraphQL deployment nodes, by `owner/name`. */
    nodes?: Record<string, unknown[]>
    /** Files the session can read, by path. */
    files?: Record<string, string>
  } = {},
) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  const prCalls: string[] = []
  const all: string[] = []
  const ok = (stdout: string) => ({
    value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  })
  const fail = { value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }

  on('command.register', () => ({ value: { command: 'deploys' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('process.run', (_, e) => {
    const argv = e.argv as string[]
    all.push(argv.filter(one => !one.startsWith('query=')).join(' '))
    if (argv[0] === 'git' && argv.includes('get-url')) return ok('git@github.com:acme/app.git\n')
    if (argv[0] === 'git' && argv.includes('--show-current')) {
      return options.branch === undefined ? fail : ok(`${options.branch}\n`)
    }
    if (argv[0] !== 'gh') return fail
    if (argv[1] === 'api' && argv[2] === 'user') return ok('ada')
    if (argv.includes('graphql')) {
      const owner = argv.find(one => one.startsWith('owner='))?.slice(6)
      const name = argv.find(one => one.startsWith('name='))?.slice(5)
      const nodes = options.nodes?.[`${owner}/${name}`] ?? []

      return ok(JSON.stringify({ data: { repository: { deployments: { nodes } } } }))
    }
    if (argv[1] === 'pr') {
      prCalls.push(argv.slice(1, 4).join(' '))
      if (argv[2] === 'list') {
        return ok(options.branchPr === undefined ? '[]' : JSON.stringify([{ number: options.branchPr }]))
      }
      const row = options.prs?.[Number(argv[3])]

      return row === undefined ? fail : ok(JSON.stringify(row))
    }

    return fail
  })
  on('tool.call', (_, e, next) => {
    if (e.tool === 'Bash' && options.bash !== undefined) return { result: options.bash } as never

    return next(e)
  })
  on('http.fetch', () => ({ value: { status: 200, ok: true, headers: {}, text: '[]' } }))
  // A path the test did not give is a file that does not exist.
  on('fs.read', (_, e, next) => {
    const text = options.files?.[e.path]

    return text === undefined ? next(e) : { value: text as never }
  })

  await $.session.start({ cwd: '/work/app', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)

  return { clock, prCalls, all }
}

test('a gh pr create in the session adds its pull request to the Pull requests section', async ($, on) => {
  const seen = await bootPrs($, on, { prs: { 12: OPEN_PR }, bash: { stdout: 'https://github.com/Acme/Infra/pull/12\n' } })
  const call = $.tool.call as unknown as (args: object) => Promise<unknown>
  await call({ tool: 'Bash', command: 'gh pr create --fill' })
  await seen.clock.advance(6_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await live.find({ type: 'Text', text: 'Pull requests' })) !== undefined).toBe(true)
  expect((await live.find({ type: 'Link', text: '#12' }))?.props.href).toBe('https://github.com/acme/infra/pull/12')
  expect((await live.find({ type: 'Text', text: /feat\/pr-section -> main/ })) !== undefined).toBe(true)
  expect((await live.find({ type: 'Text', text: /^\s*infra$/ })) !== undefined).toBe(true)
  const icon = await live.find({ type: 'Svg' })
  expect(icon?.props.alt).toBe('pull request open')
  expect(icon?.props.source).toBe(PR_ICON.open)
  expect(seen.prCalls).toContain('pr view 12')
  await live.unmount()
  // The terminal draws no SVG: the character carries the state's colour.
  const text = await $.ui.mount({ ...PANE, surface: 'terminal', requestId: 'deploys' })
  const marks = (await text.findAll({ type: 'Text' })).filter(one => one.text.trim() === '●')
  expect(marks.map(one => one.props.color)).toEqual(['success'])
  await text.unmount()
})

test('a gh pr list names no pull request', async ($, on) => {
  const seen = await bootPrs($, on, { prs: { 12: OPEN_PR }, bash: { stdout: 'https://github.com/Acme/Infra/pull/12\n' } })
  const call = $.tool.call as unknown as (args: object) => Promise<unknown>
  await call({ tool: 'Bash', command: 'gh pr list --state all' })
  await seen.clock.advance(6_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect(await live.find({ type: 'Text', text: 'Pull requests' })).toBe(undefined)
  await live.unmount()
})

test('the PR of a session directory branch shows, merged in purple, with long branches cut', async ($, on) => {
  const seen = await bootPrs($, on, {
    branch: 'claude/acme-checkout-whatsapp-gateway-351d96',
    branchPr: 443,
    prs: {
      443: {
        ...OPEN_PR,
        state: 'MERGED',
        headRefName: 'claude/acme-checkout-whatsapp-gateway-351d96',
        baseRefName: 'staging',
        url: 'https://github.com/acme/app/pull/443',
      },
    },
  })
  await seen.clock.advance(31_000)

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect((await live.find({ type: 'Link', text: '#443' })) !== undefined).toBe(true)
  expect((await live.find({ type: 'Svg' }))?.props.source).toBe(PR_ICON.merged)
  expect((await live.find({ type: 'Text', text: /claude\/acme-checkout-whatsapp… -> staging/ })) !== undefined).toBe(true)
  await live.unmount()
})

test('with no pull request the pane has no Pull requests section, and the Done tab never has one', async ($, on) => {
  await bootPrs($, on, { branch: 'main' })

  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  expect(await live.find({ type: 'Text', text: 'Pull requests' })).toBe(undefined)
  await live.unmount()
  const done = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-done' })
  expect(await done.find({ type: 'Text', text: 'Pull requests' })).toBe(undefined)
  await done.unmount()
})

test('a finished pull request is read once, an open one again after a minute', async ($, on) => {
  const seen = await bootPrs($, on, {
    prs: { 12: OPEN_PR, 13: { ...OPEN_PR, state: 'CLOSED', url: 'https://github.com/acme/infra/pull/13' } },
    bash: { stdout: 'https://github.com/acme/infra/pull/12 https://github.com/acme/infra/pull/13' },
  })
  const call = $.tool.call as unknown as (args: object) => Promise<unknown>
  await call({ tool: 'Bash', command: 'gh pr view 12' })
  await seen.clock.advance(6_000)
  const views = (n: number): number => seen.prCalls.filter(path => path === `pr view ${n}`).length
  expect(views(12)).toBe(1)
  expect(views(13)).toBe(1)

  await seen.clock.advance(100_000)
  expect(views(12)).toBeGreaterThan(1)
  expect(views(13)).toBe(1)
})

test('a pull request repository joins the session repositories', async ($, on) => {
  const seen = await bootPrs($, on, { prs: { 12: OPEN_PR }, bash: { stdout: 'https://github.com/acme/infra/pull/12' } })
  const call = $.tool.call as unknown as (args: object) => Promise<unknown>
  await call({ tool: 'Bash', command: 'gh pr view 12' })
  await seen.clock.advance(6_000)
  // The next poll reads that repository's GitHub deployments.
  expect(seen.all.some(line => line.includes('graphql') && line.includes('owner=acme') && line.includes('name=infra'))).toBe(true)
})

test('the environment is named Production, Staging, Development or Preview', () => {
  expect(envLabel({ project: 'web', branch: 'main', env: 'production' })).toBe('Production')
  expect(envLabel({ project: 'api-stg', branch: 'main', env: 'production' })).toBe('Staging')
  expect(envLabel({ project: 'web', branch: 'staging', env: 'preview' })).toBe('Staging')
  expect(envLabel({ project: 'api-dev', branch: 'main', env: 'production' })).toBe('Development')
  expect(envLabel({ project: 'web', branch: 'feat/x', env: 'preview' })).toBe('Preview')
  // The colour key is unchanged: a preview is drawn like dev.
  expect(envOf({ project: 'web', branch: 'feat/x', env: 'preview' })).toBe('dev')
})

const node = (id: number, environment: string) => ({
  databaseId: id,
  environment,
  createdAt: new Date(NOW - 300_000).toISOString(),
  ref: { name: 'main' },
  commit: { abbreviatedOid: 'abc1234', messageHeadline: 'Ship it', author: { name: 'Ada' } },
  creator: { login: 'ada' },
  latestStatus: { state: 'SUCCESS', logUrl: null, environmentUrl: null, updatedAt: new Date(NOW - 200_000).toISOString() },
})

test('a row names its environment instead of drawing a dot', async ($, on) => {
  await bootPrs($, on, { nodes: { 'acme/app': [node(110, 'dashone'), node(111, 'dev')] } })
  const live = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  const done = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-done' })
  const find = async (text: RegExp) =>
    (await live.find({ type: 'Text', text })) ?? (await done.find({ type: 'Text', text }))
  expect((await find(/Production/))?.props.color).toBe('#8A92FF')
  expect((await find(/Development/)) !== undefined).toBe(true)
  expect(await find(/^\s*•\s*$/)).toBe(undefined)
  await live.unmount()
  await done.unmount()
})

test('repoList keeps owner/name entries, lower case and without repeats', () => {
  expect(repoList(['Acme/Infra', 'acme/infra', ' acme/web ', 'bad', 4, 'a/b/c'])).toEqual(['acme/infra', 'acme/web'])
  expect(repoList('acme/infra')).toEqual([])
  expect(repoList(undefined)).toEqual([])
})

const listedRepo = (all: string[], owner: string, name: string): boolean =>
  all.some(line => line.includes('graphql') && line.includes(`owner=${owner}`) && line.includes(`name=${name}`))

test('a related-repos.json at the root of the session repository adds its repositories', async ($, on) => {
  const seen = await bootPrs($, on, {
    files: { '/work/app/.claude/related-repos.json': '["Acme/Related", "acme/related", "bad", 4]' },
  })
  expect(listedRepo(seen.all, 'acme', 'related')).toBe(true)
  expect(seen.all.filter(line => line.includes('owner=acme') && line.includes('name=related')).length).toBe(1)
})

for (const [label, text] of [
  ['missing', undefined],
  ['not JSON', '{nope'],
  ['an object', '{"repos":["acme/related"]}'],
  ['a string', '"acme/related"'],
] as const) {
  test(`a related-repos.json that is ${label} is ignored without error`, async ($, on) => {
    const seen = await bootPrs($, on, {
      files: text === undefined ? {} : { '/work/app/.claude/related-repos.json': text },
    })
    expect(listedRepo(seen.all, 'acme', 'related')).toBe(false)
    // The session repository is still read.
    expect(listedRepo(seen.all, 'acme', 'app')).toBe(true)
  })
}

const UNITS = [
  '# Plan · Ship the pane',
  'Tracker: new Linear issue under DAS-900 (created on approval)',
  '## Decisions',
  '### D1 · Not a unit',
  '## Units',
  '### Lane web   branch: jules/web   units: [U1, U2a]',
  '### U1 · Read the list   (5)   depends_on: []   parallel with: [U3]',
  'model: sonnet · reviewer: yes',
  '- Files: `a.ts`',
  '### U2a · Draw it (3 pts) · web · depends_on: [U1]',
  '- One row each',
  '### Unit U3: Ship',
  '## Acceptance criteria',
  '- Not a bullet of U3',
].join('\n')

test('units written as `U1 · …` are read without their estimate, lane or dependencies', () => {
  const steps = stepsOf(UNITS)
  expect(steps.map(one => [one.number, one.title])).toEqual([
    ['U1', 'Read the list'],
    ['U2a', 'Draw it'],
    ['U3', 'Ship'],
  ])
  expect(steps[0]?.bullets).toEqual(['Files: a.ts'])
  expect(steps[1]?.summary).toBe('Depends on U1')
  expect(steps[2]?.bullets).toEqual([])
  expect(writtenPlan(UNITS, []).units.map(one => one.tag)).toEqual(['unit:U1', 'unit:U2a', 'unit:U3'])
})

test('coded headings win over a loose steps section, and changes are read last', () => {
  expect(stepsOf('## Steps\n1. One\n## Build\n### U4 · Four').map(one => one.number)).toEqual(['U4'])
  // A plan of one unit: its own heading is the section, whatever lists follow.
  const single = '## Unit U1 · State rule   (3)   depends_on: []\n1. Edit it\n## Fixes\n1. Later'
  expect(stepsOf(single).map(one => [one.number, one.title])).toEqual([['U1', 'State rule']])
  expect(stepsOf('## Cambios\n### 1. `a.ts`\n### 2. `b.ts`').map(one => one.title)).toEqual(['a.ts', 'b.ts'])
  expect(stepsOf('## Plan de fix\n1. Test first\n2. Fix').map(one => one.title)).toEqual(['Test first', 'Fix'])
  expect(stepsOf('## Context\n- a\n## Risks\n### R1 · Slow')).toEqual([])
})

test('Tracker names a ledger only when the key comes right after it', () => {
  expect(ledgerOf('# P\n**Tracker:** Linear DAS-12')).toBe('DAS-12')
  expect(ledgerOf('# P\nTracker: acme/app#4')).toBe('acme/app#4')
  expect(planInMessages([{ role: 'user', text: 'Tracker: new, under DAS-9' }])).toBe(undefined)
})

test('a task goes under the unit whose code it names', () => {
  const drawn = writtenPlan(UNITS, [
    { content: 'U2a: draw the rows', status: 'in_progress' },
    { content: 'Review U1 and U3', status: 'pending' },
    { content: 'Upload to S3', status: 'pending' },
  ])
  expect(drawn.units.find(one => one.key === 'U2a')?.work?.map(one => one.title)).toEqual(['U2a: draw the rows'])
  expect(drawn.units.filter(one => one.phase === 'Tasks').map(one => one.title)).toEqual(['Review U1 and U3', 'Upload to S3'])
})

test('TaskCreate and TaskUpdate make the task list', () => {
  const use = (tool: string, input: Record<string, unknown>, text?: string) => ({ tool, input, text })
  const tasks = tasksIn([
    {
      role: 'assistant',
      text: '',
      toolUses: [
        use('TaskCreate', { subject: 'One' }),
        use('TaskCreate', { subject: 'Two' }),
        use('TaskCreate', { subject: 'Three' }),
        use('TaskUpdate', { taskId: '1', status: 'completed' }),
        use('TaskUpdate', { taskId: '2', status: 'in_progress', subject: 'Two b' }),
        use('TaskUpdate', { taskId: '3', status: 'deleted' }),
        // A compacted conversation no longer holds the first ones: the answer says the number.
        use('TaskCreate', { subject: 'Nine' }, 'Task #9 created successfully: Nine'),
        use('TaskUpdate', { taskId: '9', status: 'completed' }),
      ],
    },
  ])
  expect(tasks).toEqual([
    { content: 'One', status: 'completed' },
    { content: 'Two b', status: 'in_progress' },
    { content: 'Nine', status: 'completed' },
  ])
})

test('the parent of the issues filed as units is the ledger', () => {
  const create = (title: string, parent: string) => ({
    tool: 'mcp__linear__CreateIssue',
    input: { title, parent: { id: parent } },
  })
  const said = (...toolUses: { tool: string; input: Record<string, unknown> }[]) => [
    { role: 'assistant', text: '', toolUses },
  ]
  expect(ledgerHintIn(said(create('U1 · A', 'p1'), create('U2 · B', 'p1'), create('A bug', 'p2')))).toBe('p1')
  expect(ledgerHintIn(said(create('U1 · A', 'p1'), { tool: 'ExitPlanMode', input: {} }))).toBe(undefined)
  // Editing an issue files nothing.
  expect(ledgerHintIn(said({ tool: 'mcp__linear__save_issue', input: { id: 'DAS-1', parentId: 'DAS-9' } }))).toBe(undefined)
  expect(ledgerHintIn(said({ tool: 'mcp__linear__save_issue', input: { title: '[U1] A', parentId: 'DAS-9' } }))).toBe('DAS-9')
})

test('workedIn counts what was written, never what was read', () => {
  const made = '{"issue":{"id":"dd0be013-7f53-431a-8215-7d5753b57263","title":"U7","identifier":"DAS-2123"}}'
  expect(workedIn('mcp__l__CreateIssue', { title: 'U7' }, made)).toEqual(['DAS-2123'])
  expect(workedIn('mcp__l__CreateIssue', {}, [{ type: 'text', text: made }])).toEqual(['DAS-2123'])
  expect(workedIn('mcp__l__BulkUpdateIssue', {}, '{"issues":[{"issue":{"identifier":"DAS-1"}},{"issue":{"identifier":"DAS-2"}}]}')).toEqual(['DAS-1', 'DAS-2'])
  expect(workedIn('mcp__l__save_issue', { id: 'MAK-15' }, { content: [{ type: 'text', text: '{"id":"MAK-15"}' }] })).toEqual(['MAK-15'])
  expect(workedIn('mcp__l__save_comment', { issueId: 'MAK-43' }, '{"id":"24e66e5d"}')).toEqual(['MAK-43'])
  expect(workedIn('Bash', { command: 'git commit -m "fix: rows (DAS-7), UTF-8"' })).toEqual(['DAS-7'])
  expect(workedIn('Bash', { command: 'git log --grep DAS-7' })).toEqual([])
  // Text a script writes is not a command, even when it reads like one.
  expect(workedIn('Bash', { command: `cat > t.ts <<'E'\ngit commit -m "DAS-1"\nDAS-77\nE\necho done` })).toEqual([])
  expect(workedIn('Bash', { command: `python3 - <<'E'\nx = "DAS-3"\nE\ncd a && git commit -qm "feat: it (DAS-9)" # DAS-4` })).toEqual(['DAS-9'])
  expect(workedIn('Bash', { command: `echo "DAS-2; git commit" && git push` })).toEqual([])
  expect(workedIn('Bash', { command: `git commit -m "$(cat <<'EOF'\nfix: it's "done" (DAS-8)\nEOF\n)" && grep DAS-5 x` })).toEqual(['DAS-8'])
  expect(workedIn('Bash', { command: 'git switch -c jules/DAS-6-rows' })).toEqual(['DAS-6'])
  expect(workedIn('Bash', { command: 'gh pr create --title "Rows (DAS-7)" --body "see DAS-1"' })).toEqual(['DAS-7'])
  expect(workedIn('mcp__l__get_issue', { id: 'DAS-7' }, '{"id":"DAS-7"}')).toEqual([])
  expect(workedIn('mcp__l__RetrieveEntities', { entities: [{ id: 'DAS-7' }] })).toEqual([])
  expect(keysIn('DAS-1 and DAS-1, SHA-256')).toEqual(['DAS-1'])
})

test('the newest worked issue is last, each once', () => {
  const was = noteWorked([], ['DAS-1', 'DAS-2'], 1)
  expect(noteWorked(was, ['DAS-1'], 2)).toEqual([{ key: 'DAS-2', at: 1 }, { key: 'DAS-1', at: 2 }])
  expect(noteWorked(was, [], 3)).toEqual(was)
})

test('a week runs Monday to Sunday, across a year too', () => {
  const at = (y: number, m: number, d: number, h = 12) => weekOf(new Date(y, m - 1, d, h).getTime())
  const week = { from: '2026-12-28', last: '2027-01-03', to: '2027-01-04' }
  expect(at(2026, 12, 28, 0)).toEqual(week)
  expect(at(2026, 12, 31)).toEqual(week)
  expect(at(2027, 1, 3, 23)).toEqual(week)
  expect(at(2027, 1, 4, 0).from).toBe('2027-01-04')
  expect(weekLabel(week.from, week.last)).toBe('28 Dec – 3 Jan')
  expect(dayLabel('2026-12-29')).toBe('Tue 29')
})

const row = (key: string, statusType: string, more: Partial<ProjectIssue> = {}): ProjectIssue => ({
  key,
  title: `Title ${key}`,
  status: statusType,
  statusType,
  ...more,
})

test('issues sort in progress, open, finished; a worked one in neither list goes apart', () => {
  const rows = [
    row('DAS-1', 'completed'),
    row('DAS-2', 'backlog', { createdAt: 1 }),
    row('DAS-3', 'unstarted', { createdAt: 5 }),
    row('DAS-4', 'started'),
  ]
  expect(sortIssues(rows).map(one => one.key)).toEqual(['DAS-4', 'DAS-3', 'DAS-2', 'DAS-1'])
  const state = {
    due: [row('DAS-1', 'started')],
    undated: [row('DAS-2', 'started')],
    others: [row('DAS-1', 'started'), row('DAS-9', 'completed')],
    hasMoreDue: false,
    hasMoreUndated: false,
    readAt: 1,
    isLoading: false,
  }
  const lists = splitIssues(state, [{ key: 'DAS-1', at: 1 }, { key: 'DAS-9', at: 1 }])
  expect(lists.session.map(one => one.key)).toEqual(['DAS-9'])
})

test('This session leaves out an issue of another project, unless the plan or the repository names it', () => {
  const others = ['DAS-1', 'DAS-2', 'DAS-3', 'DAS-4'].map((key, n) => row(key, 'started', { project: n === 0 ? 'p1' : 'p2' }))
  const state = {
    project: 'Studio',
    projectId: 'p1',
    due: [],
    undated: [],
    others,
    hasMoreDue: false,
    hasMoreUndated: false,
    readAt: 1,
    isLoading: false,
  }
  const record = noteWorked(noteWorked([], ['DAS-1', 'DAS-2', 'DAS-3'], 1), ['DAS-4'], 2, true)
  const keys = splitIssues(state, record, ['DAS-3']).session.map(one => one.key)
  expect(keys.sort()).toEqual(['DAS-1', 'DAS-3', 'DAS-4'])
  // Written again by a tool, it is still the repository's.
  expect(noteWorked(record, ['DAS-4'], 3).at(-1)).toEqual({ key: 'DAS-4', at: 3, isInRepo: true })
})

test('projectIn reads the project a file names', () => {
  expect(projectIn('{"project":" my-project-1a2b "}')).toBe('my-project-1a2b')
  expect(projectIn('{"project":3}')).toBe(undefined)
  expect(projectIn('nope')).toBe(undefined)
})

test('a pull request names its repository, with the owner only when two share the name', () => {
  const names = repoLabels([{ repo: 'acme/app' }, { repo: 'acme/infra' }, { repo: 'other/app' }])
  expect([...names.values()]).toEqual(['acme/app', 'infra', 'other/app'])
})

const PROJECT = 'c97db532-c6d1-4872-906b-102d0d1510d0'
const entity = (key: string, title: string, statusType: string, more: object = {}) => ({
  id: `uuid-${key}`,
  type: 'Issue',
  identifier: key,
  title,
  status: statusType === 'started' ? 'In Progress' : statusType === 'completed' ? 'Done' : 'Todo',
  statusType,
  url: `https://linear.app/acme/issue/${key}`,
  dueDate: null,
  createdAt: new Date(NOW - 86_400_000).toISOString(),
  labels: [],
  ...more,
})

/**
 * The newer connector in two workspaces: `mak` holds nothing asked for, `das`
 * holds the ledger DAS-10 with U1 and U2a, and a project with its two lists.
 */
const wireRetrieve = (on: On, options: { fails?: () => boolean; undated?: number } = {}) => {
  const asked: { server: string; tool: string; args: Record<string, unknown> }[] = []
  const project = { id: PROJECT, name: 'Studio' }
  on('tool.list', () => ({
    value: ['mak', 'das'].flatMap(name =>
      ['ListIssues', 'RetrieveEntities'].map(tool => ({ name: `mcp__${name}__${tool}`, description: '', mcp: true })),
    ),
  }))
  on('mcp.call', (_, e) => {
    const args = e.args as Record<string, any>
    asked.push({ server: e.server, tool: e.tool, args })
    if (options.fails?.() === true) return { value: { isError: true, content: [{ type: 'text' as const, text: 'rate limited' }] } }
    if (e.server === 'mak') return linearBlock({ entities: [] })
    if (e.tool === 'ListIssues') {
      if (args.filter.dueDate.$within !== undefined) {
        return linearBlock({ page: { hasMore: false }, issues: [entity('DAS-21', 'Due row', 'started', { dueDate: '2023-11-15' })] })
      }

      return linearBlock({
        page: { hasMore: true },
        issues: Array.from({ length: options.undated ?? 10 }, (_, n) => entity(`DAS-${30 + n}`, `Undated ${n}`, 'backlog')),
      })
    }
    const wanted = args.entities as { type: string; id: string }[]
    if (wanted[0]?.type === 'Project') {
      return linearBlock({ entities: [{ ...project, type: 'Project', url: 'https://linear.app/acme/project/studio' }] })
    }

    return linearBlock({
      entities: wanted.map(({ id }) =>
        id === 'DAS-10' || id === 'uuid-DAS-10'
          ? entity('DAS-10', 'Ship the pane', 'started', {
              project,
              subIssues: {
                page: { totalCount: 3 },
                items: [
                  entity('DAS-11', 'U1 · pane: read the list', 'completed'),
                  entity('DAS-12', 'U2a · pane: draw it', 'started'),
                  entity('DAS-13', 'H · Jules: approve it', 'unstarted'),
                ],
              },
            })
          : entity(id, `Worked ${id}`, 'completed', { project }),
      ),
    })
  })

  return asked
}

const PLAN_USE = { tool_use_id: '1', tool: 'ExitPlanMode', input: { plan: UNITS } }

test('written units take the state and link of the issues that repeat their code', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  const asked = wireRetrieve(on)
  on('session.messages', () => ({
    value: [
      {
        role: 'assistant' as const,
        text: '',
        toolUses: [
          PLAN_USE,
          { tool_use_id: '2', tool: 'mcp__das__CreateIssue', input: { title: 'U1 · pane: read the list', parent: { id: 'uuid-DAS-10' } } },
        ],
      },
    ],
  }))
  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  // The plan's own title and code, the issue's key beside them.
  expect((await pane.find({ type: 'Text', text: /^\s*Read the list$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Button', key: 'u:U1' })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /^\s*DAS-11$/ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /^✓\s*$/ })) !== undefined).toBe(true)
  // An issue with no written unit stays, and a unit with no issue claims no state.
  expect((await pane.find({ type: 'Button', key: 'u:DAS-13' })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /^·\s*$/ })) !== undefined).toBe(true)
  expect(asked.some(one => one.server === 'mak')).toBe(true)
  expect(asked.every(one => ['RetrieveEntities', 'ListIssues'].includes(one.tool))).toBe(true)
  await pane.unmount()
})

const WORKED_USE = { tool_use_id: '5', tool: 'mcp__das__UpdateIssue', input: { id: 'uuid' }, text: '{"issue":{"identifier":"DAS-50"}}' }

test('the issue tabs list the project of the worked issue, marked, eight and then More', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  const asked = wireRetrieve(on)
  on('session.messages', () => ({ value: [{ role: 'assistant' as const, text: '', toolUses: [WORKED_USE] }] }))
  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()

  for (const surface of ['desktop', 'terminal'] as const) {
    const week = await $.ui.mount({ ...PANE, surface, requestId: 'deploys-week' })
    expect((await week.find({ type: 'Text', text: /^This session$/ })) !== undefined).toBe(true)
    expect((await week.find({ type: 'Link', text: 'DAS-50' })) !== undefined).toBe(true)
    expect((await week.find({ type: 'Link', text: 'DAS-21' })) !== undefined).toBe(true)
    expect((await week.find({ type: 'Text', text: /^\s*Wed 15$/ })) !== undefined).toBe(true)
    expect((await week.find({ type: 'Text', text: /worked on in this session/ })) !== undefined).toBe(true)
    expect(await week.find({ type: 'Text', text: 'Deploys' })).toBe(undefined)
    await week.unmount()
  }
  const within = asked.find(one => one.tool === 'ListIssues')?.args as { filter: { dueDate: { $within: string[] } } }
  expect(within.filter.dueDate.$within).toEqual(['2023-11-13', '2023-11-20'])

  const undated = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-undated' })
  expect(await undated.find({ type: 'Link', text: 'DAS-50' })).toBe(undefined)
  expect((await undated.find({ type: 'Link', text: 'DAS-32' })) !== undefined).toBe(true)
  expect(await undated.find({ type: 'Link', text: 'DAS-31' })).toBe(undefined)
  await undated.press({ key: 'more-issues' })
  expect((await undated.find({ type: 'Link', text: 'DAS-31' })) !== undefined).toBe(true)
  expect((await undated.find({ type: 'Text', text: /more than these 10/ })) !== undefined).toBe(true)
  await undated.press({ key: 'more-issues' })
  expect(await undated.find({ type: 'Link', text: 'DAS-31' })).toBe(undefined)
  await undated.unmount()
})

test('with no project the tab says how to set one, and the file sets it', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  const asked = wireRetrieve(on)
  on('session.messages', () => ({ value: [] }))
  let file: string | undefined
  on('fs.read', (_, e, next) =>
    file !== undefined && e.path === '/repo/.claude/linear-project.json' ? { value: file as never } : next(e),
  )
  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()
  const week = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-week' })
  expect((await week.find({ type: 'Text', text: /linear-project\.json/ })) !== undefined).toBe(true)
  expect(asked).toEqual([])

  file = '{"project":"studio-1a2b"}'
  await week.press({ key: 'reload' })
  await clock.settle()
  expect((await week.find({ type: 'Link', text: 'DAS-21' })) !== undefined).toBe(true)
  await week.unmount()
})

test('a repository with no project file offers to set it up at its root', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on, {}, '/repo')
  wireRetrieve(on)
  on('session.messages', () => ({ value: [] }))
  const prompts: string[] = []
  on('prompt.submit', (_, e) => {
    prompts.push(e.text)

    return { text: e.text } as never
  })
  on('turn.complete', () => ({ text: 'ok' }) as never)
  let file: string | undefined
  on('fs.read', (_, e, next) =>
    file !== undefined && e.path === '/repo/.claude/linear-project.json' ? { value: file as never } : next(e),
  )
  await $.session.start({ cwd: '/repo/packages/web', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()
  const week = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-week' })
  await week.press({ key: 'setup-project' })
  await clock.settle()
  expect(prompts.length).toBe(1)
  expect(prompts[0]).toContain('.claude/linear-project.json at the root of this repository (/repo)')
  expect(await week.find({ type: 'Button', key: 'setup-project' })).toBe(undefined)

  // Written in that turn: read again as it ends, and nothing more to offer.
  file = '{"project":"studio-1a2b"}'
  await $.turn.complete({ answer: 'ok' } as never)
  await clock.settle()
  expect((await week.find({ type: 'Link', text: 'DAS-21' })) !== undefined).toBe(true)
  expect(await week.find({ type: 'Button', key: 'setup-project' })).toBe(undefined)
  expect(await week.find({ type: 'Text', text: /Sent to the chat/ })).toBe(undefined)
  await week.unmount()
})

test('a read that fails keeps the last list and says why', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  let isDown = false
  wireRetrieve(on, { fails: () => isDown })
  on('session.messages', () => ({ value: [{ role: 'assistant' as const, text: '', toolUses: [WORKED_USE] }] }))
  on('fs.read', (_, e, next) =>
    e.path === '/repo/.claude/linear-project.json' ? { value: '{"project":"studio"}' as never } : next(e),
  )
  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()
  const week = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-week' })
  isDown = true
  await week.press({ key: 'reload' })
  await clock.settle()
  expect((await week.find({ type: 'Text', text: /rate limited/ })) !== undefined).toBe(true)
  expect((await week.find({ type: 'Link', text: 'DAS-21' })) !== undefined).toBe(true)
  await week.unmount()
})

test('an issue written in the session is marked and read again five seconds later', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  const asked = wireRetrieve(on)
  on('session.messages', () => ({ value: [] }))
  on('tool.call', (_, e, next) =>
    e.tool === 'mcp__das__CreateIssue' ? ({ result: '{"issue":{"identifier":"DAS-77"}}' } as never) : next(e),
  )
  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()
  await ($.tool.call as unknown as (args: object) => Promise<unknown>)({ tool: 'mcp__das__CreateIssue', title: 'New' })
  expect(asked).toEqual([])
  await clock.advance(5_000)
  await clock.settle()
  const week = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-week' })
  expect((await week.find({ type: 'Link', text: 'DAS-77' })) !== undefined).toBe(true)
  await week.unmount()
})

test('a comment that names its issue by id alone still marks it', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, {})
  wireQuiet(on)
  wireRetrieve(on)
  on('session.messages', () => ({ value: [] }))
  on('tool.call', (_, e, next) =>
    e.tool === 'mcp__das__PostComment' ? ({ result: '{"comment":{"id":"c1"}}' } as never) : next(e),
  )
  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(2_000)
  await clock.settle()
  await ($.tool.call as unknown as (args: object) => Promise<unknown>)({
    tool: 'mcp__das__PostComment',
    target: { type: 'Issue', id: 'uuid-DAS-10' },
  })
  await clock.settle()
  const week = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys-week' })
  expect((await week.find({ type: 'Link', text: 'DAS-10' })) !== undefined).toBe(true)
  await week.unmount()
})

test('a deploy row names its author after the environment', async ($, on) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, { VERCEL_TOKEN: 'v' })
  wireQuiet(on, {
    deployments: [
      {
        uid: 'dpl_1',
        name: 'web',
        url: 'web.vercel.app',
        state: 'READY',
        target: 'production',
        created: NOW - 60_000,
        ready: NOW - 1_000,
        meta: { githubCommitAuthorName: 'Sam Example', githubCommitMessage: 'Ship it' },
      },
    ],
  })
  on('session.messages', () => ({ value: [] }))
  await $.session.start({ cwd: '/repo', surface: 'desktop', isInteractive: true })
  await clock.advance(1_000)
  await clock.settle()
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop', requestId: 'deploys' })
  const texts = (await pane.findAll({ type: 'Text' })).map(one => one.text.trim())
  expect(texts.indexOf('Sam Example')).toBe(texts.indexOf('Production') + 1)
  await pane.unmount()
})
