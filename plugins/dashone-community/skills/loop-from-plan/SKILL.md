---
name: loop-from-plan
description: Takes an approved plan and launches its autonomous execution in one move. Builds the execution-authorization prompt (via loop-instructions-builder), makes sure every phase or slice has a GitHub issue (cross-referenced when a slice spans repos), classifies the plan as normal (sequential) or multi-agent (parallel units under a supervisor, from plan-multi-agent), and starts the matching /loop with the plan's acceptance criteria as the stop condition. Implementers run on Sonnet and reviewers on Opus, set on each call; it never uses Fable. Takes an optional /loop interval (e.g. "10m"); omitted means self-paced. Works in Spanish or English. Use to go from "plan approved" to "running in a loop", e.g. "ejecuta este plan en loop", "arranca el loop con este plan", "corre el plan hasta que se cumplan los ACs", "run this plan in a loop", "/loop-from-plan".
---

# Loop From Plan

## What this is

`loop-instructions-builder` produces an execution-authorization prompt and stops, and the user then pastes it into `/loop` by hand. This skill removes that manual hop: same analysis, same prompt quality, but the output is **fed directly into `/loop`** and execution starts immediately. It also guarantees the plan is tracked as GitHub issues before any code gets touched (one issue per phase/slice, cross-repo issues cross-referenced when a slice spans more than one repo), and wires per-iteration issue verification into the loop prompt itself.

Pipeline: find plan → analyze blockers → ensure one GitHub issue per phase/slice (cross-repo if a slice touches more than one repo) → build prompt → adapt for loop execution (embeds issue-verification instructions) → invoke `/loop`.

Before all of that, Step 0 classifies the plan as **normal** or **multi-agent**. Everything below describes the normal plan; the section "Multi-agent plans" lists exactly what changes for the other one. The rules that both skills share (lanes, routing, warm agents, disposal, concurrency, graphify) live in [references/lanes.md](../../references/lanes.md); this skill links there and does not restate them. Scripts are called as `<skill base>/../../scripts/loop/<x>.py`, with the skill's base directory as given when it loads.

## Step 0: Normal plan or multi-agent plan

Classify the plan before anything else. A plan written by `plan-multi-agent` says it in its marker: `Execution mode: normal` or `Execution mode: multi-agent`, followed by its tracker. The marker wins. Without a marker, it is **multi-agent** only when one of these is true:

1. Its first lines contain `Execution mode: multi-agent` together with a tracking issue (a marker written by hand).
2. It names a tracking issue as the ledger and its units have `depends_on` and owned files.
3. The user asks for it explicitly ("multi-agent", "several agents in parallel", "varios agentes en paralelo").

The marker of a lane plan also carries `Base:`, `Lanes:`, `Waves:`, `Previews:`, `Models:`, `Effort:` and `Lane agent refresh:`; read them, they feed the run (the base for every script's `--base`, one per repo when the marker says `Base: web=staging, api=main`; the lanes for the lane map; the effort per role, with the implementers' level per lane, for each Agent call; the refresh threshold for the warm agents). Anything else is **normal**. For a normal plan written by `plan-multi-agent`, Step 2 reuses the Linear and GitHub issues it created instead of creating new ones. If a plan has independent-looking phases but none of the three signals, stay normal and say in the pre-launch summary that it could run in parallel once it is planned with `plan-multi-agent`. Never infer parallelism silently: without owned-files analysis, parallel agents collide on the same files.

For a normal plan, continue with Step 1 unchanged. For a multi-agent plan, follow Steps 1 to 4 with the changes in "Multi-agent plans" below.

## Model and effort per role (fixed, every plan, every call)

Which model and effort a subagent runs on is decided here and by [Roles and model routing](../../references/lanes.md#roles-and-model-routing) and [Effort per role](../../references/lanes.md#effort-per-role), not by the plan's own wording, not by the agent definitions on the machine, and not by how many times a step failed.

| Role | Model | Effort | Agent tool arguments |
|---|---|---|---|
| Supervisor (the main session) | Opus | Medium per tick; high to merge or resolve a conflict | Not a subagent: this table does not change its model |
| Lane implementer: any subagent that edits files or writes tests, including a plan with a single agent | Sonnet | Medium; high for an 8-point unit, an isolated lane and every retry | `model: "sonnet"`, `effort` |
| Reviewer: the separate reviewer of a lane or phase, and any adversarial review | Opus | High | `model: "opus"`, `effort: "high"` |
| Scout: premise checks, file maps, audits (read-only) | Haiku | Low | `model: "haiku"`, `effort: "low"` |
| Bookkeeper: tracker transitions, ledger rebuild, checklist ticks | Haiku | Low | `model: "haiku"`, `effort: "low"` |
| Verifier: runs unit and lane gates | Haiku | Low | `model: "haiku"`, `effort: "low"` |

- Pass `model` and `effort` explicitly on **every** Agent tool call, from this table. They override the header of the agent's own definition, so an agent defined on another model (for example one pinned to Fable) still runs on the model here. Never rely on the default. Use the plugin's `scout`, `bookkeeper`, `verifier`, `lane-implementer` and `reviewer` agents; in a normal plan the implementer may be the setup's own bounded-implementation agent or `general-purpose`, still on Sonnet.
- Never use Fable for a subagent. A failed implementer is retried by a fresh one on Sonnet at high effort with what was tried; then BLOCKED. Retries raise effort, never the model: no implementer moves to Opus or Fable.
- Haiku runs only in read-only and bookkeeping roles (scout, bookkeeper, verifier); no implementer runs on Haiku.
- A reviewer receives only the diff and the done-criteria, never the implementer's reasoning.
- If the plan names another model or effort for a role, this section wins; say so in the pre-launch summary.

## Step 1: Load the builder and run its analysis

Invoke the `loop-instructions-builder` skill (Skill tool) and follow its Steps 1 to 3 **fully and freshly**:

1. Find the real plan (active plan-mode file, pasted plan, or ask; a one-liner is not enough).
2. Check every step against Claude Code's hard limits (hard-blocked / needs-specific-ask / regular). Do not skip this or do it from memory. The entire value is re-deriving what's blocked for *this* plan.
3. Write the authorization prompt with the builder's fixed shape (authorized list, hard-blocked carve-out if any, sequencing constraints if real, stop-and-flag block, testing-rigor instruction, anti-blanket clause, closing summary request).

**Delta only when the plan comes from `plan-multi-agent`.** Such a plan already carries a production-write register and human touchpoints. Do not re-derive them: read them from the plan and run the builder's check only on the **delta**, the steps those two lists do not cover (a step the plan added, a command an agent will actually run that the register does not name). Anything the register covers stays a hard carve-out exactly as the plan wrote it. A plan without a register gets the full analysis above.

Do NOT execute the builder's Step 4 (deliver as copy-paste block). This skill replaces delivery with execution.

## Step 2: Ensure one GitHub issue per plan phase/slice

Each phase or slice in the plan is a unit of work with its own issue. **For a plan with lanes the tracking unit is the lane, not the slice:** reuse the Linear parent issue and the Linear sub-issue per unit that `plan-multi-agent` created, create a GitHub issue per lane only when the repo requires one, and create none per unit (see [Tracking](../../references/lanes.md#tracking)). The slice-by-slice steps below apply to normal plans; read "slice" as "lane" where a plan has lanes. This is what makes progress visible per-slice (to the user, to a GitHub Project board, to a future session) instead of one opaque "implement the plan" blob. Do this once, right after Step 1's blocker analysis, before building the loop prompt.

1. **Confirm `gh` is usable.** Run `gh auth status`. If it fails, tell the user `gh` isn't authenticated and stop before creating anything or launching the loop. Do not silently skip issue creation and proceed as if this step succeeded.

2. **Identify the main repo.** The repo of the plan's primary working directory: `gh repo view --json nameWithOwner -q .nameWithOwner`. If that directory isn't a git repo yet, stop and tell the user (issues need a repo to attach to), and offer to `git init` per the standing guidance on that, but don't do it unilaterally.

3. **Break the plan into phases/slices.** Use the plan's own phase/step structure; plan-mode plans are typically already sliced into steps or milestones. If the source is a flat task description instead, derive natural slices from it at the granularity a human would PR separately. Each slice = exactly one issue in the main repo, at minimum.

4. **Detect cross-repo slices.** For each slice, check whether its steps touch paths outside the main repo: other project directories among this session's additional working directories, other repo names/paths the plan names explicitly, or submodules of the main repo (`git submodule status`) whose path the slice's steps touch. A slice confined to the main repo needs one issue; a slice touching N repos needs one issue per repo it touches.

5. **Search before creating, never duplicate.** For each (slice, repo) pair, search first: `gh issue list --repo <owner>/<repo> --state all --search "<slice title keywords>"`. If an existing issue already represents this slice, reuse it (record its number) instead of creating a new one.

6. **Create missing issues, cross-referenced when multi-repo:**
   - Create the main-repo issue first: `gh issue create --repo <owner>/<repo> --title "[Phase N] <slice name>" --body "<slice description + this slice's own acceptance criteria, not the whole plan's>"`.
   - For each secondary repo the slice touches: `gh issue create --repo <owner>/<repo2> --title "[Phase N] <slice name>" --body "<same, plus a line: 'Part of: <owner>/<repo>#<main-issue-number>'>"`.
   - Then comment back on the main issue listing every secondary issue just created: `gh issue comment <main-issue-number> --repo <owner>/<repo> --body "Sub-issues: <owner>/<repo2>#<N2>, ..."`.
   - Creating the main issue first, then referencing its number from the secondary issues, then commenting back, is what makes GitHub's native cross-linking work in both directions without having to guess a number before it exists.

7. **Record the mapping.** Build a slice → issue(s) table (`repo#number`, one row per slice, listing every repo it touches). Step 3 embeds this table directly in the loop prompt so every iteration can check against it.

Do not move anything to "In Progress" yet in this step. That happens when work actually starts on a slice, which is the loop's job per-iteration (Step 3 below), per the standing "mark In Progress when starting" rule, not this one-time setup step.

## Step 3: Adapt the prompt for /loop

The builder's prompt is written as a one-shot authorization. A /loop prompt re-fires every iteration, so add these adaptations on top of the builder output. For a multi-agent plan, items 4 and 5 become the lane map and the warm lane agents (M2, M8 below), and the prompt stays short (end of this step).

1. **Acceptance criteria as termination condition.** Extract the plan's acceptance criteria (or its "what done looks like" section; if the plan has neither, derive observable ACs from the plan's steps and list them explicitly). Append a block:

   ```
   ### Acceptance criteria (loop termination condition)
   - [AC 1]
   - [AC 2]
   ...
   The loop ends ONLY when: (a) every AC is verified with real evidence (not
   assumed), or (b) everything remaining is blocked waiting on the user.
   In either case: stop the loop (ScheduleWakeup with stop: true) and deliver
   the closing summary.
   ```

2. **Iteration semantics.** State that each iteration must: re-read current state (do not trust memory of a prior iteration, since the repo, deploys, and DB may have moved), pick up the next unfinished/unblocked item, work it to a verified state, and update progress. Blocked items go in the BLOCKED block and stay visible every iteration until resolved; unblocked work continues in parallel.

3. **No-progress guard.** If two consecutive iterations make zero progress on the same item for the same reason, stop iterating on it, mark it BLOCKED with the honest diagnosis, and move on, or stop the loop entirely if nothing else remains.

4. **Issue-per-phase verification** (normal plans; a multi-agent plan uses the lane map, M2). Embed Step 2's slice → issue mapping directly, and require every iteration to check against it before touching code:

   ```
   ### Issues per phase (verify every iteration, before touching code)
   - Phase 1, <title>: <owner/repo>#<N>
   - Phase 2, <title>: <owner/repo>#<N> (cross-repo: <owner/repo2>#<M>)
   ...

   Before touching code in any iteration: confirm the phase you are about to work
   on has an issue in the list above. If the phase has no issue yet (it came up
   after this prompt was built, or the plan's scope grew), create it before
   continuing, with the same rule used when the plan was built: 1 issue in the
   main repo, +1 issue per additional repo the phase touches, cross-referenced
   with each other. When you start working on a phase, move it to "In Progress"
   (global Project status rule, if the issue is linked to one). When you complete
   and verify a phase, close its issue(s) with a short comment containing the
   verification evidence.
   ```

5. **Agent per step** (normal plans; a multi-agent plan uses one warm agent per lane, M8). The main session orchestrates; each phase/slice is delegated to a subagent (Agent tool) with the model and effort from "Model and effort per role": implementers on Sonnet, reviewers on Opus, always passed explicitly. Pick the `subagent_type` your setup defines for bounded implementation work (for example `implementer`), or `general-purpose` if it defines none; the model stays Sonnet either way. Mark a phase for review when it is risky (state semantics, auth, migrations, anything the plan flags). Embed the mapping in the prompt:

   - No delegation (the main session does it): design decisions, merges, anything that requires the user's judgment.

   ```
   ### Agent per phase (model fixed on every call; never Fable)
   - Phase 1, <title>: <subagent_type>, model "sonnet", review: no
   - Phase 2, <title>: <subagent_type>, model "sonnet", review: yes (reviewer model "opus")
   ...

   Delegate each phase with the Agent tool, passing model "sonnet" explicitly on
   every call, even if the agent's own definition names another model. If the
   agent reports 2 consecutive gate failures on the same phase, launch ONE fresh
   agent, also model "sonnet", passing it what was tried and why it failed. Do not
   switch to Opus or Fable to implement. If that retry also fails, mark the phase
   BLOCKED with the diagnosis. For a phase marked review: yes, before closing its
   issue launch a separate reviewer with model "opus" that receives only the diff
   and the phase's acceptance criteria; fix what it finds (on Sonnet) before closing.
   ```

   If your setup has a hook or rule that warns after repeated gate failures, route it to that single fresh Sonnet retry. A slash command the user has to type, such as a manual model switch, cannot run inside an autonomous loop.

6. **Checkpoint and resume.** Embed this block so every iteration, including the first one after a `/compact`, follows the "Pauses and compaction" section below. Fill `<plan path>` with the plan file (or `.loop/plan.md`, see that section):

   ```
   ### Checkpoint and resume (every iteration)
   First, before anything else: read .loop/checkpoint.md and the plan it points
   to (<plan path>). If the checkpoint exists, verify that its current step
   matches the plan and the real state of its issue(s). If they match, continue
   from its "Next exact action". If they do not match, stop and ask the user;
   do not guess.
   At every pause, in this order: finish the step in progress (never leave it
   half done), update the issues as above, overwrite .loop/checkpoint.md
   (written at, plan path, current step and state, completed steps, blocked
   items, decisions and why, next exact action, issue/PR/plan links), and only
   then tell the user: "You can compact now: /compact keep the plan, the
   current step, the decisions and the issue and PR IDs".
   ```

   If the `daily-driver:handoff` skill is available in the session, add one line to the block: "After writing the checkpoint, save the handoff note with daily-driver:handoff, pointing to .loop/checkpoint.md."

7. **Keep the prompt short.** The `/loop` prompt carries the authorization, the termination rule (ACs), the hard carve-outs and a pointer to `.loop/plan.md` and `.loop/checkpoint.md`. Tables (lane map, units, agent routing, the plan's brief and rule block, the issue mapping once it passes about ten rows) live in those files, written once at launch under a `## Run tables` heading of `.loop/plan.md` (copy the plan there first if it only exists in the conversation, see "Pauses and compaction"), and every iteration reads them from there instead of from the prompt. See [Context and sessions](../../references/lanes.md#context-and-sessions).

Keep everything else from the builder's prompt verbatim (carve-outs, sequencing, anti-blanket clause). Language: the template blocks above are written in English. If the plan or conversation is in another language, translate the blocks into that language before embedding them in the prompt.


## Step 4: Launch /loop

Invoke the `loop` skill (Skill tool) with args = `[interval] <adapted prompt>`:

- If the user passed an interval to this skill (e.g. `/loop-from-plan 10m`), prepend it.
- Otherwise omit the interval. Self-paced dynamic mode is the default and correct for plan execution (pace matches the work, not a timer).

Before launching, show the user, **outside** any code block, a summary covering: what's authorized, what's carved out as theirs (if anything), the issues created or reused per phase (`repo#number` list, flagging any cross-repo pairs), the models and effort per role ("implementers Sonnet, reviewers Opus, helpers Haiku", noting any plan model this overrides), and the ACs that will stop the loop. Then launch immediately; do not ask for confirmation (the user invoked this skill precisely to skip that hop). Exception: if Step 1's analysis found a hard-blocked step that the ENTIRE plan depends on, or Step 2 could not get a usable main repo (`gh` unauthenticated, target not a git repo), don't start the loop. Surface the blocker first and stop.

## Multi-agent plans

The normal flow delegates one phase at a time. A multi-agent plan has a **supervisor** (the main session in the loop) and **lanes**: each lane is one branch, one PR and one warm implementer agent that works its units in order, while lanes without an `after:` edge between them run at the same time ([Lane kinds](../../references/lanes.md#lane-kinds)). These are the only changes; the builder analysis (Step 1, delta only), the termination-by-ACs rule, the no-progress guard and the checkpoint stay as written. The rules themselves are in [references/lanes.md](../../references/lanes.md); the items below say how this loop applies them.

**M1. The ledger is rebuilt by script (replaces Step 2).** Read the plan from the tracker the marker names: the Linear parent issue and its plan document, and the GitHub tracking issue. `plan-multi-agent` already created the Linear sub-issues per unit and the tracking issue: reuse them and create only what is missing, searching first as in Step 2. State is **never** taken from memory and never computed by hand. Every iteration the bookkeeper (Haiku, low effort) runs `git fetch origin` and then `python3 <skill base>/../../scripts/loop/ledger.py status --lanes .loop/lanes.json --repo-dir <repo>`, once per repo of the plan, each with its own base (add `--base origin/<Base>` when that repo's `Base:` is not `staging`), and compares the results with the tracker. `.loop/lanes.json` is the lane map as the script reads it (`{"<lane>": {"branch": "<owner>/<parent-id>-<lane>", "units": ["<ISSUE-ID>", ...]}}`, units in plan order), written once at launch from the plan; a multi-repo plan writes one map per repo, `.loop/lanes-<repo>.json`. At the same launch the supervisor writes `.loop/lanes/<lane>-owned.json` for every lane, a JSON list of the repo-relative paths its units own, taken from the plan ([Owned files](../../references/lanes.md#scripts-that-enforce-the-rules)); `gate_check.py` reads it in M3. A unit is done when its `Unit:` trailer is on the lane branch (or, after a merge, in the PR's history); a lane is done when its PR is merged; the script reads only the trailer, not the gate evidence, so the bookkeeper also ticks the lane PR's checklist and checks that every done unit has its evidence ([Tracking](../../references/lanes.md#tracking)). Tracking is the bookkeeper's job: when a lane merges, it moves each unit's Linear sub-issue to In Review with the PR link (the lane PR says `Part of`, not `Closes`), and it closes the issues only at wave close (M9) with the evidence; it reads every change back and never reports a state it did not read back. Warnings from the script (a trailer on the wrong lane, a merged lane with a unit that has no trailer) go to the supervisor, not into a silent fix.

**M2. The loop prompt is a supervisor tick (replaces items 4 and 5 of Step 3).** The prompt points to the **lane map** in `.loop/plan.md` (lane, branch, `after:`, units with their Linear IDs, owned files, test set, reviewer yes or no, worktree path), the concurrency cap (`Max parallel agents`), the branch names and the plan's agent brief and rule block, which live there verbatim. Each iteration:

```
### Supervisor tick (every iteration)
1. Reconcile: the bookkeeper rebuilds the ledger (ledger.py) and compares it with the tracker.
2. Merge: every lane whose units are all done and which passes the lane gate (M3), one at a
   time (in a repo without staging, leave the PR ready for the user, M3); then the bookkeeper
   moves its issues to In Review with the PR link.
3. Advance: send each active lane's agent its next unit (M8).
4. Start: every lane whose `after:` lanes are merged (or whose integration point is met, see
   [Integration order](../../references/lanes.md#integration-order)) and whose Base is approved
   (a repo without staging needs its exception approved, [Repos without staging](../../references/lanes.md#repos-without-staging)),
   up to <cap> at once; create its worktree, start its agent.
5. Ask the user about everything blocked on them, grouped, at most one question per iteration.
   Unblocked lanes keep going.
6. Stop only when every lane is merged and the wave is closed (M9), or what remains is blocked
   on the user.
```

Batch the helper calls of a tick (bookkeeper, verifier, scouts) in one message: the prompt cache lives for minutes ([Caching](../../references/lanes.md#caching)).

**M3. The merge gate is per lane PR, and a script decides it.** The lane PR is opened by the supervisor against the base (`staging`, [Branch flow: staging first](../../references/lanes.md#branch-flow-staging-first)); its body carries the unit checklist with a `Part of <ISSUE-ID>` line per unit (`Closes` only in a repo without staging, [Tracking](../../references/lanes.md#tracking)), "contracts touched", the evidence and a "not verified" section. To gate it:

1. The supervisor merges the base into the lane head in the lane worktree (merge, never rebase or force-push, [Units inside a lane](../../references/lanes.md#units-inside-a-lane)) only right before the gate.
2. The verifier (Haiku, low) runs `git fetch origin`, then `python3 <skill base>/../../scripts/loop/gate_check.py --lane <lane branch> --owned-file .loop/lanes/<lane>-owned.json --cache-file .loop/cache/gate.json --repo-dir <lane's repo>` (add `--base origin/<Base>` when that repo's `Base:` is not `staging`), and reports it first. Exit 1 (behind the base, overlap with an open PR from other work, a change under `graphify-out/`) stops the merge: the supervisor does not merge and handles it as the script says ([Concurrency controls](../../references/lanes.md#concurrency-controls)). The overlap check runs even on a cache hit.
3. Only then the verifier runs the rest of the lane gate: the full suite on the base merged with the lane head, the lane's journey, and for an isolated lane its own test set or environment ([Gates](../../references/lanes.md#gates)). It returns pass or fail with the failing lines only.
4. A lane flagged risky (migration, auth, state semantics, money, an 8-point unit) also needs the reviewer (Opus, high) on its diff, commit by commit, with only the diff and the done-criteria. `MERGE` is required.
5. No unapplied production write: no migration, backfill, flag, secret or deploy the lane wrote may be applied by an agent; they sit in the BLOCKED block (M4).

Where the repo has a merge queue, merge through it; without one, merge one lane at a time and re-run the gate if the base moved since the last run. Merge only when the plan says the supervisor merges; otherwise leave the PR ready and list it. In a repo without staging the supervisor never merges: that PR is a production write ([Repos without staging](../../references/lanes.md#repos-without-staging)), so once the gate passes it stays ready and is listed for the user. Merging to `staging` is not releasing: the release PR (`staging` to `main`) is a production write in the register and needs the user's go-ahead.

**M4. Authorization from the production-write register.** The hard carve-outs of the prompt are the plan's production-write register: migrations, backfills, flags, secrets, deploys and any message sent on the user's behalf. Agents never apply them. They appear in the BLOCKED block every iteration, grouped, until the user answers. So does the no-staging warning: a repo without `staging`, or a change that can only be tested in production, stays in BLOCKED every iteration until the user approves the exception or answers ([Branch flow: staging first](../../references/lanes.md#branch-flow-staging-first), rule 6); the lanes of that repo do not start before. Add to the authorization: pushes only to the lane branches, merges only through the gate, no merge to `main`.

**M5. Failure and escalation.** Applied per unit inside the lane ([Failure handling](../../references/lanes.md#failure-handling)): two failed attempts, then one fresh lane agent on Sonnet at high effort with what was tried and why it failed, then BLOCKED with the diagnosis. Never move an implementer to Opus or Fable. A blocked unit blocks only its lane; the plan says whether the later units of that lane may continue, and the loop follows it. The agent never retries or works around a gate to unblock other units. A unit whose premise turned out false is closed with the evidence and not built. Two units that need the same file are a plan defect: stop launching the later one and report it.

**M6. Launch (replaces the interval rule of Step 4).** Self-paced `/loop` with no fixed interval: finished background agents wake the loop, and a 20 to 30 minute wake-up is only the fallback. The pre-launch summary adds: the models and effort per role (implementers per lane), the concurrency cap, the lanes and waves with their `after:` edges, the base of each repo and, for a repo without staging, whether its exception is approved (without it, its lanes do not start and the warning goes to BLOCKED, M4), the merge gate, the production-write register, and what is blocked on the user. Record every wake-up the run schedules in the checkpoint's resources (M7). A timer set inside a container dies with it; if the run must survive a restart, say so and offer a pending scheduled wake-up instead.

**M7. Checkpoint additions.** Besides the standard fields, the checkpoint has two more parts.

- **Lanes in flight:** a table with lane, branch, worktree, agent ID, current unit, units done by this agent, and PR.
- **Resources:** every resource the run started, in the exact format `scripts/loop/cleanup.py` parses: a section whose heading line is exactly `## Resources`, holding one fenced `json` block with an object (every key optional, an unknown key is an input error):

````markdown
## Resources
```json
{"agents":     [{"id": "<agent-id>", "note": "lane be-api implementer"}],
 "processes":  [{"pid": 4242, "cmd": "npm run dev", "started": "Mon Dec 14 10:00:00 2026"}],
 "worktrees":  [".loop/worktrees/be-api"],
 "wakeups":    [{"id": "<id>", "kind": "cron|trigger|wakeup"}],
 "test_data":  [{"description": "rows tagged loop-run-7", "command": "make seed-down"}],
 "working_files": [".loop/cache"],
 "hooks":      [{"path": "<abs repo>/.git/hooks/commit-msg", "template": "<abs plugin>/templates/commit-msg"}],
 "branches":   ["<owner>/<parent-id>-<lane>"]}
```
````

Each repo's resources go in the checkpoint block (the first repo) or in `.loop/resources-<repo>.json` (every other repo): the supervisor creates that file in the main repo's `.loop/`, with the same object, at that repo's setup, before its first lane starts ([Disposal](../../references/lanes.md#disposal)). `working_files` lists only `.loop/cache` while the plan is open, because `cleanup.py --apply` at a stop because everything is blocked would otherwise delete the lane maps, the owned-files lists, the handoff notes and the `resources-<repo>.json` files a later session resumes from; at plan close add those files one by one ([Disposal](../../references/lanes.md#disposal)). Add each entry the moment the run starts the thing, not at the next pause. For a process, record `cmd` and `started` when it starts: `ps -o args= -p <pid>` and `LC_ALL=C ps -o lstart= -p <pid>`; the script skips a pid whose command line or start time no longer matches. List every pid that matters, because only the listed pid gets SIGTERM, not its children. On resume, read `gh pr list` and the branches (through `ledger.py`) before launching anything, so a lane that already has a PR or commits is never started twice. Agent IDs do not survive a restart, a resume or a new session: every lane starts a fresh agent from its lane handoff note ([Context and sessions](../../references/lanes.md#context-and-sessions)), and the dead IDs leave the list.

**M8. Warm lane agents.** One `lane-implementer` per lane, started by the supervisor and continued with `SendMessage` for each next unit of that lane ([Warm agents](../../references/lanes.md#warm-agents)).

- **Setup (once per repo, before its first lane):** install the commit hook in that repo and record it, following [Units inside a lane](../../references/lanes.md#units-inside-a-lane): with `core.hooksPath` set, do not install (tell the user; the ledger's trailer check still applies); otherwise apply the hook rule of that section: no hook at the path, record the `hooks` entry (absolute path and template) in that repo's resources, then copy; an identical hook already listed in that repo's resources is the run's own leftover, so keep the entry and do not copy; an identical hook not listed was there before the run, so do not record it and do not copy; a different hook, do not overwrite it, stop and tell the user. On resume, if the entry is already listed, do not add a second one. Create that repo's `.loop/resources-<repo>.json` here too (not needed for the first repo, whose resources are the checkpoint block).
- **Start:** the supervisor creates the lane worktree (`git worktree add .loop/worktrees/<lane> -b <branch> origin/<Base>` run in the lane's repo, with `<Base>` that repo's `Base:` from the marker), then launches the agent with the Agent tool: `subagent_type` the plugin's `lane-implementer`, `model: "sonnet"`, `effort` per the marker's implementers entry (medium; high on the lanes it names, and for an 8-point unit or an isolated lane), `run_in_background: true`. The prompt is the **fixed brief prefix** (the plan's agent brief with the plan path, the lane rules path and the safety rules; it names no lane and no branch, and is byte-identical for every lane and every launch so the prompt cache hits), followed last by the variable tail, the brief's last line: lane name, branch, worktree path and the first unit. Record the agent ID and the worktree in the checkpoint's resources.
- **Next unit:** `SendMessage` to that agent ID with the short **rule block** re-injected every time (owned files, no production writes, the gate, the commit format `U<n>: <title>` with the `Unit: <ISSUE-ID>` trailer, merge never rebase), then the unit. The rule block wins over anything earlier in the conversation. Smallest unit first within what is ready.
- **Refresh:** after `Lane agent refresh` units (the marker's value, default 3) or when the agent reports a large context, the agent writes a lane handoff note to `.loop/lanes/<lane>.md`; the supervisor ends that agent, removes its ID from the resources, and starts a fresh one with the brief prefix plus the note. The old agent is not left running.
- **Retry:** see M5. A retry is a fresh agent, so it also gets the prefix and the note.
- Per-unit unit gate: the agent runs only the unit's affected tests; the verifier confirms. The full suite runs once per lane PR (M3).

**M9. Wave close and stop.** A wave is done only after these four, in this order ([Graphify refresh](../../references/lanes.md#graphify-refresh), [Waves](../../references/lanes.md#waves)):

1. Every lane of the wave is merged to `staging` and the user approved it there (acceptance is verified on the staging deployment, [Branch flow: staging first](../../references/lanes.md#branch-flow-staging-first)).
2. In a repo that uses graphify, the last refresh run is green and the graph PR (branch `chore/graphify-wave`) holds the final graph. In a repo without `graphify-out/graph.json` this step is a no-op.
3. The supervisor merges the graph PR through the normal gate, checking that its diff is limited to `graphify-out/` (`gh pr diff --name-only`).
4. The bookkeeper closes the wave's issues with their evidence, moving a Linear issue to Done only when the repo's Definition of Done is met.

Then the next wave starts with fresh lane branches, or the run stops. Every stop, including a stop because everything left is blocked, runs the disposal in "Pauses and compaction", section 7: after it, no agent, process, worktree or wake-up of the run is left.

## Pauses and compaction

A plan run in a loop lasts long enough to fill the conversation context. This section makes every pause a safe point to compact, so the plan, the progress and the loop's behavior survive `/compact`. It adds no pause or termination condition and changes none of the existing ones.

**What a skill cannot do.** `/compact` is a client command that only the user types. Neither this skill nor the loop can run it, through any tool or channel, and no instruction may claim otherwise. What the loop can do is keep its state outside the context and tell the user when compacting is safe.

**What counts as a pause.** Any point where the loop already stops working and waits: the end of each iteration, before the next wakeup fires, including an iteration that ends with items BLOCKED waiting on the user. The final stop (ACs verified or everything blocked) also writes a checkpoint, so a later session can see where it ended.

### 1. Progress lives outside the context

Two things already survive compaction and stay exactly as they are: the GitHub issues (In Progress when a phase starts, closed with evidence when it is verified) and the `/loop` prompt, which is re-sent on every wakeup with the authorization, the ACs, the slice → issue mapping and the agent per phase. Neither holds what happens inside a phase: the decisions taken and the exact next action. That goes into a checkpoint file:

- Path: `.loop/checkpoint.md` at the root of the main repo (`git rev-parse --show-toplevel`). If `git check-ignore .loop/checkpoint.md` says it is not ignored, add `.loop/` to the root `.gitignore`: it is working state and never goes into a commit or a PR.
- If the plan exists only in the conversation (pasted, not a plan-mode file or a file in a repo), copy it verbatim to `.loop/plan.md` before building the Step 3 prompt, without changing its format. Otherwise, after compaction there is no plan to read.
- Overwrite the checkpoint at every pause. It is the current state; the history lives in the issues and commits.

````markdown
# Loop checkpoint
- Written: <YYYY-MM-DD HH:MM TZ>
- Plan: <path to the plan file, or .loop/plan.md>
- Current step: Phase <N>, <title> (<owner/repo>#<issue>)
- State: in progress | closed
- Completed: Phase 1 (<owner/repo>#<N>), ...
- Blocked: <phase, diagnosis, what is expected from the user> | none

## Decisions
- <decision>: <why>

## Next exact action
<one concrete action (command, file, check), enough for a reader with no memory of this conversation>

## Links
- Issues: <owner/repo>#<N>, ...
- PRs: <owner/repo>#<N>, ...
- Plan document: <URL or path>

## Resources
```json
{}
```
````

The `## Resources` block lists what the run started, in the format `scripts/loop/cleanup.py` reads (full format and a multi-agent example in M7; a multi-repo plan splits it per repo, see Disposal below); `{}` means nothing is running. A multi-agent run also keeps its lanes in flight in the checkpoint (M7).

`State` is the state of the current phase: `closed` when its issue(s) are closed with evidence, `in progress` when the phase spans more than one iteration. Even then, the unit of work of the iteration that just ended is finished (order below).

### 2. Fixed order at every pause

1. Finish the work in progress: the iteration's item reaches a verified state, or it is marked BLOCKED with its diagnosis. Never pause halfway through an edit, a migration or any half-applied change.
2. Update the plan's progress the way this skill already does: move the issue to In Progress, or close it with the evidence. Same format, same markers.
3. Write the checkpoint (section 1), and the handoff note if it applies (section 3).
4. Only then tell the user "You can compact now", with the suggested text (section 5), as the last thing in the iteration's message.

If any of these steps fails (for example, the checkpoint cannot be written), say so and do not send the notice.

### 3. Handoff note re-injected after /compact

If the `daily-driver:handoff` skill is available in the session, use it to save the note that is re-injected after `/compact`, pointing to `.loop/checkpoint.md` and repeating its next exact action. Do not build another mechanism for that (extra hooks, extra files). The `handoff` skill in this plugin is not a replacement: it appends to `Handoff.md` for `/clear`, and nothing re-injects that file automatically.

If `daily-driver:handoff` is not available, the checkpoint from section 1 is the source. The Step 3 block in the `/loop` prompt is what makes the next iteration read it.

### 4. Resuming (at start or after compaction)

First thing in every iteration, before the issue verification from Step 3:

1. Read `.loop/checkpoint.md` and the plan it points to. If there is no checkpoint, this is the first iteration: continue normally.
2. Verify that the checkpoint's current step matches the plan and the real state: the phase exists in the plan, its issue state matches (`gh issue view`), and the branches, commits and PRs it names exist.
3. If they match, continue from "Next exact action".
4. If they do not match (phase missing from the plan, issue closed while the checkpoint says in progress or the other way around, missing commits), stop and ask the user, quoting both versions. Do not guess which one is right and do not touch code until the user answers; until then it is BLOCKED waiting on the user, under the loop's existing rules.

### 5. Suggested text for the user

Write it in the user's language:

- English: `/compact keep the plan, the current step, the decisions and the issue and PR IDs`
- Spanish: `/compact conserva el plan, el paso actual, las decisiones y los IDs de issues y PR`

### 6. Forbidden

- Relying on auto-compact. It can fire at any moment, mid-step and without notice; the checkpoint written at every pause is what protects the loop, whoever triggers the compaction.
- Keeping the progress only in the chat (a status message, a plan that was pasted but never saved to a file).
- Compacting, or telling the user it is safe to compact, with a step half done. If the user wants to compact mid-iteration, finish the step and write the checkpoint first.

### 7. Disposal at every stop

A run leaves nothing behind. This is [Disposal](../../references/lanes.md#disposal), run through `scripts/loop/cleanup.py`, which touches only what the checkpoint's `## Resources` block lists and does a dry run unless told otherwise. At every **stop** (final stop with the ACs verified, a stop because everything left is blocked on the user, or a stop the user asks for), after the checkpoint is written:

1. Dry run: `python3 <skill base>/../../scripts/loop/cleanup.py --checkpoint .loop/checkpoint.md --repo-dir <repo>` (add `--base origin/<Base>` when that repo's `Base:` is not `staging`). Read what it plans and the "supervisor must do" checklist. **A plan that spans repos runs one call per repo**, each with its own `--repo-dir` and `--base`, as `ledger.py` does in M1: the first repo reads the checkpoint's `## Resources` block; every other repo reads its own `.loop/resources-<repo>.json` (`--resources-file`, same object as the block; pass an absolute path, or one relative to where the command runs, not to `--repo-dir`), holding that repo's `worktrees`, `processes`, `hooks`, `branches` and `working_files`. The agents, wake-ups and test data of the whole run stay in the checkpoint block only, so the supervisor checklist prints once. A worktree or branch listed under the wrong repo is reported as not found there, never removed.
2. Apply: the same call or calls with `--apply`. It stops the listed processes whose command line and start time still match, removes the listed commit hook only when it is still byte-identical to its template (a different one is kept and reported), removes the listed linked worktrees (a worktree with uncommitted changes is refused: commit or discard on purpose, or `--force-worktrees` only when the work is already on the branch) and deletes listed untracked working files.
3. The supervisor does, with its own tools, what the script cannot: stop every listed background agent by ID (TaskStop or ending it), cancel every listed wake-up (a pending `ScheduleWakeup`, `CronDelete`, `delete_trigger`), and run each test-data teardown command the run recorded. A script cannot stop Claude agents or cancel wake-ups.
4. Merged branches: the script prints the lane and wave branches already merged into the base with the exact delete commands. Ask the user **once**, grouped, and delete them only on a yes. Unmerged branches are kept.
5. Run the dry run again. It must report nothing left. Update the resources block to what remains (kept branches). If the plan is closed (every AC verified), add the lane maps, the owned-files lists, the lane handoff notes and every `.loop/resources-<repo>.json` to the checkpoint's `working_files`, one entry per file, apply once more (after every repo's call has read its own file) and remove the checkpoint last; the commit hook of each repo is removed by that repo's apply at every stop, so the user's normal commits are never gated after a stop; on resume, setup (M8) installs it again; if anything is blocked, keep the checkpoint and those files, and `working_files` stays at `.loop/cache`.

Mid-run, when a lane merges, clean that lane at once by passing `--resources-file` (and that lane's `--repo-dir` and `--base`) with only that lane's worktree, processes and agent, so a lane still in flight keeps its worktree and warm agent. Lane agents and processes are also stopped after each gate and at every lane refresh, as M3 and M8 say.

## Failure modes to avoid

- Reusing a prior run's authorization wording instead of re-analyzing this plan.
- Calling the Agent tool without an explicit `model` and `effort`, running any subagent on Fable, running an implementer on Haiku, or moving an implementer to a stronger model after it fails (a retry raises effort, never the model). Implementers are Sonnet, reviewers are Opus, helpers are Haiku.
- Padding a blockers section when the plan has zero hard-blocked steps. The builder's rule applies: say "full autonomy" and move on.
- Launching a loop whose prompt has no termination condition. ACs are mandatory in the adapted prompt; a loop that can't tell when it's done never stops.
- Delivering the prompt as text and stopping. That's `loop-instructions-builder`'s job, not this skill's. This skill ends with /loop running (or a surfaced total blocker).
- Creating a duplicate issue for a slice that already has one. Always search (`gh issue list --search`) before creating.
- Creating a secondary-repo issue without cross-referencing it back to the main-repo issue (or vice versa). An orphaned issue that doesn't say which slice or plan it belongs to defeats the point of tracking.
- Treating issue creation as optional or "nice to have if there's time". Every slice needs its issue(s) before the loop launches, not retrofitted after the fact once code is already moving.
- Launching the loop without embedding the slice → issue mapping in its prompt. Without it, no iteration has anything concrete to verify against.
- Writing that the skill or the loop runs `/compact`. Only the user can.
- Telling the user it is safe to compact before the checkpoint is written, or with a step half done.
- Launching the loop without the checkpoint-and-resume block, or resuming after a compaction from memory instead of from the checkpoint.
- Treating a plan as multi-agent without the marker or the owned-files analysis, or treating a marked multi-agent plan as normal and running its units one by one.
- In a multi-agent run: starting a lane before its `after:` lanes are merged, letting two agents own the same file, merging without the gate or against a `gate_check.py` exit 1, letting an agent apply a migration, backfill or flag, opening a PR or a branch per unit, rebasing or force-pushing a lane, or taking the ledger from memory instead of from `ledger.py` and the tracker.
- Starting a fresh agent for every unit of a lane instead of continuing the warm one, changing the brief prefix between launches, or sending a unit without the rule block.
- Putting the lane map or the unit tables in the `/loop` prompt instead of in `.loop/plan.md`.
- Closing a wave out of order (graph PR before the lanes are approved, issues closed before the graph PR is merged).
- Stopping without running `cleanup.py`, forgetting the supervisor-only items (agents, wake-ups, test data), or leaving a started process, worktree or agent off the checkpoint's resources.
