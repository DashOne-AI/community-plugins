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
| `plan-multi-agent` | Plans any piece of work on Opus 5.6, Opus 5.5 or Fable, for one agent or for a supervisor with several agents in parallel. It runs `diagnose` first when it is a problem, asks 3 to 10 gap-closing questions, and checks a backlog issue by issue against the code. It splits the work into units with dependencies, owned files, acceptance criteria, a production-write register and a merge gate, and minimizes what the human has to do. It picks normal or multi-agent mode and creates the Linear issue, sub-issues and plan document plus the GitHub ledger. Replaces `linear-plan`; `/linear-plan` still triggers it. |
| `loop-from-plan` | Takes an approved plan, creates one GitHub issue per phase, and launches its autonomous execution with `/loop`. Detects whether the plan is normal (one agent per phase) or multi-agent (units in parallel under a supervisor, from `plan-multi-agent`) and runs the matching loop. Implementers run on Sonnet and reviewers on Opus; it never escalates to Fable. Pairs with `loop-instructions-builder`. |
| `size-work` | Sizes work so every Linear issue has exactly one size signal at creation: a Fibonacci estimate (1, 2, 3, 5, 8) or, above 8, a `t-size-l` / `t-size-xl` label. Infers the size from scope, risk and validation and writes it without asking; points are difficulty to Done, never hours. Also audits issues with no size. Used by `diagnose`, `plan-multi-agent` and `spec-writer`. |
| `spec-writer` | Turns an idea into a spec with user stories and acceptance criteria, ready for an AI agent. |
| `doc-reader` | Finds and reads any document aloud-friendly, full or summarized. |
| `landing-page-conversion-analysis` | Audits a landing page by walking it as real buyer personas and delivers prioritized findings. |
| `close-session` | Closes a work session: commits and pushes code, merges green PRs, closes issues and finished epics, deletes merged and session-owned branches, registers new artifacts in the Project Index, then archives the session. `--dry-run` only lists what it would do. |
| `free-local-storage` | Frees local disk used by Claude Code on a Mac: removes unused worktrees that are fully backed up, node_modules of local repos, and cleans the npm, uv, pnpm, Homebrew and Playwright caches. Measures VMs (Colima, OrbStack, Docker Desktop) and app caches and prints the command for the user to run. Writes redacted handoff notes for archived chats and checks the memory folders for duplicates and broken links, with a script that spends no tokens. Dry-run first, writes or removes only after a yes. |
| `web-icons` | Adds brand and app logos (theSVG), emojis (Fluent Emoji), UI icons (Phosphor), a CSS glass effect and custom AI vector icons (Recraft) to web projects. Every icon is copied into the repo with its license and a manifest, nothing loads from a CDN at runtime, and logos are never modified. |

Plugin `dashone-social` (reels for Instagram and LinkedIn, `/plugin install dashone-social@dashone-community-plugins`):

| Skill | What it does |
|---|---|
| `reel-playbook` | Finds the idea when all you have is "I need a reel", or when you want another round. |
| `reel-pov` | You look calm while something painfully true happens to you. |
| `reel-chat-twist` | A conversation that turns out to be about your topic. |
| `reel-hidden-message` | Something ordinary holds a sentence worth finding. |
| `reel-tier-list` | You sort real things in public, and one is in the wrong place. |
| `reel-mission` | The same task done two ways, side by side. |

Each skill offers questions, directions and levers to play with, plus one finished example. `references/craft.md` covers the look and `references/studio.md` the tools: five films, your own scenes, a small synth and a renderer (needs `ffmpeg`, `playwright`, `numpy` and `scipy`). With `--history`, the renderer stops a reel that repeats one of the last six. Nothing is published without an explicit yes.

## Lanes, agents and loop scripts

`dashone-community` also ships what `plan-multi-agent` and `loop-from-plan` need to run a plan in lanes: one branch, one PR and one CI run per lane, merged to `staging` per wave. The rules live in one file, `references/lanes.md` (lane kinds, branch names, gates, waves, roles, disposal, graphify refresh). Both skills link to it and do not restate a rule; if they disagree, that file wins.

### Agents

Five agents, installed with the plugin:

| Agent | Model, effort | What it does |
|---|---|---|
| `scout` | Haiku, low | Read-only. Checks a unit's premise against the branch, maps the files a unit touches and audits backlog issues against the code. Queries the graphify graph first when the repo has one. Never edits. |
| `bookkeeper` | Haiku, low | Rebuilds the ledger with `ledger.py`, moves tracker issues between states with a comment, ticks PR checklist lines and updates the checkpoint. Writes only `.loop/`. Never edits code. |
| `verifier` | Haiku, low | Runs a unit or lane gate (running `gate_check.py` first on a lane gate) and reports PASS or FAIL with only the failing lines and the likely cause. |
| `lane-implementer` | Sonnet, medium | Implements the units of one lane in order, on the lane branch, one commit per unit with a `Unit:` trailer. Does not open the PR. |
| `reviewer` | Opus, high | Independent review of a lane diff flagged as risky. Sees only the diff and the acceptance criteria; ends with MERGE or DO NOT MERGE. Never edits or merges. |

`bookkeeper` needs your tracker's MCP tool names (for example Linear or Jira) in its `tools` list: add them to the frontmatter of `agents/bookkeeper.md` after install. Without them it cannot move issues.

### Loop scripts

Standard library Python 3.9+, in `plugins/dashone-community/scripts/loop/`. All are read-only except where noted and none fetches, so run `git fetch` first. Where a script takes `--base` it defaults to `origin/staging`; pass `--base origin/main` for a repo without staging.

| Script | What it does |
|---|---|
| `lanes.py` | Proposes lanes from owned files and derives lane `after:` edges from unit `depends_on`; rejects cycles. |
| `ledger.py` | Rebuilds unit and lane state from `Unit:` trailers, lane branches and PRs, with warnings. |
| `repo_check.py` | Per repo: `staging` exists, previews, merge queue, `concurrency` groups, path filters, graphify present and its refresh workflow installed. |
| `gate_check.py` | Pre-gate: freshness against the base, overlap with open PRs, no `graphify-out/` in a lane PR; caches by pair of SHAs. |
| `cleanup.py` | Dry run by default; with `--apply` disposes only of the resources the checkpoint lists. Lists merged branches for one confirmation and never deletes them. |

`templates/commit-msg` is a git hook that rejects a commit without a `Unit: <ISSUE-ID>` trailer. `loop-from-plan` installs it once per repo before the first lane and removes it at every stop (`cleanup.py` deletes it only if it is still identical to the template). To install it by hand, run this inside the repo (`.git` is a file in a worktree, so the hooks path comes from git, and the template path from the plugin):

```
cp "${CLAUDE_PLUGIN_ROOT}/templates/commit-msg" "$(git rev-parse --git-path hooks)/commit-msg" && chmod +x "$(git rev-parse --git-path hooks)/commit-msg"
```

Never overwrite a `commit-msg` hook that already exists: if it is byte-identical to the template, skip the copy (the run records it only when it put it there); if it differs, stop and tell the user. Do not install it when `git config core.hooksPath` is set (husky and similar): the path is shared or tracked, so the hook would not gate the lane worktrees; the ledger's `Unit:` trailer check still applies. Otherwise hooks are shared by every worktree of a repo, so the hook also gates the supervisor's own commits: they carry a `Unit:` trailer or are real merges, which it exempts. A hand install stays until you delete it.

### Graphify refresh

For repos that use graphify (`graphify-out/graph.json` exists), copy `templates/graphify-refresh.yml` to `.github/workflows/`. It pins `graphifyy` 0.9.131 and, on every push to `staging`, rebuilds the graph (code only, no API key) and updates one graph PR per wave on `chore/graphify-wave`. It never auto-merges. Lane PRs never carry the graph. Optional: add a repo secret `GRAPHIFY_PR_TOKEN` (GitHub App installation token or fine-grained PAT with contents and pull-requests write) so the graph PR runs CI; without it the PR has no CI and the supervisor checks that the diff touches only `graphify-out/`. A repo without `staging` changes `branches:` and `base:` in the template.

Wave close order:

1. Every lane of the wave is merged to `staging` and approved.
2. The last refresh run is green and the graph PR holds the final graph.
3. The supervisor merges the graph PR.
4. The bookkeeper closes the wave's issues with their evidence.

### Update

```
/plugin marketplace update dashone-community-plugins
```

Then update `dashone-community` from `/plugin`, or reinstall with the install command above. Re-apply your tracker tool names to `bookkeeper` if you edited the agent file.

## Execution Plan pane

`dashone-community` also ships a live pane beside the chat. It has four tabs: **Execution Plan** (the session plan, what blocks the work, its pull requests and your deployments, across every repository of the session), **This week** and **No date** (your Linear project's issues) and **Done**. It refreshes on its own. Open or close it with `/deploys`. It needs a Claude Code version that supports mods; older versions simply do not draw the pane.

- **Plan**: the units of the approved plan grouped by phase, with their Linear and GitHub issues and the session's tasks under each unit. `/deploys DAS-123` or `/deploys owner/repo#123` pins a ledger by hand; `/deploys refresh` rebuilds the plan from the conversation.
  - **Plan formats it reads**: units under coded headings (`### U1 · Title`, `### [U1] Title`, at `##` to `####`), a `Units`, `Steps`, `Phases` or `Changes` section (also in Spanish: `Unidades`, `Pasos`, `Fases`, `Cambios`), and `Phase N` headings. The estimate and the `lane:` or `depends_on:` notes in a heading are left out of the title.
  - **Live state**: with a `Tracker: DAS-123` line in the plan, or once the session files issues named `U1 · …` under one parent, each unit takes the state and link of the issue that repeats its code.
  - **Tasks**: from `TodoWrite`, `TaskCreate`/`TaskUpdate` or the app's own list. A task that names a unit (`U2: …`) goes under it.
- **This week**: the project's issues due Monday to Sunday, finished ones last. An issue the session worked on that is in neither list shows on top, under "This session", when it belongs to the project or the plan, or a commit, a branch or a pull request names it.
- **No date**: the project's open issues with no due date, the newest first.
  - A dot marks an issue the session worked on: created, edited, commented, or named in a commit, a branch or a pull request. Reading one does not count.
  - The project is the plan's, else the last worked issue's, else the one in `.claude/linear-project.json` at the root of the repository: `{"project": "<id, slug or URL>"}`. While the repository has no such file, a **Set up the Linear project** button asks the chat to write it.
  - It reads through the Linear connector of your session, and never writes.
- **Blockers**: a line the assistant opens with `BLOCKED` (or `BLOQUEADO`) and anything left for you, marked `✋`. A new one raises a toast and a notification. Click a question to open the replies it offers, as buttons: pressing one sends it to the chat as your answer.
- **Pull requests**: the pull requests the session works on, one line each (icon, `#443`, repository, `feat/x -> staging`): the branch of each session folder, any `gh pr create|view|merge|…` it runs and any `github.com/<owner>/<repo>/pull/<n>` link in the conversation. The icon is GitHub's own for the state: green open, grey draft, purple merged, red closed; the terminal draws a colored character. Read with `gh pr view`, an open one every minute, a finished one once; at most six rows. Their repositories join the session's for GitHub deployments.
- **Deploys**: what is building and the last results, one line each, naming the environment (Production in light blue, Staging in pink, Development and Preview in white) and the author, with the failed build's log lines. Keys while the pane has focus: `p` provider, `j` project, `s` status, `r` reset, `g` reload, `c` copy URL, `f` send a failed log to the chat, `u` rebuild, `b` roll back (both ask first).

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
