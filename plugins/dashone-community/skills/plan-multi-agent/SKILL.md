---
name: plan-multi-agent
description: Plans any piece of work end to end and leaves it ready to execute, by one agent or by a supervisor with parallel agents. Opus 5.6, 5.5 or Fable only, in plan mode. Runs diagnose first for problems, asks 3 to 10 gap-closing questions, reads every backlog issue against the code, and splits the work into units with dependencies, owned files, acceptance criteria, a production-write register and a merge gate. Picks normal or multi-agent execution, checks a readiness list, and after approval creates the Linear issue, sub-issues and plan doc (moved to Plan Ready) plus the GitHub ledger, then hands off to loop-from-plan. Works in Spanish or English. Use for "/plan-multi-agent", "/linear-plan", "planea esto", "arma el plan", "planéalo en Linear", "plan this", "plan this backlog for parallel agents", or to turn an idea, bug, incident or backlog into an executable plan with tickets. Not for implementing the plan.
argument-hint: "[idea, problem, or scope: a Linear project, a GitHub label, a list of issues]"
---

# plan-multi-agent

Idea, problem or backlog → closed gaps → units with acceptance criteria, dependencies and owned
files → the execution mode decided (normal or multi-agent) → Linear issue, sub-issues and plan
document, plus the GitHub ledger → handed to `loop-from-plan` with as little human work as possible.

A plan one person reads is not the same as a plan a supervisor and four agents execute without
asking questions. The failure modes are known:
- two agents edit the same file;
- a unit counts as "done" because the tests passed and nobody walked the journey;
- an agent applies a migration it should have asked about;
- the plan lives in a session that is gone by tomorrow.

This skill avoids them and does not call a plan ready until the readiness checklist passes.

The rules for lanes, routing, effort, disposal, staging and the lite path live in
[references/lanes.md](../../references/lanes.md); this skill links to them and does not restate
them. The helper scripts are `<skill base>/../../scripts/loop/` (`lanes.py`, `repo_check.py`,
`gate_check.py`, `ledger.py`, `cleanup.py`); the skill's base directory is given when it loads.
Anything with one right answer is computed by a script, never by hand.

All output goes in the language the user used. If that is Spanish, use neutral Latin American
Spanish. Follow the repo's own conventions (`CLAUDE.md`, `AGENTS.md`, contributing guide)
wherever they exist: branch naming, issue rules, how "done" is proven, what deploys on merge.

## Step 0: Opus 5.6, 5.5 or Fable, and plan mode (before anything else)

A skill's frontmatter cannot change the model or the permission mode; do it with tools.

1. **Model gate.** Allowed: Opus 5.6 (`claude-opus-5-6`), Opus 5.5 (`claude-opus-5-5`) or Fable
   (`claude-fable-5-*`). Check which model you are running as (your system prompt, or
   `get_session` if the session tools exist).
   - Allowed model: say nothing and continue. Plan on Opus 5.6 by default; use Fable only when
     the plan is ambiguous or high risk ([Roles and model routing](../../references/lanes.md#roles-and-model-routing)).
   - Otherwise, if `mcp__ccd_session_mgmt__set_session_model` exists (load it with ToolSearch),
     set `claude-opus-5-6` for this session and, if `set_session_effort` exists, effort `high`
     or above. Continue only once the switch took effect.
   - If no tool can switch it, tell the user in one line: "Switch to Opus 5.6 (`/model opus`) or
     Fable and run `/plan-multi-agent` again", and stop. Do not plan with another model.
2. **Plan mode.** Call `EnterPlanMode` (load it with ToolSearch if it is deferred). If the user
   rejects it, continue in strict read-only mode until the plan is approved: no Edit/Write
   outside the plan file, no commands that write, deploy, migrate or spend, no Linear or GitHub
   writes.

## Step 1: Problem, build or backlog?

Classify the request:

- **Problem**: something is broken, wrong, slow, failing or "doesn't work" (a bug, an alert, an
  incident, a regression, data that looks off).
- **Build or change**: a feature, an improvement, a migration, a refactor or a new project.
- **Backlog**: a set of existing issues to clear (a Linear project, a label, a list of issues).

If it is a **problem**, run the `diagnose` skill first (`diagnose`, or
`dashone-community:diagnose` when installed as a plugin) through its Steps 1 to 3: context,
read-only investigation with evidence, standard analysis. Do **not** stop at its Step 4
`ExitPlanMode`. Fold its report into this plan as the **Diagnosis** section and carry its
priority, effort and fix plan forward into Step 5. Do not re-ask questions `diagnose` already asked.
If `diagnose` is not available, apply its rules inline: identify the real process, build and
config that produced the symptom with real observability, and mark every hypothesis as
confirmed, ruled out or open. Never plan a fix on an unconfirmed cause.

If it is a **backlog**, run the inventory in Step 2b before asking anything.

**Lite path.** Before the full flow, check the hard criteria in
[Lite path](../../references/lanes.md#lite-path): 1 unit, 3 points or less, no migration, no
production write, one repo or none. If every one holds (a 2-point single unit, for example), do
exactly these steps, and skip the rest of this skill:
1. Step 0, then Step 2a (the Linear destination).
2. Size it with `size-work` (Step 4, Size) to confirm it is 3 points or less.
3. Run `repo_check.py` on the repo (Step 4, Repo check) for the no-staging check: a repo without
   `staging`, or a change that can only be tested in production, is asked about before the unit starts
   ([Branch flow](../../references/lanes.md#branch-flow-staging-first), rule 6).
4. Ask 1 to 3 questions. For a lite plan this overrides the minimum of 3 in Step 3.
5. Write a short plan with the marker (`Execution mode: normal`) and acceptance criteria.
6. Create one Linear issue and save the short plan as its document; in the same step move the issue
   to Plan Ready and read it back (Step 8 items 5, 7 and 8). With `Staging deploy: no`, live testing
   goes to the go-live issue: create or name it. No GitHub ledger, no sub-issues and no
   multi-agent sections; it runs in the main session or one agent.

If any criterion fails, it is a full plan: never call larger work lite.

## Step 2a: Find the Linear destination

Infer it; do not ask first:

1. The repo: mentions of a Linear team or project in `CLAUDE.md`, `AGENTS.md` or `README.md`, the
   git remote, and existing Linear issues that reference the repo (`list_issues` with a keyword
   query).
2. The client or project context of the session: a client-context skill if one is available,
   the working directory, the client named in the request.
3. Existing Linear projects that match (`list_projects`), so the work lands in one that already
   exists instead of a new one.

If the team or project is still ambiguous, it becomes one of the Step 3 questions. Statuses and
labels are per team: read them with `list_issue_statuses` / `list_issue_labels` before using
them.

## Step 2b: Backlog inventory (only for a backlog)

1. **Read every issue in full** (description, relations, comments), not the titles. For Linear
   use `list_issues` then `get_issue`; for GitHub use the issue tools or `gh`. Record its status,
   priority, parent, duplicates and linked pull requests.
2. **Verify each issue against the code, today.** Decide exactly one of, with evidence (file and
   line, or a PR number): `DONE`, `PARTIAL`, `NOT STARTED`, `DUPLICATE of X`, `DEPENDS ON X`,
   `OTHER REPO`, `NOT CODE`.
   - Check `git log` and the pull requests merged since the issue was written.
   - When a flag or a migration is involved, check production with a read-only query, never a write.
   - Run the audits as parallel Haiku scouts (the `scout` agent, `model: haiku`, low effort, set
     explicitly on each call), one per cluster of issues. Each returns only the verdict and its
     evidence, never raw logs ([Roles and model routing](../../references/lanes.md#roles-and-model-routing)).
     In a graphify repo the scout queries the graph first.
   - Date the audit, because each unit re-checks its own premise when it starts.
   - When an issue's description contradicts the code, the code wins; say so in the plan.
3. **Plan the closure of what is already done.** List the issues to move to Done, Duplicate or
   out of the project, each with its evidence. Plan no work for them. Apply those changes in
   Step 8, after approval, not while planning.

## Step 3: Close gaps, at least 3 questions and at most 10

Always ask at least 3 questions, and stop at 10. Use `AskUserQuestion` (up to 4 per call, so up
to 3 rounds), or a short text list when the answers are free-form. Each question must stand alone
and name what it is about.

- Never ask what you can verify yourself (code, logs, git, Linear, docs, database reads). Verify
  it, then ask about what is left.
- Prioritize the gaps that change the plan the most:
  1. **Outcome and done**: what the user observes when it is finished.
  2. **Scope**: what is explicitly out of scope.
  3. **Constraints**: deadline, budget, stack, environments, things that must not change.
  4. **Human touchpoints**: which accesses, accounts, approvals and secrets exist, and who holds
     them (this feeds Step 5).
  5. **Linear destination**, if Step 2a did not resolve it.
  6. **Rollout**: staging first, feature flag, who must be told. If a repo has no `staging` or a
     change can only be tested in production, ask before any unit starts
     ([Branch flow](../../references/lanes.md#branch-flow-staging-first), rule 6).
  7. **Execution** (when the work could run in parallel): whether to run it with several agents,
     the concurrency cap (default 4, "Max parallel agents"), whether the supervisor may merge on its
     own when the merge gate passes, and which production writes always need the user.
- For a backlog, the same rounds can carry the triage of each unit: yes, adjust, no or later,
  plus its priority.
- Stop asking once the answers stop changing the plan, but never before 3.
- When the user answers "I don't know", continue and record it as an assumption in the plan.

## Step 4: Size, units, lanes and execution mode

**Size.** Size the work with the `size-work` skill: a Fibonacci estimate **1, 2, 3, 5 or 8**, or
**L / XL** when it is larger than 8. Points measure difficulty to Done, never hours. The work is
**epic size** when it is L or XL, spans more than one repo or service, or needs more than one
independently shippable change.

**Units.** Split epic-size work, and every backlog, into **units**. A unit is a phase in plain
plans:
- it ships and is verified on its own, with its own acceptance criteria;
- it is one or more commits on its lane branch that one agent can finish alone;
- it is no larger than 8 points (`size-work`), with at most one migration; each unit carries its
  points in the plan.

Group a backlog by **root cause and file ownership**, not by issue title, and name the duplicates
each unit absorbs. Order the units so the one that removes the most risk comes first. When later
units need a test harness or fixtures as their gate, that unit goes first. Non-epic work is a
single unit.

**Dependency graph.** Give each unit `depends_on`, with no cycles. When two units touch the same
file, either order them, or restrict the shared file to a single dispatch line or schema entry and
put the logic in a new module. Units are grouped into lanes, not into waves, and the concurrency cap is "Max parallel agents" ([Concurrency controls](../../references/lanes.md#concurrency-controls)).

**Lanes.** Assign every unit to a lane by the rules in
[Lane kinds](../../references/lanes.md#lane-kinds) and
[When a change gets its own lane](../../references/lanes.md#when-a-change-gets-its-own-lane): any
kind (`fe`, one `be-<service>` per service, `infra`, `data`, a package, an isolated change). Use as
few lanes as the rules allow, from one upward; each lane beyond the first names the rule that
created it. Do not compute the assignment by hand:
1. Write the units as JSON (`id`, `owned`, `depends_on`, `isolate`) and run
   `python3 <skill base>/../../scripts/loop/lanes.py propose --path-map <repo>/.dashone/lanes.yml --units units.json --json`
   (JSON only; add `--default-lane` when files match no pattern). Justify every deviation from its
   proposal in the plan.
2. Run `lanes.py edges` with the same inputs for each lane's `after:`; exit 1 means a cycle, so fix
   the dependencies. Never write `after:` by hand.
3. Parallelism exists between lanes only; units in a lane run in plan order
   ([Units inside a lane](../../references/lanes.md#units-inside-a-lane)). Branches follow
   [Branch names](../../references/lanes.md#branch-names) (the parent id and the lane lowercased).

**Repo check.** For each repo the plan touches, run
`python3 <skill base>/../../scripts/loop/repo_check.py --repo-dir <repo> --json`: it reports
`staging`, previews on lane branches, merge queue, concurrency groups, path filters and graphify.
- No `staging`, or a change that can only be tested in production: say so in the plan's first
  lines and ask the user before any unit starts ([Repos without staging](../../references/lanes.md#repos-without-staging)).
  With `Staging deploy: no`, approving the plan answers the testing question, not any production
  write ([Branch flow](../../references/lanes.md#branch-flow-staging-first), rule 6).
  The marker records `Base:` with the branch used and why, per repo when they differ
  (`Base: web=staging, api=main`). Lanes branch from and merge to `staging`
  otherwise ([Branch flow: staging first](../../references/lanes.md#branch-flow-staging-first)).
- Missing quiet-CI settings become setup gaps in the plan.
- **Graphify.** When `graphify-out/` exists in a repo without the refresh workflow, add a setup
  unit in that repo per [Graphify refresh](../../references/lanes.md#graphify-refresh):
  copy `templates/graphify-refresh.yml` to `.github/workflows/`, add `graphify-out/cost.json` to
  `.gitignore` and `graphify-out/` to `.claudeignore`. Its owned files are
  `.github/workflows/graphify-refresh.yml`, `.gitignore` and `.claudeignore`, which a path map
  usually spreads over several lanes (or none), so give the unit `"isolate": "independent-rollback"`
  in the units JSON: it then gets its own lane and `lanes.py` does not reject it. `lanes.py` derives
  `after:` per lane, so a unit with no dependency still waits behind its lane's `after:`; the
  isolated lane is also how the setup unit avoids that wait.

**Cross-plan overlap check.** List open PRs and active branches in each repo and compare their
changed files with each lane's owned files. An overlap becomes an `after:` edge, a shared-file
rule or a question to the user ([Concurrency controls](../../references/lanes.md#concurrency-controls)).

**Waves.** One wave by default; add one only when later work needs staging approval of earlier work
([Waves](../../references/lanes.md#waves)). Waves are not a concurrency device: the cap on lanes running at once is "Max parallel agents".

**Routing, effort and disposal.** Choose each unit's implementer from the routing table
([Roles and model routing](../../references/lanes.md#roles-and-model-routing)), the effort per role
([Effort per role](../../references/lanes.md#effort-per-role)), and write how every resource the
run creates is disposed of, and which disposals need the user's confirmation
([Disposal](../../references/lanes.md#disposal)).

**Execution mode.** Choose one and write it in the plan marker:
- **multi-agent**: two or more lanes can run at the same time, and the user wants autonomous
  execution;
- **normal**: anything else. That includes a single lane with sequential units, a chain where every
  unit depends on the previous one, and a run the user wants done by one agent.

Never claim parallelism that the dependencies and owned files have not proven.

## Step 5: Execution strategy, with as little human as possible

Default to the agent doing the work. Classify every step:

- **Agent**: code, tests, reads, PRs, Linear and GitHub updates, and verification with the tools
  it has. Most steps.
- **Human, hard-blocked**: things the agent cannot do whatever it is authorized to do. Entering
  passwords or secrets, OAuth or consent screens, 2FA or OTP codes, pairing a device (a QR scan),
  payments, account-owner approvals, security or system settings.
- **Human, by policy**: things the repo rules reserve for a person, such as a merge that needs a
  human review or a message to a client.
- **Production write**: a migration, a backfill, a flag, a secret, a deploy, or a message sent on
  the user's behalf, and the release PR from `staging` to `main`. It goes in one
  **production-write register**, always needs the user's go-ahead, and agents never apply it; the
  agent writes the migration file and says so. Testing that can only happen in production is asked
  about before any unit starts (rule 6 of Branch flow covers `Staging deploy: no`).

Then minimize the human column:

1. **Verify that each human item really is human-only.** It may be something an available tool,
   MCP server, already-authenticated CLI, secret manager or subagent can do. If so, re-classify it.
2. **Batch and front-load the human items.** Group them into as few touchpoints as possible and
   schedule them before or in parallel with the agent work, so nothing stalls mid-run.
3. **Make each touchpoint one step.** If an `unblock-you` skill (or a similar hand-off skill) is
   available, apply it. Otherwise apply its rules inline:
   - a direct deep link to the exact screen, never a homepage;
   - any command the human runs, in its own code block;
   - secrets read from the clipboard (for example `"$(pbpaste)"`), never pasted into chat;
   - the exact check the agent runs afterwards to confirm it worked.
4. **Never fake a human step.** If the agent cannot verify something, the plan says so.

## Step 6: Write the plan

The plan starts with the **marker**, so `loop-from-plan` does not have to guess the mode. A plan
without `Base:` and `Lanes:` follows the earlier rules until it ends.

```
Execution mode: normal | multi-agent
Tracker: <Linear parent issue>, <GitHub tracking issue owner/repo#N when multi-agent>
Base: staging | <branch used, and why> | <repo=branch, ...> when repos differ (e.g. web=staging, api=main)
Lanes: <e.g. be; fe after be; templates (isolated)>
Waves: <N>
Previews: off | <which lane and why>
Staging deploy: yes | no | <repo=yes|no, ...> when repos differ
Max parallel agents: <N>   (multi-agent only, default 4)
Models: supervisor opus, implementers sonnet, reviewer opus on <lanes> | "none"
Effort: planner high, supervisor medium, implementers medium (high on <lanes>), reviewer high, helpers low
Lane agent refresh: 3 units
```

`Staging deploy:` is `yes` only when a staging environment is running; a `staging` branch is not proof.
Verify it (the deploy config, the URL) or ask. It decides when a unit is Done
([Tracking](../../references/lanes.md#tracking)).

Then this structure, written to the plan file:

```markdown
# Plan: <short title>

**TL;DR:** <outcome in one line> · Size: <1|2|3|5|8|L|XL> · Units: N · Lanes: N · Mode: normal|multi-agent · Human touchpoints: N

## Context
Why this work exists, what prompted it, the intended outcome.

## Diagnosis (only when it is a problem)
The `diagnose` report: root cause with evidence, classification, confidence.

## Inventory (only for a backlog)
Each issue with its verdict and evidence; the cleanup table (what moves to Done, Duplicate or out).

## Scope
In scope / out of scope / assumptions (including every "I don't know").

## Lanes
One section per lane (template below), naming the rule that created each lane beyond the first.

## Units
One section per unit (template below), then the waves and the conflict hot spots.

## Acceptance criteria (whole plan)
What the user observes when everything is done: observable from the product, not only from
the database.

## Human touchpoints
| # | What | Why it is human-only | When (before/parallel to unit N) | Exact steps | Agent check afterwards |

## Production-write register
| # | Write | Unit | Who approves | Rollback |

## Execution (multi-agent only)
Agent brief, merge gate, who merges, limits, routing and effort per role, disposal plan,
recommended session setup, authorization for the run.

## Risks and rollback

## Readiness checklist
The 22 lines below, each marked pass or fail.

## Linear and GitHub map
Project and milestones, parent issue, sub-issues, plan document, GitHub ledger and links.
```

**Lane template:**
```
### Lane <name>   branch: <owner>/<parent-id>-<lane>[-w<n>] (lowercase, see Branch names)   after: [..]   units: [U..]
rule:          the rule that created it (none for the first lane)
test set:      the suite or environment the lane gate runs
gate:          lane PR gate (full suite on base merged with lane head, the lane's journey)
reviewer:      opus | none (risky lanes: migration, auth, state semantics, money, an 8-point unit)
rollback:      revert the lane PR; rollback SQL when there is a migration
```

**Unit template:**
```
### U<n> · <name>   (<size>)   lane: <lane>   depends_on: [..]   parallel with: [..]
implementer:   sonnet (from the routing rule)
journey:       what the user does and sees, from the app, the API or the MCP
acceptance:    observable results ("I open X and see Y", "query Z returns ≥1 row from today")
gate:          the tests and replay or journey cases that must pass
tests:         the affected tests for the unit gate (from the owned files)
owned files:   paths the agent may edit
shared files:  path -> the single line it may add
contracts:     seam -> writer / reader / shape / latency budget (both sides)
steps:         agent / human, with files, services and tools
prod writes:   entries of the register, or none
blocked on:    the user | another repo | nothing
rollback:      revert the unit commit; rollback SQL when there is a migration
not in scope:  what looks related but is not this unit
```

Acceptance criteria are mandatory, at plan level and per unit. Write them as things a person
observes or a command returns, never as "implemented" or "works".

**Readiness checklist.** Mark every line pass or fail in the plan. A plan with any fail is a draft:
fix it before `ExitPlanMode`. Lines 9 to 12 and 18 to 21 apply only to multi-agent plans; mark them
"n/a" in a normal one.

1. Every unit has acceptance criteria that are observable, and a machine-checkable gate. "Tests
   pass" alone is not a criterion.
2. Dependencies form a graph with no cycles; units marked parallel share no owned file.
3. Every unit lists its owned files; overlaps are resolved by order or by the dispatch-line rule.
4. Contracts touched are written for every seam a unit crosses, both sides (writer and reader).
5. No unit is larger than one PR; an L unit says why it cannot split.
6. Every production write is in the register and marked as needing the user's go-ahead.
7. Human work and work in another repo are listed apart and do not block unrelated units.
8. Each unit says how to roll back.
9. The run's state can be rebuilt from the tracker alone: open PR = in progress or review, merged
   PR = in review with a deployed staging and done without one if the unit's gate passed
   ([Tracking](../../references/lanes.md#tracking)), issue without PR = todo, waiting on the user =
   blocked.
10. Names are deterministic (`<owner>/<parent-id>-<lane>`, lowercase, plus `-w<n>` per wave); units are
    commits `U<n>:` with a `Unit:` trailer; a re-run skips commits already on the lane.
11. The merge gate is a literal checklist. It says who merges and which units also need a separate
    reviewer and the user's go-ahead (state semantics, classification, migrations).
12. Limits are set: the concurrency cap, at most two retries per unit before it is blocked, and
    what happens when a unit's premise turns out false (close it with the evidence, do not build it).
13. Every PR is required to carry "contracts touched", the evidence and a "not verified" section;
    silence never means checked.
14. The supervisor runs on Opus. Implementers follow the routing rule (Sonnet), reviewers Opus;
    no subagent runs on Fable.
15. Each unit starts by re-reading its files and re-checking its premise against the default branch.
16. The plan lives where a new session can read it (Linear and the GitHub ledger), not only in a
    local file.
17. There is an out-of-scope list and acceptance criteria for the whole plan.
18. Every lane has a test set and a gate; an isolated lane names the rule that isolates it.
19. Every lane beyond the first names the rule that created it; there is no fixed minimum or
    maximum.
20. Haiku runs only in read-only roles (scout, bookkeeper, verifier); no implementer runs on Haiku.
21. The plan names how each resource the run creates is disposed of, and which disposals need the
    user's confirmation.
22. Every lane targets `staging`, or the plan states why not and the user approved it; a
    production-only test is asked about before any unit starts (with `Staging deploy: no`, the
    approved plan is that answer for testing).

Present the plan with `ExitPlanMode`.

## Step 7: Agent brief (multi-agent plans)

Every unit uses the same brief, written into the plan:

```
You implement the units of one lane of the plan in <tracker>, one at a time, in plan order.
Read the plan, the lane rules and your unit section first. Re-read the files you will touch and re-check that
the premise still holds on the lane's base branch; if it does not, stop and report.
Work in your lane's worktree on the lane branch, not a unit branch. Commit
each unit as `U<n>: <title>` with the trailer `Unit: <ISSUE-ID>`. Merge, never rebase
or force-push. Edit only the owned files; shared files get only the single line the unit lists,
with the logic in a new module.
Never apply a migration, backfill, flag, secret or deploy, and never send a message on the user's
behalf: write the migration file and say so in the PR.
Run only the unit's affected tests and its gate cases (the verifier runs the full suite at lane
level); regenerate any generated file the repo checks in. Walk the unit's journey and paste the
evidence. Do not touch `graphify-out/`.
Do not open a PR per unit and do not merge. The lane PR is opened by the supervisor.
Return: the commit SHAs, whether a migration was written, contracts touched, evidence, "not
verified", and what needs the user.

Lane: <lane>   Branch: <owner>/<parent-id>-<lane>   Worktree: <path>   First unit: <ISSUE-ID>
```

Everything above the last line is the fixed prefix and is identical for every lane and every
launch, so the prompt cache hits ([Caching](../../references/lanes.md#caching)). The last line is the variable
tail and goes last: lane, branch, worktree path and the unit to start with.

## Step 8: Create everything (after approval)

Only after the user approves the plan. Search before creating anything (`list_issues`,
`list_projects`, `list_documents`, `gh issue list`) and reuse what already exists instead of
duplicating it.

1. **Backlog cleanup.** Apply the inventory's cleanup table: Done, Duplicate or moved out, each
   with a comment that carries its evidence.
2. **Container.** For an epic or a backlog, use the matching Linear project, or create one with
   `save_project` if none fits, and create one milestone per wave or phase with `save_milestone`.
   For non-epic work, create no new project; use the team's existing project if one applies.
3. **Parent issue.** One issue for the whole plan (`save_issue`), with the TL;DR, the marker, the
   plan-level acceptance criteria and a link to the plan document. Its size is the label of the
   whole (`t-size-l` or `t-size-xl`) and no estimate, or an estimate of 8 or less when the whole
   plan is a single unit (`size-work`).
4. **Sub-issues.** One per unit, created with the parent issue set. Each has its acceptance
   criteria, gate, owned files and dependencies, its estimate (1 to 8, from the plan) and is
   assigned to its milestone. No issue is created without its size. Human
   touchpoints become their own sub-issues, assigned to the person who owns them and marked as
   blocking the issues that need them.
   With `Staging deploy: no`, also create the go-live issue, or name the existing one in the plan
   and the parent issue: it owns the live testing of every unit
   ([Tracking](../../references/lanes.md#tracking)).
5. **Plan document.** Publish the approved plan as a Linear document (`save_document`) in the
   project, or wherever the workspace keeps plan docs, titled `Plan: <title>`. Link it from the
   parent issue, and link the parent issue and the sub-issues from the document.

   In the same step, as soon as the document is saved and linked from the Linear issue (and the
   GitHub issue when there is one), move the parent issue and every sub-issue with its own plan to
   `Plan Ready` (`save_issue` with `state`). Each gets a short comment with the reason and the
   link to the plan. If the team has no `Plan Ready` (check with `list_issue_statuses`), use
   `Todo` and say so in the report.
6. **GitHub ledger.** For a multi-agent plan, or whenever the repo's rules require GitHub
   issues, do two things:
   - Create a GitHub tracking issue that carries the whole plan, starting with the marker. In a
     multi-repo plan it lives in the repo of the plan's primary working directory, or the one the
     user names; each other repo's lane issues link to it and it links back.
   - Create one GitHub issue per lane, and only when the repo's rules require it; none per unit.
     Each is cross-linked both ways with the Linear issues of its units.
   - The lane PR body, like every follow-up PR, carries `Part of <parent>` and the unit checklist.
     Each unit's line is `Part of` or `Closes` according to `Staging deploy:`
     ([Tracking](../../references/lanes.md#tracking)).

   `loop-from-plan` rebuilds the run's state from the tracker, the lane branches and the lane PRs
   (`ledger.py`). Branch names follow [Branch names](../../references/lanes.md#branch-names).
7. **Statuses.** The bookkeeper (Haiku, the `bookkeeper` agent) applies and verifies the state
   transitions below, with the team's real state names from `list_issue_statuses`:

   | From | To | When |
   |---|---|---|
   | Backlog / Todo | Plan Ready | Plan saved in Linear and linked from the Linear issue and the GitHub issue. |
   | Plan Ready | In Progress | Implementation starts (first branch or first commit for the issue). |
   | In Progress | In Review | The PR that carries it (its lane PR) is merged, with a deployed staging ([Tracking](../../references/lanes.md#tracking)). |
   | In Review | Done | Only when the repo's Definition of Done is met (read it from the repo's CLAUDE.md when it has one). |
   | In Progress | Done | No deployed staging: the PR is merged into the base branch and the unit's gate passed ([Tracking](../../references/lanes.md#tracking)). |
   | Any | Needs owner (or the team's equivalent "needs the human" state) | Something blocks that only the user can resolve; comment saying exactly what is needed. |
   | In Progress / In Review | Plan Ready | The plan changes in substance; comment why and update the plan document. |

   Every state change leaves a short comment with the reason and the link (plan, PR or
   evidence). An epic follows its sub-issues: In Progress if any advances, Done only when all
   are Done.
8. **Verify the states.** `get_issue` on the parent and every sub-issue. Confirm each is in the
   state just set and has its comment. If one is not, retry once, then report it in Step 9 as
   not applied. Never report the plan as created while an issue with a saved plan is still in
   Backlog or Todo.

## Step 9: Hand off to execution

Reply with:
- the Linear parent issue, sub-issues and plan document links, plus the GitHub tracking issue when
  there is one;
- the state of each issue, as read back in Step 8 item 8;
- any repo without `staging` or any production-only test, as a question still open for the user
  (with `Staging deploy: no`, name the go-live issue instead for the testing part);
- the human touchpoints the user should do now, each ready in one step as in Step 5;
- the next action.

Do not start implementing until the user says so.

**Normal plan.** Offer `loop-from-plan`, telling it to reuse the issues already created.

**Multi-agent plan.** Tell the user to run `/dashone-community:loop-from-plan` on the tracking
issue in a fresh session. It reads `Execution mode: multi-agent` and runs the supervisor loop.
Give the recommended session setup with the reason for each part:
- **Supervisor:** Opus 5.6, in the main session. Its mistakes, such as merging a bad lane PR, are
  the expensive ones, and its token use is small.
- **Implementers:** per the routing rule, Sonnet, one warm agent per lane, including retries (a
  retry may raise effort, never the model). `loop-from-plan` passes `model` and `effort` on every call.
- **Reviewer:** Opus, separate, on risky lanes, including adversarial review.
- **Helpers:** Haiku, read-only and bookkeeping roles only.
- **Never Fable for a subagent**, and no escalation of an implementer to a stronger model.
- **Effort per role:** as in the marker ([Effort per role](../../references/lanes.md#effort-per-role)).
- **Disposal:** the plan's disposal plan runs at every stop ([Disposal](../../references/lanes.md#disposal)).
- **Permissions:** production writes stay gated through the permission settings.
- **Timer:** a timer set inside a container dies with it. For a run that must survive a restart,
  use a pending scheduled wake-up.

Also give the **authorization the new session needs in its first message**, because permissions
granted in this session do not carry over: which branches agents may push to, whether the
supervisor may merge when the gate passes, and what it must never do without asking.

## Rules

- Never plan work for something the inventory found already done; plan its closure.
- Never claim a unit is verified when nobody ran the journey; the plan says who walks it.
- Do not create issues, change Linear or GitHub, or write to production before the plan is approved.
- Never infer parallelism that the owned files and dependencies have not proven.
- Never add a lane without a rule behind it, and never compute lanes, edges or ledger state by hand.
- An issue whose plan is saved never stays in Backlog or Todo; move it to Plan Ready in the same step that saves the plan.

## Failure modes to avoid

- Planning on a model other than Opus 5.6, Opus 5.5 or Fable, or outside plan mode without strict read-only.
- Planning a fix on an unconfirmed cause.
- Planning a backlog from titles, without reading each issue and checking it against the code.
- Grouping by issue title, which sends two agents to the same file.
- Splitting into a lane per unit "for parallelism" with no rule behind it, or labelling larger work lite.
- Acceptance criteria that read "implemented" or "tests pass".
- Leaving a migration or a backfill to the agent "if it is safe".
- Keeping the plan only in the planning session or in a local plan file.
- Saving the plan document and leaving the issue in Backlog or Todo, so nobody can tell its stage.
- Handing over a plan with a failed checklist line because the rest looked good.
