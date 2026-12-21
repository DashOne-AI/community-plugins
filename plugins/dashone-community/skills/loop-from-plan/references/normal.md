# Normal plans

Steps 2 and 3 (items 4 and 5) of [loop-from-plan](../SKILL.md) for a plan that runs one phase at a time. A multi-agent plan uses [multi-agent.md](multi-agent.md) instead.

## Step 2: Ensure one GitHub issue per plan phase/slice

Each phase or slice in the plan is a unit of work with its own issue. **For a plan with lanes the tracking unit is the lane, not the slice:** reuse the Linear parent issue and the Linear sub-issue per unit that `plan-multi-agent` created, create a GitHub issue per lane only when the repo requires one, and create none per unit (see [Tracking](../../../references/lanes.md#tracking)). The slice-by-slice steps below apply to normal plans; read "slice" as "lane" where a plan has lanes. This is what makes progress visible per-slice (to the user, to a GitHub Project board, to a future session) instead of one opaque "implement the plan" blob. Do this once, right after Step 1's blocker analysis, before building the loop prompt.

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

Do not move anything to "In Progress" yet in this step. That happens when work actually starts on a slice, which is the loop's job per-iteration (Step 3), per the standing "mark In Progress when starting" rule, not this one-time setup step.

## Step 3, items 4 and 5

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

## Failure modes to avoid

- Creating a duplicate issue for a slice that already has one. Always search (`gh issue list --search`) before creating.
- Creating a secondary-repo issue without cross-referencing it back to the main-repo issue (or vice versa). An orphaned issue that doesn't say which slice or plan it belongs to defeats the point of tracking.
- Treating issue creation as optional or "nice to have if there's time". Every slice needs its issue(s) before the loop launches, not retrofitted after the fact once code is already moving.
- Launching the loop without embedding the slice → issue mapping in its prompt. Without it, no iteration has anything concrete to verify against.
