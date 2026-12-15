---
name: loop-from-plan
description: Takes an approved plan and launches its autonomous execution in one move. It builds the tailored execution-authorization prompt (via loop-instructions-builder's analysis), ensures every phase/slice has a matching GitHub issue (cross-repo issues with cross-reference when a slice touches more than one repo), and immediately starts /loop with that prompt, using the plan's acceptance criteria as the loop's termination condition. It first classifies the plan as normal (sequential, one agent per phase) or multi-agent (units with dependencies run by several agents in parallel under a supervisor, as written by plan-multi-agent) and launches the matching loop. Works with requests in Spanish or English. Use when the user wants to go from "plan approved" straight to "running in a loop" without manually copy-pasting the generated prompt into /loop, or without manually creating tracking issues first. Trigger on requests like "ejecuta este plan en loop", "arranca el loop con este plan", "corre el plan de forma autónoma hasta que se cumplan los ACs", "/loop-from-plan", or the English equivalents. Every implementer subagent runs on Sonnet and every reviewer (including adversarial review) on Opus, set explicitly on each call; it never uses or escalates to Fable. Takes an optional interval for /loop (e.g. "10m"); omitted means self-paced.
---

# Loop From Plan

## What this is

`loop-instructions-builder` produces an execution-authorization prompt and stops, and the user then pastes it into `/loop` by hand. This skill removes that manual hop: same analysis, same prompt quality, but the output is **fed directly into `/loop`** and execution starts immediately. It also guarantees the plan is tracked as GitHub issues before any code gets touched (one issue per phase/slice, cross-repo issues cross-referenced when a slice spans more than one repo), and wires per-iteration issue verification into the loop prompt itself.

Pipeline: find plan → analyze blockers → ensure one GitHub issue per phase/slice (cross-repo if a slice touches more than one repo) → build prompt → adapt for loop execution (embeds issue-verification instructions) → invoke `/loop`.

Before all of that, Step 0 classifies the plan as **normal** or **multi-agent**. Everything below describes the normal plan; the section "Multi-agent plans" lists exactly what changes for the other one.

## Step 0: Normal plan or multi-agent plan

Classify the plan before anything else. A plan written by `plan-multi-agent` says it in its marker: `Execution mode: normal` or `Execution mode: multi-agent`, followed by its tracker. The marker wins. Without a marker, it is **multi-agent** only when one of these is true:

1. Its first lines contain `Execution mode: multi-agent` together with a tracking issue (a marker written by hand).
2. It names a tracking issue as the ledger and its units have `depends_on` and owned files.
3. The user asks for it explicitly ("multi-agent", "several agents in parallel", "varios agentes en paralelo").

Anything else is **normal**. For a normal plan written by `plan-multi-agent`, Step 2 reuses the Linear and GitHub issues it created instead of creating new ones. If a plan has independent-looking phases but none of the three signals, stay normal and say in the pre-launch summary that it could run in parallel once it is planned with `plan-multi-agent`. Never infer parallelism silently: without owned-files analysis, parallel agents collide on the same files.

For a normal plan, continue with Step 1 unchanged. For a multi-agent plan, follow Steps 1 to 4 with the changes in "Multi-agent plans" below.

## Model per agent (fixed, every plan, every call)

Which model a subagent runs on is decided here, not by the plan, not by the agent definitions on the machine, and not by how many times a step failed.

| Role | Model | Agent tool argument |
|---|---|---|
| Implementer: any subagent that edits files, writes tests or runs the gate, including a plan with a single agent and every retry | Sonnet | `model: "sonnet"` |
| Reviewer: the separate reviewer of a unit or phase, and any adversarial review | Opus | `model: "opus"` |

- Pass `model` explicitly on **every** Agent tool call. It overrides the `model:` in the agent's own definition, so an agent defined on another model (for example one pinned to Fable) still runs on the model in this table. Never rely on the default.
- Never use Fable for a subagent, and never move an implementer to a stronger model because it failed. Failure handling is a fresh Sonnet retry, then BLOCKED (Step 3 item 5, M5).
- A reviewer receives only the diff and the done-criteria, never the implementer's reasoning.
- If the plan names another model for an implementer or a reviewer (for example in the units table of `plan-multi-agent`), this table wins; say so in the pre-launch summary.
- The main session (the orchestrator or supervisor) is not a subagent: this table does not change its model.

## Step 1: Load the builder and run its analysis

Invoke the `loop-instructions-builder` skill (Skill tool) and follow its Steps 1 to 3 **fully and freshly**:

1. Find the real plan (active plan-mode file, pasted plan, or ask; a one-liner is not enough).
2. Check every step against Claude Code's hard limits (hard-blocked / needs-specific-ask / regular). Do not skip this or do it from memory. The entire value is re-deriving what's blocked for *this* plan.
3. Write the authorization prompt with the builder's fixed shape (authorized list, hard-blocked carve-out if any, sequencing constraints if real, stop-and-flag block, testing-rigor instruction, anti-blanket clause, closing summary request).

Do NOT execute the builder's Step 4 (deliver as copy-paste block). This skill replaces delivery with execution.

## Step 2: Ensure one GitHub issue per plan phase/slice

Each phase or slice in the plan is a unit of work with its own issue. This is what makes progress visible per-slice (to the user, to a GitHub Project board, to a future session) instead of one opaque "implement the plan" blob. Do this once, right after Step 1's blocker analysis, before building the loop prompt.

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

The builder's prompt is written as a one-shot authorization. A /loop prompt re-fires every iteration, so add these adaptations on top of the builder output:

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

4. **Issue-per-phase verification.** Embed Step 2's slice → issue mapping directly, and require every iteration to check against it before touching code:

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

5. **Agent per step.** The main session orchestrates; each phase/slice is delegated to a subagent (Agent tool) with the model from "Model per agent": implementers on Sonnet, reviewers on Opus, always passed explicitly. Pick the `subagent_type` your setup defines for bounded implementation work (for example `implementer`), or `general-purpose` if it defines none; the model stays Sonnet either way. Mark a phase for review when it is risky (state semantics, auth, migrations, anything the plan flags). Embed the mapping in the prompt:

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

Keep everything else from the builder's prompt verbatim (carve-outs, sequencing, anti-blanket clause). Language: the template blocks above are written in English. If the plan or conversation is in another language, translate the blocks into that language before embedding them in the prompt.


## Step 4: Launch /loop

Invoke the `loop` skill (Skill tool) with args = `[interval] <adapted prompt>`:

- If the user passed an interval to this skill (e.g. `/loop-from-plan 10m`), prepend it.
- Otherwise omit the interval. Self-paced dynamic mode is the default and correct for plan execution (pace matches the work, not a timer).

Before launching, show the user, **outside** any code block, a summary covering: what's authorized, what's carved out as theirs (if anything), the issues created or reused per phase (`repo#number` list, flagging any cross-repo pairs), the models ("implementers Sonnet, reviewers Opus", noting any plan model this overrides), and the ACs that will stop the loop. Then launch immediately; do not ask for confirmation (the user invoked this skill precisely to skip that hop). Exception: if Step 1's analysis found a hard-blocked step that the ENTIRE plan depends on, or Step 2 could not get a usable main repo (`gh` unauthenticated, target not a git repo), don't start the loop. Surface the blocker first and stop.

## Multi-agent plans

The normal flow delegates one phase at a time. A multi-agent plan has a **supervisor** (the main session in the loop) and **units** that several agents implement at the same time. These are the only changes; the builder analysis (Step 1), the termination-by-ACs rule, the no-progress guard and the checkpoint stay as written.

**M1. The ledger is the plan's tracker (replaces Step 2).** Read the plan from the tracker the marker names: the Linear parent issue and its plan document, and the GitHub tracking issue. `plan-multi-agent` already created one Linear sub-issue and one GitHub issue per unit, cross-linked: reuse them, and only create what is missing, searching first as in Step 2. The state of every unit is **rebuilt on every iteration** from the GitHub issues and their PRs, never from memory: merged PR = done, open PR = in review, issue with no PR = todo, waiting on the user = blocked. When a unit is merged, close its GitHub issue with the evidence and move its Linear sub-issue to Done with a link to the PR.

**M2. The loop prompt is a supervisor tick (replaces items 4 and 5 of Step 3).** Embed the plan's units table (unit → issue, `depends_on`, owned files, reviewer yes/no) with the model column fixed by "Model per agent" (implementer `sonnet`, reviewer `opus`, whatever the plan wrote), the concurrency cap, the branch naming (`<session branch>-<unit>`) and the agent brief verbatim from the plan. Each iteration:

```
### Supervisor tick (every iteration)
1. Reconcile: rebuild the ledger from the tracker and from the agents that finished.
2. Merge: every unit in review that passes the merge gate below; then close its issue
   with the evidence and link the PR. If a PR conflicts, merge the default branch into its
   head (no rebase, no force-push) and run the tests again first.
3. Launch: units whose dependencies are done, up to <cap> at once, each as a background
   agent with model: "sonnet", isolation: "worktree" and the plan's agent brief. Smallest unit first.
4. Ask the user about everything blocked on them, grouped, at most one question per
   iteration. Unblocked units keep going.
5. Stop only when every unit is done, or what remains is blocked on the user.
```

**M3. The merge gate is the plan's, copied literally.** Typically: the full suite green on the default branch merged with the PR head, the unit's replay or journey cases pass, the PR has its evidence and "not verified" sections, no unapplied migration, backfill or flag, and no conflict. Units the plan flags for review also need a separate reviewer agent on Opus (`model: "opus"`) that receives only the diff and the done-criteria. Only merge when the plan says the supervisor merges; otherwise leave the PRs ready and list them.

**M4. Authorization from the production-write register.** The hard carve-outs of the prompt are the plan's production-write register: migrations, backfills, flags, secrets, deploys and any message sent on the user's behalf. Agents never apply them. They appear in the BLOCKED block every iteration, grouped, until the user answers. Add to the authorization: pushes only to the unit branches, merges only through the gate.

**M5. Failure and escalation.** Per unit: two failed attempts, then one fresh agent, still on Sonnet, with what was tried and why it failed, then BLOCKED with the diagnosis. Never move an implementer to Opus or Fable. A unit whose premise turned out false is closed with the evidence and not built. Two units that need the same file are a plan defect: stop launching the later one and report it.

**M6. Launch (replaces the interval rule of Step 4).** Self-paced `/loop` with no fixed interval: finished background agents wake the loop, and a 20 to 30 minute wake-up is only the fallback. The pre-launch summary adds: the models (implementers Sonnet, reviewers Opus), the concurrency cap, the units and waves, the merge gate, the production-write register, and what is blocked on the user. A timer set inside a container dies with it; if the run must survive a restart, say so and offer a pending scheduled wake-up instead.

**M7. Checkpoint additions.** Besides the standard fields, the checkpoint lists the units in flight (unit, agent, branch, PR). On resume, check `gh pr list` and the branches before launching anything, so a unit that already has an agent or a PR is never launched twice. The ledger itself is still rebuilt from the tracker.

## Pauses and compaction

A plan run in a loop lasts long enough to fill the conversation context. This section makes every pause a safe point to compact, so the plan, the progress and the loop's behavior survive `/compact`. It adds no pause or termination condition and changes none of the existing ones.

**What a skill cannot do.** `/compact` is a client command that only the user types. Neither this skill nor the loop can run it, through any tool or channel, and no instruction may claim otherwise. What the loop can do is keep its state outside the context and tell the user when compacting is safe.

**What counts as a pause.** Any point where the loop already stops working and waits: the end of each iteration, before the next wakeup fires, including an iteration that ends with items BLOCKED waiting on the user. The final stop (ACs verified or everything blocked) also writes a checkpoint, so a later session can see where it ended.

### 1. Progress lives outside the context

Two things already survive compaction and stay exactly as they are: the GitHub issues (In Progress when a phase starts, closed with evidence when it is verified) and the `/loop` prompt, which is re-sent on every wakeup with the authorization, the ACs, the slice → issue mapping and the agent per phase. Neither holds what happens inside a phase: the decisions taken and the exact next action. That goes into a checkpoint file:

- Path: `.loop/checkpoint.md` at the root of the main repo (`git rev-parse --show-toplevel`). If `git check-ignore .loop/checkpoint.md` says it is not ignored, add `.loop/` to the root `.gitignore`: it is working state and never goes into a commit or a PR.
- If the plan exists only in the conversation (pasted, not a plan-mode file or a file in a repo), copy it verbatim to `.loop/plan.md` before building the Step 3 prompt, without changing its format. Otherwise, after compaction there is no plan to read.
- Overwrite the checkpoint at every pause. It is the current state; the history lives in the issues and commits.

```markdown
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
```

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

## Failure modes to avoid

- Reusing a prior run's authorization wording instead of re-analyzing this plan.
- Calling the Agent tool without an explicit `model`, running any subagent on Fable, or moving an implementer to a stronger model after it fails. Implementers are Sonnet, reviewers are Opus.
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
- In a multi-agent run: launching a unit before its dependencies are done, letting two agents own the same file, merging without the gate, letting an agent apply a migration, backfill or flag, or taking the ledger from memory instead of from the tracker.
