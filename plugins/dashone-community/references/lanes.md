# Lanes, routing and loop rules

The single source of the rules for `plan-multi-agent` and `loop-from-plan`. Both skills link here by heading and do not restate a rule. If a skill and this file disagree, this file wins.

Paths to scripts and templates are relative to the plugin root.

## Contents

- [Principle: prose for judgment, code for rules](#principle-prose-for-judgment-code-for-rules)
- [Lane kinds](#lane-kinds)
- [Branch names](#branch-names)
- [When a change gets its own lane](#when-a-change-gets-its-own-lane)
- [Units inside a lane](#units-inside-a-lane)
- [Gates](#gates)
- [Integration order](#integration-order)
- [Tracking](#tracking)
- [Rollback](#rollback)
- [Branch flow: staging first](#branch-flow-staging-first)
- [Repos without staging](#repos-without-staging)
- [Waves](#waves)
- [Roles and model routing](#roles-and-model-routing)
- [Effort per role](#effort-per-role)
- [Failure handling](#failure-handling)
- [Warm agents](#warm-agents)
- [Caching](#caching)
- [Disposal](#disposal)
- [Context and sessions](#context-and-sessions)
- [Concurrency controls](#concurrency-controls)
- [Graphify refresh](#graphify-refresh)
- [Lite path](#lite-path)
- [Scripts that enforce the rules](#scripts-that-enforce-the-rules)
- [Deferred](#deferred)

## Principle: prose for judgment, code for rules

Anything with one right answer is enforced by a script or hook that fails loudly: lane from path, ledger state, dependency edges, freshness, overlap, commit format. The agent is asked only for what needs judgment: splitting work, writing acceptance criteria, writing code, and deciding what to ask the user. An agent never computes by hand what a script computes. The mapping of rules to scripts is in [Scripts that enforce the rules](#scripts-that-enforce-the-rules).

## Lane kinds

A plan integrates through lanes, not unit branches. One lane is one branch, one PR and one CI run. The kinds below are conventions, not a fixed list.

| Lane kind | Holds | Typical order |
| --- | --- | --- |
| `fe` | Screens, components, styles, client state of one app | After the lanes whose contracts it consumes |
| `be-<service>` (one per service, for example `be-api`, `be-billing`) | APIs, handlers, schemas of that service | First when others consume its contract |
| `infra` | IaC, queues, buckets, permissions, CI or deploy config | Before the lanes that need the resource |
| `data` | Migrations and backfills, kept apart for their own rollback | Before the code that reads the new shape |
| `<package>` (for example `design-system`) | A shared library or design system, usually its own repo | Before the apps that import the new version |
| `<slug>` (isolated) | One large change that needs its own test set or environment | Its own `after:` edge, or parallel |

The order between lanes is declared per plan with `after:`. A common default is `fe` after the backend lane it consumes; a plan can reverse it, for example when the frontend defines a contract the backend then serves. Lane edges are derived from unit `depends_on` by `scripts/loop/lanes.py`; an agent never writes `after:` by hand. `lanes.py` derives `after:` at lane level only, so a unit with no dependency of its own still waits behind its lane's `after:`. A unit that must not wait goes to its own isolated lane (`isolate`, see [When a change gets its own lane](#when-a-change-gets-its-own-lane)).

## Branch names

| Case | Name | Example |
| --- | --- | --- |
| One-wave plan | `<owner>/<parent-id>-<lane>` | `jane/abc-100-be-api` |
| Wave `n` | `<owner>/<parent-id>-<lane>-w<n>` | `jane/abc-100-fe-w2` |

`<parent-id>` is the parent issue id lowercased (`ABC-100` becomes `abc-100`), and `<lane>` is lowercase too. Inside the suffix use `-`, never `/`. Git cannot hold both `abc-100` and `abc-100/fe` as refs.

## When a change gets its own lane

A unit goes to an isolated lane when at least one of these holds; otherwise it joins `fe` or `be-<service>`:

1. It carries a migration or a backfill.
2. It talks to a new external system or environment.
3. It needs its own fixtures, test suite or environment to prove it works.
4. It ships behind its own feature flag or on its own release date.
5. It lives in another repo. A branch cannot span repos, so each extra repo is always its own lane.
6. Its rollback must stay independent of the other lanes.

A unit also gets its own lane when it belongs to a different service or deploy unit than the rest: each independently deployed service is a separate lane.

**How many lanes.** As few as these rules allow, with no fixed minimum or maximum. One lane is the normal case for single-area work. Every lane beyond the first names, in the plan, the rule that created it. A lane with no rule behind it is merged into the closest lane. A repo can carry a path map, `.dashone/lanes.yml` (starter: `templates/lanes.yml`). The file is JSON written in YAML flow style, because `scripts/loop/lanes.py` parses JSON only: no comments, no trailing commas, double quotes. `lanes.py` proposes lanes from owned files and the path map, and the agent only justifies deviations.

## Units inside a lane

- A unit is still the unit of planning and of tracking: one sub-issue each, a day or less, with a due date and an estimate.
- In git, a unit is one or more commits on the lane branch, each ending with the trailer `Unit: <ISSUE-ID>` (for example `Unit: ABC-123`). The subject reads `U<n>: <title>`. No branch or PR per unit.
- Units in a lane run sequentially in v1, in plan order, by the same warm agent.
- Merge, never rebase or force-push, on any lane branch. This is the one statement of the rule; other sections link here.
- A lane commit without the trailer is rejected by `templates/commit-msg`; only a real merge commit (MERGE_HEAD present) is exempt.
- `loop-from-plan` installs the hook once per repo, before that repo's first lane (again after a stop and resume), and removes it at every stop (see [Disposal](#disposal)). Run in that repo:
  1. If `git config core.hooksPath` prints anything (husky and similar; the path is tracked or shared), do not install: tell the user, and rely on the trailer check of `ledger.py` (a unit without its trailer stays `todo`). Hooks are then not shared with the lane worktrees, so say nothing about them being gated.
  2. Otherwise let `hook="$(git rev-parse --git-path hooks)/commit-msg"` and `tpl="${CLAUDE_PLUGIN_ROOT}/templates/commit-msg"`. Make `hook` absolute, then decide by what is at `hook` (check `cmp -s "$tpl" "$hook"` and that repo's resources):
  3. Hook rule (it never overwrites a hook and never records one the repo already had):
     - No hook at the path: record `{"path": <absolute hook>, "template": <absolute tpl>}` under `hooks` in that repo's resources, then `cp "$tpl" "$hook" && chmod +x "$hook"`.
     - An identical hook exists and is already listed in that repo's resources: it is the run's own leftover from a stop that did not clean up. Keep the entry and do not copy.
     - An identical hook exists and is not listed: it was there before the run. Do not record it and do not copy.
     - A different hook exists: do not overwrite it. Stop and tell the user.
     - On resume, if the entry is already listed, do not add a second one.
  4. Without `core.hooksPath`, hooks are shared by every worktree of the repo, so the supervisor's own commits are gated too: they carry a `Unit:` trailer or are real merges.

## Gates

| Level | Runs | Who |
| --- | --- | --- |
| Unit | Tests affected by the unit's owned files, plus its acceptance checks | Lane implementer; the verifier confirms |
| Lane PR | Full suite on the base branch merged with the lane head, the lane's journey, and for isolated lanes their own test set or environment | Verifier runs it; the supervisor decides the merge |
| Risky lane | Separate review of the lane diff, commit by commit | Reviewer |

A lane is risky when it carries a migration, auth, state semantics or money, or when any unit in it is 8 points. The gate script, not the agent, decides pass or fail. A gate result is valid only for the SHAs it ran on (the base branch merged into the lane, and the lane head); this is the one statement of the rule, and a result is reused only when both SHAs are unchanged.

## Integration order

1. The backend lane commits its contract first (types, schema or OpenAPI) as its first unit.
2. The `fe` lane may merge the backend lane branch in after that commit, so frontend work starts early against the real contract.
3. The backend PR merges first. The `fe` PR opens after it, so its diff shows only frontend work.
4. Isolated lanes merge when their own gate passes, in their `after:` order.
5. The base, target and release path of every lane are those of [Branch flow: staging first](#branch-flow-staging-first).

## Tracking

- Issue tracker: one parent issue plus one sub-issue per unit.
- GitHub: one PR per lane. Its body has a checklist of the units, each with its own `Part of` or `Closes` line as set below. No GitHub issue per unit; one per lane only when the repo's rules require it.
- **Parent line.** Every PR, follow-up PRs included, carries a line `Part of <parent>` and never a closing keyword for the parent (`Closes`, `Fixes`, `Resolves`, `Completes` or their forms). Lane branches are named after the parent ([Branch names](#branch-names)), and the tracker reads an ID in a branch name as "closes" unless the body says `Part of`, so without that line a lane PR closes the parent on merge. `gate_check.py --parent <parent-id>` checks it (`--no-parent` for a plan with no parent issue). Two PRs are exempt from the line, because neither branch name carries the parent ID: the graph refresh PR (`chore/graphify-wave`) and the `staging` to `main` release PR. Neither may close the parent.
- **Deployed staging** means a running staging environment, not just a `staging` branch: a repo can have a `staging` branch and no deployed staging. The plan marker declares it, `Staging deploy: yes|no` (one per repo when they differ, `Staging deploy: web=yes, api=no`). A marker without the field: verify or ask; until known, treat it as `yes`, except in a repo with no `staging` branch, which has no deployed staging by definition, so `no`.
- **With a deployed staging:** each unit's line is `Part of <unit>`, never `Closes`: a merge to `staging` is not Done. The tracker integration moves each sub-issue to In Review when the lane merges; the issues are closed only at wave close, by the bookkeeper, with the evidence and the repo's Definition of Done ([Graphify refresh](#graphify-refresh), step 5, and [Waves](#waves)).
- **With no deployed staging:** a unit is Done when its PR is merged into the base branch and its gate passed. The PR body says `Closes <unit>` if the unit's gate passed, or `Part of <unit>` plus what is missing if not. Live testing belongs to the go-live issue, not to the unit. The bookkeeper still records the evidence and reads each state back.
- Ledger state comes from `scripts/loop/ledger.py`, never from the agent. A unit is done when its `Unit:` trailer is on the lane branch or, once the lane's PR is merged, in that PR's history on the base branch (a squash merge folds the trailers into the squash commit body, and `ledger.py` also reads them from the PR's own commits). A lane is done when its PR is merged. `ledger.py` checks only the trailer; it does not read gate evidence. A plan that touches several repos runs `ledger.py` once per repo, with `--repo-dir <repo>`, that repo's base and that repo's lane map (`.loop/lanes-<repo>.json`); one repo in the plan reads `.loop/lanes.json`.
- `ledger.py` is read-only: it reports state and warnings and changes nothing in git, GitHub or the tracker. The bookkeeper makes the tracker changes, attaches the gate evidence (the ticked checklist in the lane PR) and compares it with what the ledger reports; the agent supplies evidence links only.

## Rollback

Before merge, `git revert` the unit commit on the lane. After merge, revert the lane PR. Each lane and each unit says how it rolls back in the plan.

## Branch flow: staging first

Every lane branches from `staging` and merges back to `staging`. Wherever a rule says "default branch" for a lane's base, target or freshness check, read `staging`.

1. **Base and target.** Lane PRs target `staging`, and freshness merges pull `staging`, not `main`. The scripts agree: `gate_check.py`, `ledger.py` and `cleanup.py` all default to `--base origin/staging`. For a repo without staging, see [Repos without staging](#repos-without-staging). The scripts never fetch: run `git fetch origin` first.
2. **Test and approve in staging.** With a deployed staging, acceptance criteria are verified on it, the user approves there, and a lane counts as done when it is merged to `staging` and approved. With no deployed staging there is nothing to approve there: [Tracking](#tracking) says when a unit is Done.
3. **No merge to main.** Only the release PR (`staging` to `main`) reaches `main`. It is a production write: it is in the register and needs the user's go-ahead.
4. **Hotfix exception.** A hotfix branches from `main` and merges to `main` only when it meets every pre-deployment requirement (gate green, rollback written, approval) and every post-deployment check (smoke test or journey on production, monitoring clean). Right after, `main` is merged back into `staging` so the next release does not undo the fix.
5. **No previews by default.** Lane branches and lane PRs do not build preview deployments; staging is the test environment. Previews run only when the plan asks for one. The project's ignored-build step or git deployment settings skip every branch except `staging` and `main`.
6. **No staging, or production-only testing.** At planning time, if a repo has no `staging` branch or a change can only be tested in production, the plan says so in its first lines and asks the user before any unit starts. The loop repeats the warning in the BLOCKED block until the user answers. An approved plan with `Staging deploy: no` ([Tracking](#tracking)) is that approval for testing: live testing goes to the go-live issue and lanes may start. Only a `no` written in the approved plan's marker counts; an assumed `no` (a marker without the field) never does. It approves no production write: migrations, deploys, flags and the rest of the register keep their own go-ahead, and a repo with no `staging` branch still needs its exception ([Repos without staging](#repos-without-staging)).

## Repos without staging

A repo with no `staging` branch is handled as an approved exception, never silently. The plan states it in its first lines and the user approves it before any unit starts (rule 6 above). If approved, lanes branch from and merge to the default branch; each lane PR is then a production write in the register that needs the user's go-ahead, and each lane is tested before merge from its own branch. No lane starts until the exception is approved. The supervisor never merges such a PR: once its gate passes it stays ready and is listed for the user, who merges it. The plan marker says `Base:` with the branch actually used and why; when repos differ, one per repo (`Base: web=staging, api=main`). Every script call passes `--base origin/main` (or the branch actually used for that repo). `scripts/loop/repo_check.py` reports whether a repo has a `staging` branch, not whether staging is deployed; when a unit is Done follows `Staging deploy:` ([Tracking](#tracking)).

## Waves

A wave is a batch the plan releases to `staging` together. Inside a wave, units accumulate as commits on their lane branches, in parallel across lanes; at the end of the wave each lane opens its PR and merges to `staging`. The next wave starts after staging approval (with no deployed staging, after the wave's lanes are merged and their gates passed).

- One wave is the default. Add a wave only when later work needs staging approval of earlier work first.
- Each wave gets fresh lane branches named per [Branch names](#branch-names). Reusing a branch after a squash merge produces false conflicts, and a fresh name keeps the ledger simple.
- Branch count equals lanes per wave. A one-wave plan has exactly as many branches as lanes.

## Roles and model routing

The model follows the task: Haiku for reading, bookkeeping and running gates; Sonnet for writing code; Opus for judgment; Fable only for planning hard problems in the main session.

| Role | Model | Tools | Does |
| --- | --- | --- | --- |
| Planner (main session) | Opus; Fable for ambiguous or high-risk plans | All, plan mode | Runs `plan-multi-agent`, assigns units to lanes |
| Supervisor (main session) | Opus | All | Lane order, merge gate, questions to the user |
| Scout | Haiku | Read, Grep, Glob, read-only Bash | Backlog audits, premise re-check before a unit, file discovery |
| Bookkeeper | Haiku | Tracker, `gh`, checkpoint file; no code edits | State changes, comments, ledger rebuild, PR checklist ticks |
| Lane implementer | Sonnet | Edit, Write, Bash in the lane worktree | All units of one lane, kept warm across units |
| Verifier | Haiku | Bash (tests), Read | Runs unit and lane gates, returns only the failing lines and likely cause |
| Reviewer | Opus | Read, Grep, `gh pr diff`; no push | Reviews risky lanes commit by commit; sees only the diff and the acceptance criteria |

- Pass `model` and `effort` explicitly on every agent call, from these tables. They override the agent definition's own header.
- A subagent never runs on Fable.
- Haiku runs only in read-only and bookkeeping roles. No implementer runs on Haiku.
- Lane implementers differ by instructions, not model: each gets the stack rules for its side, loaded once and reused across its units.

| Unit profile | Implementer | Review |
| --- | --- | --- |
| 1 to 5 points, normal feature or fix | Sonnet (lane agent) | Only if the lane is risky |
| 8 points, or migration, auth, state semantics, money | Sonnet (lane agent), usually in an isolated lane | Opus |

## Effort per role

Effort is a cost lever like the model. The skill sets it by rule on every call (the Agent tool's `effort`; the session effort for the main session). An agent never raises its own.

| Role | Effort | Why |
| --- | --- | --- |
| Planner | High; extra-high on Fable for ambiguous plans | A planning mistake repeats in every unit |
| Supervisor | Medium per tick; high for merge decisions and conflict resolution | Most ticks are reconciliation, and the gate is a script |
| Scout, verifier, bookkeeper | Low | Bounded reads and short summaries |
| Lane implementer | Medium; high for 8-point units and isolated lanes | Follows the unit size |
| Reviewer | High | Judgment on risky diffs is the point of the role |

Where a client cannot change the main session's effort per tick, the supervisor runs at medium for the whole run. The plan marker carries `Effort:` per role so the routing is visible and auditable.

## Failure handling

- A unit fails twice: one fresh Sonnet retry, run at high effort, with what was tried; then BLOCKED. Raising effort is allowed; raising the model is not. Never move an implementer to Opus or Fable.
- A blocked unit blocks only its lane. The plan states per lane whether later units may continue.
- The agent never retries or works around a gate to unblock other units.

## Warm agents

- The supervisor starts one implementer per lane and keeps its agent ID in the checkpoint.
- For the next unit of that lane it continues the same agent with `SendMessage` instead of starting a new one, so the plan, the conventions and the files already read stay in context.
- The lane agent is replaced by a fresh one, with a lane handoff note, after N units (default 3, set in the plan marker as `Lane agent refresh`) or when it reports a large context.
- Every brief starts with the same fixed prefix: plan path, lane rules, safety rules. The variable part goes last.
- Every `SendMessage` re-injects the same short rule block: owned files, no production writes, the gate, the commit format with the `Unit:` trailer, and the merge rule ([Units inside a lane](#units-inside-a-lane)). Rules from the first brief fade; the rule block wins over anything earlier in the conversation.

## Caching

Caching cuts repeated cost inside a run.

| Layer | How |
| --- | --- |
| Prompt cache | The fixed brief prefix is identical across launches; warm agents and helpers reuse it |
| Context reuse | The warm lane agent keeps the files it already read; helpers return summaries, never raw logs |
| Read cache | Scout results (premise checks, file maps) are written to `.loop/cache/`, keyed by commit SHA, and reused until the lane branch moves |
| Dependencies and builds | CI caches dependencies by lockfile hash; worktrees share one package store instead of reinstalling |
| Test selection | Affected tests per unit from owned files; the full suite once per lane PR |
| Gate results | Keyed per the SHA rule in [Gates](#gates), in the file given to `gate_check.py --cache-file`; the cache covers freshness and `graphify-out/` only, the overlap and parent-link checks always run |

The prompt cache lives for minutes. A tick batches its helper calls together instead of spreading them out.

## Disposal

Every stop, pause or lane refresh cleans what the run created. The checkpoint lists each resource the run started, so a later session can clean what an earlier one left. `scripts/loop/cleanup.py` reads that list and touches nothing that is not on it.

| Resource | When | How |
| --- | --- | --- |
| Background agents | Unit or lane done, lane refresh, run stop | Stopped by ID; none left at the final stop |
| Background processes (dev servers, watchers, test runners) | After each gate | Stopped by the process ID the run started, recorded with its full command line and start time; a mismatch is skipped. Only that pid gets SIGTERM, not its children |
| Worktrees | Lane merged or abandoned | `git worktree remove`, then `git worktree prune` |
| Lane and wave branches | After the lane is merged and, with a deployed staging, approved | Repo auto-delete on merge, or one grouped confirmation at run end |
| `/loop` and scheduled wake-ups | Termination condition met, or everything blocked | Loop stopped; pending wake-ups the run scheduled are cancelled |
| Installed commit hook | Every stop (a resumed run reinstalls it at its setup) | Listed under `hooks` (path and template); `cleanup.py` deletes it only if it is still identical to the template, and keeps one that differs. A hook the repo had before the run is never recorded or removed |
| Preview deployments | Only when a plan turned them on | Removed when the lane merges |
| Test data and ephemeral environments | After the gate | Data and containers the run created are torn down; data it did not create is never touched |
| Working files | `.loop/cache/` at every stop; the rest when the plan closes | `cleanup.py` takes one path per entry, no globs. While the plan is open (a pause or a stop because everything left is blocked) `working_files` lists only `.loop/cache`: the checkpoint, the lane maps (`.loop/lanes.json`, `.loop/lanes-<repo>.json`), the owned-files lists (`.loop/lanes/<lane>-owned.json`), the lane handoff notes (`.loop/lanes/<lane>.md`) and the per-repo resources files (`.loop/resources-<repo>.json`) stay, because a later session resumes from them. When the plan is closed (every AC verified) the supervisor adds those files, one entry each, and removes the checkpoint last. Only untracked files; `.loop/` is the main worktree's |

A plan that spans repos runs `cleanup.py` once per repo, with that repo's `--repo-dir` and `--base`, the way `ledger.py` runs. The first repo reads the checkpoint's `## Resources` block. Every other repo has its own `.loop/resources-<repo>.json`: the same object as the block, holding that repo's `worktrees`, `processes`, `hooks`, `branches` and `working_files`, created at that repo's setup (before its first lane) and kept in the main repo's `.loop/`. `--resources-file` is opened as given, so pass an absolute path or one relative to the directory the command runs from (not to `--repo-dir`). The agents, wake-ups and test data of the whole run stay in the checkpoint block only. When the plan closes, the `resources-<repo>.json` files are working files too: list them under the checkpoint's `working_files` and delete them in the last apply, after every repo's call has read its own.

The plan names how each resource it creates is disposed of, and which disposals need the user's confirmation.

## Context and sessions

Warm lane agents live only as long as the session that started them; everything that must outlast a session lives in files and trackers.

- The `/loop` prompt stays short: authorization, termination rule and pointers to `.loop/plan.md` and `.loop/checkpoint.md`. Tables live in those files.
- Scouts, verifiers and the bookkeeper return only results (verdicts, failing lines, state), so logs and searches never fill the supervisor's or a lane agent's context.
- Before a lane agent is replaced it writes a lane handoff note; the new agent starts from that note.
- Compaction happens only at a pause, after the checkpoint is written.
- Planning and execution run in separate sessions, because permissions do not carry over.
- An agent ID cannot be continued from another session. After a restart, a resume or a new session, every lane starts a fresh agent from its lane handoff note.
- State is rebuilt from the tracker, the lane branches, the lane PRs and the checkpoints, never from memory.

## Concurrency controls

Work from other plans can merge or deploy at the same time. These controls protect against it.

1. **Fewer, larger merges.** One merge per lane, not per unit.
2. **Cross-plan overlap check.** At planning time, list open PRs and active branches in the repo and compare their changed files with each lane's owned files. An overlap becomes an `after:` edge, a shared-file rule, or a question to the user. At merge time `scripts/loop/gate_check.py` runs the same check and exits 1, and the supervisor does not merge. It runs on every gate, including a cache hit, and so does the parent-link check ([Tracking](#tracking)).
3. **Fresh before gate.** Merge the base branch into the lane only at lane start and right before the lane gate, by the merge rule in [Units inside a lane](#units-inside-a-lane). `gate_check.py` checks freshness against the local ref, so fetch first; the SHA rule is in [Gates](#gates).
4. **Serialized merge path.** Where the repo has a merge queue, lane PRs merge through it. Without one, the supervisor merges one lane at a time and re-runs the gate if the base branch moved since the last run.
5. **Merge is not release.** Lanes reach `main` only through the release PR ([Branch flow: staging first](#branch-flow-staging-first)). Incomplete user-facing work ships behind a feature flag, which stays in the production-write register.
6. **Quiet CI.** CI runs per lane PR, not per unit commit. Workflows cancel superseded runs on the same branch and filter by path, so a frontend lane does not run backend suites. `repo_check.py` lists what is missing as a setup gap.

## Graphify refresh

Applies to repos that use [graphify](https://pypi.org/project/graphifyy/) (a code knowledge graph under `graphify-out/`). Local hooks do not cover merges and GitHub's merge button runs none, so merges are refreshed in CI.

1. **Detection.** A repo is a graphify repo when `graphify-out/graph.json` exists (`repo_check.py`). Other repos are left alone.
2. **Setup unit.** When a plan touches a graphify repo without the refresh workflow, the plan adds a setup unit in that repo's lane: copy `templates/graphify-refresh.yml` to `.github/workflows/`, add `graphify-out/cost.json` to `.gitignore` and `graphify-out/` to `.claudeignore`.
3. **Lane PRs never carry the graph.** `gate_check.py` fails a lane PR that changes `graphify-out/`. This avoids `graph.json` conflicts.
4. **One graph PR per wave.** On every push to `staging`, the workflow rebuilds the graph and updates a single PR on the fixed branch `chore/graphify-wave`. It is not auto-merged.
5. **Wave close, in this order.** (1) Every lane of the wave is merged to `staging` and approved (with no deployed staging: merged into the base branch, its gate passed). (2) The last refresh run is green and the graph PR holds the final graph. (3) The supervisor merges the graph PR through the normal gate (diff limited to `graphify-out/`). (4) The bookkeeper closes the wave's issues that are still open, as [Tracking](#tracking) allows, with their evidence. The wave is not done until all four happen.
6. **Code-only.** Every refresh parses code locally with no API key. The semantic pass for docs and PDFs runs on demand only.
7. **Hotfix.** A hotfix merged back to `staging` updates the graph PR through the same push; it merges with the next wave close.
8. **Agents use the graph.** In a graphify repo the scout queries the graph first and reads files only for what the graph cannot answer.

## Lite path

Small work skips the multi-agent machinery. A plan is lite only when every criterion holds, checked before choosing the path:

- 1 unit
- 3 points or less
- no migration
- no production write
- one repo or none

If any fails, it is a full plan. A planner never labels larger work lite to skip the ceremony. A lite plan asks 1 to 3 questions, writes a short plan with the marker and acceptance criteria, creates one tracker issue, skips the GitHub ledger and the multi-agent sections, and runs in the main session or one agent.

## Scripts that enforce the rules

All scripts are read-only except where noted; none fetches, writes to GitHub or changes tracker state. Pass `--base origin/staging` (the default for `gate_check.py`, `ledger.py` and `cleanup.py`); the base for a repo without staging is in [Repos without staging](#repos-without-staging).

| Script | What it does |
| --- | --- |
| `scripts/loop/lanes.py` | Proposes lanes from owned files and the path map; derives lane `after:` edges from unit `depends_on`; rejects cycles |
| `scripts/loop/ledger.py` | Reports unit and lane state from `Unit:` trailers, lane branches and PRs (including squash merges), with warnings; read-only, it makes no state transition and does not read gate evidence. `--repo-dir DIR` (default `.`) sets where git and gh run |
| `scripts/loop/repo_check.py` | Per repo: `staging` exists, previews on lane branches, merge queue (from workflows, or a rulesets file that carries the rules), `concurrency` groups, path filters, graphify present and its refresh workflow installed |
| `scripts/loop/gate_check.py` | Freshness against the base ref, overlap with open PRs from other work (always run), the lane PR body's `Part of <parent>` line and no closing keyword on the parent (`--parent` or `--no-parent`, always run), no `graphify-out/` in lane PRs; caches the freshness and graphify-out result per pair of SHAs |
| `scripts/loop/cleanup.py` | Dry run by default; with `--apply` disposes of only the resources in the checkpoint list (matching processes, untracked files, linked worktrees, an installed hook identical to its template); lists merged branches for one grouped confirmation and never deletes them itself |
| `templates/commit-msg` | Git hook: rejects a commit without a `Unit: <ISSUE-ID>` trailer; honors the scissors line and `core.commentChar`; exempts only real merges |

**Owned files.** At launch the supervisor writes, from the plan's unit sections, one list per lane: `.loop/lanes/<lane>-owned.json`, a JSON list of the paths and globs the lane's units own (`gate_check.py --owned-file`). `gate_check.py` runs inside the lane's repo, so those paths are repo-relative. `lanes.py` reads the unit lists of the whole plan, so in a multi-repo plan its `owned` paths are prefixed with the repo directory (`web/apps/x`), and the path map uses the same prefixes.

## Deferred

Not in v1; do not plan around them.

- Parallel units inside a lane (units run sequentially, see [Units inside a lane](#units-inside-a-lane)). Git choreography risk.
- One session per lane. There is no real lock yet; if needed later, the lock is an open draft PR assigned to the session, not a file.
