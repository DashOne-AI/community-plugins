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
  /** `phase:2`, `step:2` or `unit:U1`: how a task names this unit. */
  tag?: string
  /** The tracker's own key, when the unit is drawn by its code (`U3`). */
  ref?: string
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
/** One reply a question of the assistant offers. */
export type BlockerAnswer = {
  label: string
  /** What the assistant said it will do on that reply. */
  line?: string
}

export type PlanBlocker = {
  /** `chat:<slug of the title>`, `you:<slug>`, or the unit's own key. */
  key: string
  title: string
  source: 'chat' | 'unit' | 'you'
  detail?: string
  url?: string
  /** The replies its question offers, each a button that sends it to the chat. */
  answers?: BlockerAnswer[]
}

/** What the Plan tab draws: the plan's issues, or why it has none. */
export type PlanState = {
  /** The written plan's title. */
  title?: string
  /** The ledger issue the plan names, when it names one. */
  trackingKey?: string
  /** The Linear project the units belong to. */
  project?: string
  /** That project's id, when Linear gave one. */
  projectId?: string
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

/** One issue of the Linear project, as the two issue tabs draw it. */
export type ProjectIssue = {
  key: string
  title: string
  status: string
  /** Linear's status type, for the row's mark and its order. */
  statusType: string
  url?: string
  /** `YYYY-MM-DD`. */
  dueDate?: string
  /** Epoch milliseconds. */
  createdAt?: number
  labels?: string[]
  /** Its project's id, or its name when no id came. */
  project?: string
}

/** An issue the session created, edited, commented, closed or committed against. */
export type WorkedIssue = {
  key: string
  /** Epoch milliseconds the session last worked on it. */
  at: number
  /** A commit, a branch or a pull request of the session named it. */
  isInRepo?: true
}

/** What the This week and No date tabs draw. */
export type IssuesState = {
  /** The project's name, when one was found. */
  project?: string
  projectId?: string
  projectUrl?: string
  /** The repository's root, when it has no file that names its Linear project. */
  missingIn?: string
  /** The Monday and the Sunday of the week read, `YYYY-MM-DD`. */
  from?: string
  last?: string
  /** Due this week, finished ones included. */
  due: ProjectIssue[]
  /** Open and with no due date. */
  undated: ProjectIssue[]
  /** Worked on in the session, whatever their date. */
  others: ProjectIssue[]
  hasMoreDue: boolean
  hasMoreUndated: boolean
  /** Why the lists are empty or old. */
  warning?: string
  /** Epoch milliseconds of the last read that succeeded; 0 when never. */
  readAt: number
  isLoading: boolean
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
      sentAnswers: Shaped<Record<string, string>>
      dirs: Shaped<string[]>
      repos: Shaped<string[]>
      touched: Shaped<string[]>
      prs: Shaped<PullRequest[]>
      work: Shaped<PlanTask[]>
      issues: Shaped<IssuesState>
      worked: Shaped<WorkedIssue[]>
      openIssues: Shaped<string[]>
    }
  }
}
