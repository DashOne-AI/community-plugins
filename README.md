<p align="center"><img src="assets/logo.png" alt="DashOne" width="120"></p>

# DashOne Community Plugins

Skills from DashOne that work for any team. Install the whole plugin, not skill by skill.

## Install

```
/plugin marketplace add DashOne-AI/community-plugins
/plugin install dashone-community@dashone-community-plugins
```

## What is inside

Plugin `dashone-community`:

| Skill | What it does |
|---|---|
| `diagnose` | Diagnoses a production bug, alert or incident: root cause with evidence, impact, severity, priority and a fix plan. |
| `handoff` | Appends a handoff entry to `Handoff.md` so work can resume in a fresh session after `/clear`. |
| `loop-instructions-builder` | Turns an approved plan into an execution-authorization prompt, checked against Claude Code's real hard limits. |
| `plan-multi-agent` | Plans any piece of work on Opus 5.5 or Fable, for one agent or for a supervisor with several agents in parallel. It runs `diagnose` first when it is a problem, asks 3 to 10 gap-closing questions, and checks a backlog issue by issue against the code. It splits the work into units with dependencies, owned files, acceptance criteria, a production-write register and a merge gate, and minimizes what the human has to do. It picks normal or multi-agent mode and creates the Linear issue, sub-issues and plan document plus the GitHub ledger. Replaces `linear-plan`; `/linear-plan` still triggers it. |
| `loop-from-plan` | Takes an approved plan, creates one GitHub issue per phase, and launches its autonomous execution with `/loop`. Detects whether the plan is normal (one agent per phase) or multi-agent (units in parallel under a supervisor, from `plan-multi-agent`) and runs the matching loop. Implementers run on Sonnet and reviewers on Opus; it never escalates to Fable. Pairs with `loop-instructions-builder`. |
| `size-work` | Sizes work so every Linear issue has exactly one size signal at creation: a Fibonacci estimate (1, 2, 3, 5, 8) or, above 8, a `t-size-l` / `t-size-xl` label. Infers the size from scope, risk and validation and writes it without asking; points are difficulty to Done, never hours. Also audits issues with no size. Used by `diagnose`, `plan-multi-agent` and `spec-writer`. |
| `spec-writer` | Turns an idea into a spec with user stories and acceptance criteria, ready for an AI agent. |
| `doc-reader` | Finds and reads any document aloud-friendly, full or summarized. |
| `landing-page-conversion-analysis` | Audits a landing page by walking it as real buyer personas and delivers prioritized findings. |
| `close-session` | Closes a work session: commits and pushes code, merges green PRs, closes issues and finished epics, deletes merged and session-owned branches, registers new artifacts in the Project Index, then archives the session. `--dry-run` only lists what it would do. |
| `free-local-storage` | Frees local disk used by Claude Code on a Mac: removes unused worktrees that are fully backed up, node_modules of local repos, and cleans the npm, uv, pnpm, Homebrew and Playwright caches. Measures VMs (Colima, OrbStack, Docker Desktop) and app caches and prints the command for the user to run. Writes redacted handoff notes for archived chats and checks the memory folders for duplicates and broken links, with a script that spends no tokens. Dry-run first, writes or removes only after a yes. |
| `web-icons` | Adds brand and app logos (theSVG), emojis (Fluent Emoji), UI icons (Phosphor), a CSS glass effect and custom AI vector icons (Recraft) to web projects. Every icon is copied into the repo with its license and a manifest, nothing loads from a CDN at runtime, and logos are never modified. |

## Execution Plan pane

`dashone-community` also ships a live pane beside the chat. It shows the session plan, what blocks the work and your Vercel and Netlify deployments, across every repository of the session, refreshing on its own. Open or close it with `/deploys`. It needs a Claude Code version that supports mods; older versions simply do not draw the pane.

- **Plan**: the units of the approved plan grouped by phase, with their Linear and GitHub issues and the session's tasks under each unit. `/deploys DAS-123` or `/deploys owner/repo#123` pins a ledger by hand; `/deploys refresh` rebuilds the plan from the conversation.
- **Blockers**: a line the assistant opens with `BLOCKED` (or `BLOQUEADO`) and anything left for you, marked `✋`. A new one raises a toast and a notification.
- **Pull requests**: the pull requests the session works on, one line each (`● #443 feat/x -> staging`): the branch of each session folder, any `gh pr create|view|merge|…` it runs and any `github.com/<owner>/<repo>/pull/<n>` link in the conversation. The mark is the state: green open, grey draft, purple merged, red closed. Read with `gh pr view`, an open one every minute, a finished one once; at most six rows. Their repositories join the session's for GitHub deployments.
- **Deploys**: what is building and the last results, one line each, naming the environment (Production in light blue, Staging in pink, Development and Preview in white), with the failed build's log lines. Keys while the pane has focus: `p` provider, `j` project, `s` status, `r` reset, `g` reload, `c` copy URL, `f` send a failed log to the chat, `u` rebuild, `b` roll back (both ask first).

- **GitHub deployments**: any repository of the session whose workflows deploy through a GitHub `environment:` lists its deployments (status, branch, commit, link to the Actions run). Repositories the session works on outside its folders join on their own: one a `gh` command names with `-R`/`--repo owner/repo` or a `gh api repos/owner/repo/...` path, and the repository of a pull request a `gh pr` command creates or shows. A session repository can also name its related ones in `.claude/related-repos.json` at its root (`["owner/repo", ...]`), read every minute; commit it and every session there picks them up. To list others by hand, set `DEPLOYS_PANE_GITHUB_REPOS` to a comma-separated list of `owner/repo`. It uses your signed-in `gh` (`gh auth login`), no extra token. A failed one shows its failed-step log; rebuild (`u`) reruns the workflow after asking; there is no rollback.

Vercel and Netlify tokens are read from `VERCEL_TOKEN` and `NETLIFY_AUTH_TOKEN` in the environment. To read them from Doppler instead, set `DEPLOYS_PANE_DOPPLER_PROJECT` (and optionally `DEPLOYS_PANE_DOPPLER_CONFIG`, `dev` by default). A token never enters the pane, the state or a log; when one is missing the pane names it and the other provider keeps working.

## Plugin project-management

A living Project Index for Claude: one published artifact with a shared database that catalogs everything a project holds by domain, with favorites, an icon and color per artifact kind, and an optional Linear daily status and board. Plus a client status update skill that writes the weekly client update or the daily snapshot.

| Skill | What it does |
|---|---|
| `project-index-builder` | Builds the Project Index from the project's docs, artifacts, repos, Drive and meetings. Ships a white-label page template in `assets/template.html`. |
| `project-index-manager` | Finds, registers, updates, favorites and audits records in an existing index, and answers "what is urgent today" from the daily status. |
| `client-status-update` | Weekly client update (doc plus message) from Linear, GitHub and Drive with a gap check, or the daily internal snapshot written to the index. |

```
/plugin marketplace add DashOne-AI/community-plugins
/plugin install project-management@dashone-community-plugins
```

## Plugin project-radar

A live Linear-backed project radar for Claude: a dashboard artifact plus setup, sync, daily brief and update skills, configured with one private file per account. Source: [DashOne-AI/project-radar](https://github.com/DashOne-AI/project-radar).

```
/plugin marketplace add DashOne-AI/community-plugins
/plugin install project-radar@dashone-community-plugins
```

## Optional companion: graphify

No skill here requires it. `graphify` turns a folder or repo into a navigable knowledge graph and pairs well with `diagnose` and `spec-writer` when you need architecture context.
It is third-party (Apache-2.0 and MIT, [Graphify-Labs/graphify](https://github.com/Graphify-Labs/graphify)) and is not bundled, so you get its updates from the source:

```
uv tool install --upgrade graphifyy
graphify install
```

Check it with `graphify --help`. Skip this section if you do not need codebase graphs.

## Notes

- All skills are written in English and work with requests in Spanish or English.
- These skills carry no client data and no credentials.
- License: MIT. See `LICENSE`.
