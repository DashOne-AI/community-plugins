export type Provider = 'vercel' | 'netlify' | 'github'

export type DeployStatus = 'building' | 'ready' | 'error' | 'canceled'

export type DeployEnv = 'production' | 'preview'

/**
 * One deployment, normalized from either provider. It holds no token and no
 * secret: only what the pane draws and the URLs it links to.
 */
export type Deploy = {
  /** `${provider}:${id}`, unique across both providers. */
  key: string
  provider: Provider
  id: string
  project: string
  env: DeployEnv
  status: DeployStatus
  branch?: string
  /** Short commit sha, 7 characters. */
  sha?: string
  /** Commit subject, first line only. */
  message?: string
  author?: string
  /** `owner/name` of the source repository, lower case, when known. */
  repo?: string
  /** The pull request this build is for, when there is one. */
  prNumber?: number
  prUrl?: string
  /** Epoch milliseconds the build was created. */
  createdAt: number
  /** Epoch milliseconds it reached a terminal status. */
  finishedAt?: number
  /** How long the build took, in milliseconds. */
  durationMs?: number
  /** The deployed site: preview URL, or the production URL. */
  siteUrl?: string
  /** The provider's build page for this one deployment. */
  pipelineUrl?: string
  /** The provider's dashboard for the project. */
  projectUrl?: string
  /** The Vercel team this deployment belongs to; absent for a personal one. */
  teamId?: string
  /** The Netlify site this deployment belongs to. */
  siteId?: string
  /** The GitHub Actions run behind a GitHub deployment, when its log URL names one. */
  runId?: string
  /**
   * Whether the person has seen this result. A terminal deploy stays in the
   * live tab until it is seen, then belongs to the Done tab.
   */
  isSeen: boolean
}

export type TokenState = {
  vercel: boolean
  netlify: boolean
  /** `gh` is signed in; GitHub deployments need no token of the pane's own. */
  github: boolean
}

export type Filters = {
  provider: 'all' | Provider
  /** A project name, or `all`. */
  project: string
  status: 'all' | DeployStatus
}

/**
 * One unit of the session's plan: a Linear sub-issue of the plan's ledger
 * issue, or a `[Phase N]` GitHub issue when the plan has no Linear ledger.
 */
export type PlanUnit = {
  /** `DAS-318` from Linear, or `#412` from GitHub. */
  key: string
  /** The title, with any `[Phase N]` prefix taken off. */
  title: string
  /** The first real line of the description, at most 160 characters. */
  summary?: string
  /** The milestone that cuts this phase, or the plan's own heading. */
  phase: string
  /** Where the phase sits in the milestone or heading order. */
  phaseOrder: number
  /** The status as its tracker names it (`In Progress`, `Open`). */
  status: string
  /** Linear's status type, or one derived from a GitHub state. */
  statusType: string
  url?: string
  /** The GitHub issues and pull requests linked to this unit. */
  githubUrls: string[]
  /**
   * Its sub-issues, the level below a unit: drawn only while the unit is
   * open. Empty when it has none.
   */
  subIssues: PlanSub[]
  /** `phase:2` or `step:2`: how a task names this unit by its number. */
  tag?: string
  /** Other names of it: its issue key, its Linear key, its pull requests. */
  aliases?: string[]
  /** The session's tasks and written steps that belong to this unit. */
  work?: PlanSub[]
  /** The tracker's label names, when it was asked for them. */
  labels?: string[]
  /** `plan` is a step or task of the session's own written plan. */
  source: 'linear' | 'github' | 'plan'
}

/** A sub-issue of a unit, with enough to draw its own row. */
export type PlanSub = {
  key: string
  title: string
  /** The status as its tracker names it. */
  status: string
  /** Linear's status type, for the row's mark. */
  statusType: string
  url?: string
  labels?: string[]
}

/**
 * Something that stops the work: said in the chat, a unit marked blocked, or
 * an action the assistant left to the person (`you`).
 */
export type PlanBlocker = {
  /** `chat:<slug of the title>`, `you:<slug>`, or the unit's own key. */
  key: string
  title: string
  source: 'chat' | 'unit' | 'you'
  detail?: string
  url?: string
}

/** What the Plan tab draws: the plan's issues, or why it has none. */
export type PlanState = {
  /** The written plan's title. */
  title?: string
  /** The ledger issue the plan names, when it names one. */
  trackingKey?: string
  /** The Linear project the units belong to. */
  project?: string
  units: PlanUnit[]
  /** Phase names in milestone or heading order. */
  phases: string[]
  /** Older finished tasks left out of the unlinked group. */
  hidden?: number
  /** Why the tab is empty, when it is. */
  warning?: string
  /** What is blocked, from the chat and from the units' status and labels. */
  blockers?: PlanBlocker[]
  /** Epoch milliseconds the issues were read. */
  readAt: number
  isLoading: boolean
}

/** A task the session listed, with the issues it worked on at the time. */
export type PlanTask = {
  content: string
  status: 'pending' | 'in_progress' | 'completed'
  refs?: string[]
}

/** The row expanded in the pane, with its build log once fetched. */
export type OpenRow = {
  key: string
  log?: string[]
  isLoading: boolean
} | null

/** A pull request the session named: in a tool's result, a command or an answer. */
export type PullRequest = {
  /** `${repo}#${number}`. */
  key: string
  /** `owner/name`, lower case. */
  repo: string
  number: number
  url: string
  state: 'open' | 'draft' | 'merged' | 'closed' | 'unknown'
  head?: string
  base?: string
  title?: string
  /** Epoch milliseconds the session first named it. */
  seenAt: number
  /** Epoch milliseconds its state was last read from GitHub; 0 when never. */
  readAt: number
}

declare module 'claude-code' {
  interface PluginState {
    'dashone-community': {
      deploys: Shaped<Deploy[]>
      tokens: Shaped<TokenState>
      filters: Shaped<Filters>
      opened: Shaped<OpenRow>
      polledAt: Shaped<number>
      plan: Shaped<PlanState>
      planText: Shaped<string>
      isPinned: Shaped<boolean>
      openUnit: Shaped<string | null>
      openBlocker: Shaped<string | null>
      seenBlockers: Shaped<string[]>
      dirs: Shaped<string[]>
      repos: Shaped<string[]>
      touched: Shaped<string[]>
      prs: Shaped<PullRequest[]>
      work: Shaped<PlanTask[]>
    }
  }
}
