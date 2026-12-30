# Multi-agent plans

What changes in [loop-from-plan](../SKILL.md) for a plan with lanes.

The normal flow delegates one phase at a time. A multi-agent plan has a **supervisor** (the main session in the loop) and **lanes**: each lane is one branch, one PR and one warm implementer agent that works its units in order, while lanes without an `after:` edge between them run at the same time ([Lane kinds](../../../references/lanes.md#lane-kinds)). These are the only changes; the builder analysis (Step 1, delta only), the termination-by-ACs rule, the no-progress guard and the checkpoint stay as written. The rules themselves are in [references/lanes.md](../../../references/lanes.md); the items below say how this loop applies them.

**M1. The ledger is rebuilt by script (replaces Step 2).** First run `gh auth status`; if it fails, tell the user and stop before creating anything or launching the loop. The tracking unit is the lane: create a GitHub issue per lane only when the repo requires one, and none per unit ([Tracking](../../../references/lanes.md#tracking)). Read the plan from the tracker the marker names: the Linear parent issue and its plan document, and the GitHub tracking issue. `plan-multi-agent` already created the Linear sub-issues per unit and the tracking issue: reuse them and create only what is missing, searching before creating anything. State is **never** taken from memory and never computed by hand. Every iteration the bookkeeper (Haiku, low effort) runs `git fetch origin` and then `python3 <skill base>/../../scripts/loop/ledger.py status --lanes .loop/lanes.json --repo-dir <repo>`, once per repo of the plan, each with its own base (add `--base origin/<Base>` when that repo's `Base:` is not `staging`), and compares the results with the tracker. `.loop/lanes.json` is the lane map as the script reads it (`{"<lane>": {"branch": "<owner>/<parent-id>-<lane>", "units": ["<ISSUE-ID>", ...]}}`, units in plan order), written once at launch from the plan; a multi-repo plan writes one map per repo, `.loop/lanes-<repo>.json`. At the same launch the supervisor writes `.loop/lanes/<lane>-owned.json` for every lane, a JSON list of the repo-relative paths its units own, taken from the plan ([Owned files](../../../references/lanes.md#scripts-that-enforce-the-rules)); `gate_check.py` reads it in M3. A unit is done when its `Unit:` trailer is on the lane branch (or, after a merge, in the PR's history); a lane is done when its PR is merged; the script reads only the trailer, not the gate evidence, so the bookkeeper also ticks the lane PR's checklist and checks that every done unit has its evidence ([Tracking](../../../references/lanes.md#tracking)). Tracking is the bookkeeper's job: when a lane merges, it moves each unit's Linear sub-issue on with the PR link: with a deployed staging to In Review, closing it only at wave close (M9) with the evidence; with none to Done if the unit's gate passed ([Tracking](../../../references/lanes.md#tracking)); it reads every change back and never reports a state it did not read back. Warnings from the script (a trailer on the wrong lane, a merged lane with a unit that has no trailer) go to the supervisor, not into a silent fix.

**M2. The loop prompt is a supervisor tick (replaces items 4 and 5 of Step 3).** The prompt points to the **lane map** in `.loop/plan.md` (lane, branch, `after:`, units with their Linear IDs, owned files, test set, reviewer yes or no, worktree path), the concurrency cap (`Max parallel agents`), the branch names and the plan's agent brief and rule block, which live there verbatim. Each iteration:

```
### Supervisor tick (every iteration)
1. Reconcile: the bookkeeper rebuilds the ledger (ledger.py) and compares it with the tracker.
2. Merge: every lane whose units are all done and which passes the lane gate (M3), one at a
   time (in a repo without staging, leave the PR ready for the user, M3); then the bookkeeper
   moves its issues to In Review, or Done with no deployed staging (M1), with the PR link.
3. Advance: send each active lane's agent its next unit (M8).
4. Start: every lane whose `after:` lanes are merged (or whose integration point is met, see
   [Integration order](../../../references/lanes.md#integration-order)) and whose Base is approved
   (a repo without staging needs its exception approved, [Repos without staging](../../../references/lanes.md#repos-without-staging)),
   up to <cap> at once; create its worktree, start its agent.
5. Ask the user about everything blocked on them, grouped, at most one question per iteration.
   Unblocked lanes keep going.
6. Stop only when every lane is merged and the wave is closed (M9), or what remains is blocked
   on the user.
```

Batch the helper calls of a tick (bookkeeper, verifier, scouts) in one message: the prompt cache lives for minutes ([Caching](../../../references/lanes.md#caching)).

**M3. The merge gate is per lane PR, and a script decides it.** The lane PR is opened by the supervisor against the base (`staging`, [Branch flow: staging first](../../../references/lanes.md#branch-flow-staging-first)); its body carries a `Part of <parent>` line (so does every follow-up PR), the unit checklist with each unit's `Part of` or `Closes` line ([Tracking](../../../references/lanes.md#tracking)), "contracts touched", the evidence and a "not verified" section. To gate it:

1. The supervisor merges the base into the lane head in the lane worktree (merge, never rebase or force-push, [Units inside a lane](../../../references/lanes.md#units-inside-a-lane)) only right before the gate.
2. The verifier (Haiku, low) runs `git fetch origin`, then `python3 <skill base>/../../scripts/loop/gate_check.py --lane <lane branch> --owned-file .loop/lanes/<lane>-owned.json --parent <parent-id> --cache-file .loop/cache/gate.json --repo-dir <lane's repo>` (add `--base origin/<Base>` when that repo's `Base:` is not `staging`; `--no-parent` instead of `--parent` for a plan with no parent issue), and reports it first. Exit 1 (behind the base, overlap with an open PR from other work, a PR body without `Part of <parent>` or closing it, a change under `graphify-out/`) stops the merge: the supervisor does not merge and handles it as the script says ([Concurrency controls](../../../references/lanes.md#concurrency-controls)). The overlap and parent-link checks run even on a cache hit.
3. Only then the verifier runs the rest of the lane gate: the full suite on the base merged with the lane head, the lane's journey, and for an isolated lane its own test set or environment ([Gates](../../../references/lanes.md#gates)). It returns pass or fail with the failing lines only.
4. A lane flagged risky (migration, auth, state semantics, money, an 8-point unit) also needs the reviewer (Opus, high) on its diff, commit by commit, with only the diff and the done-criteria. `MERGE` is required.
5. No unapplied production write: no migration, backfill, flag, secret or deploy the lane wrote may be applied by an agent; they sit in the BLOCKED block (M4).

Where the repo has a merge queue, merge through it; without one, merge one lane at a time and re-run the gate if the base moved since the last run. Merge only when the plan says the supervisor merges; otherwise leave the PR ready and list it. In a repo without staging the supervisor never merges: that PR is a production write ([Repos without staging](../../../references/lanes.md#repos-without-staging)), so once the gate passes it stays ready and is listed for the user. Merging to `staging` is not releasing: the release PR (`staging` to `main`) is a production write in the register and needs the user's go-ahead.

**M4. Authorization from the production-write register.** The hard carve-outs of the prompt are the plan's production-write register: migrations, backfills, flags, secrets, deploys and any message sent on the user's behalf. Agents never apply them. They appear in the BLOCKED block every iteration, grouped, until the user answers. So does the no-staging warning: a repo without `staging`, or a change that can only be tested in production, stays in BLOCKED every iteration until the user approves the exception or answers ([Branch flow: staging first](../../../references/lanes.md#branch-flow-staging-first), rule 6); the lanes of that repo do not start before. Rule 6 also says when an approved `Staging deploy: no` plan already answers the testing question; it never approves a production write. Add to the authorization: pushes only to the lane branches, merges only through the gate, no merge to `main`.

**M5. Failure and escalation.** Applied per unit inside the lane ([Failure handling](../../../references/lanes.md#failure-handling)): two failed attempts, then one fresh lane agent on Sonnet at high effort with what was tried and why it failed, then BLOCKED with the diagnosis. Never move an implementer to Opus or Fable. A blocked unit blocks only its lane; the plan says whether the later units of that lane may continue, and the loop follows it. The agent never retries or works around a gate to unblock other units. A unit whose premise turned out false is closed with the evidence and not built. Two units that need the same file are a plan defect: stop launching the later one and report it.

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

Each repo's resources go in the checkpoint block (the first repo) or in `.loop/resources-<repo>.json` (every other repo): the supervisor creates that file in the main repo's `.loop/`, with the same object, at that repo's setup, before its first lane starts ([Disposal](../../../references/lanes.md#disposal)). `working_files` lists only `.loop/cache` while the plan is open, because `cleanup.py --apply` at a stop because everything is blocked would otherwise delete the lane maps, the owned-files lists, the handoff notes and the `resources-<repo>.json` files a later session resumes from; at plan close add those files one by one ([Disposal](../../../references/lanes.md#disposal)). Add each entry the moment the run starts the thing, not at the next pause. For a process, record `cmd` and `started` when it starts: `ps -o args= -p <pid>` and `LC_ALL=C ps -o lstart= -p <pid>`; the script skips a pid whose command line or start time no longer matches. List every pid that matters, because only the listed pid gets SIGTERM, not its children. On resume, read `gh pr list` and the branches (through `ledger.py`) before launching anything, so a lane that already has a PR or commits is never started twice. Agent IDs do not survive a restart, a resume or a new session: every lane starts a fresh agent from its lane handoff note ([Context and sessions](../../../references/lanes.md#context-and-sessions)), and the dead IDs leave the list.

**M8. Warm lane agents.** One `lane-implementer` per lane, started by the supervisor and continued with `SendMessage` for each next unit of that lane ([Warm agents](../../../references/lanes.md#warm-agents)).

- **Setup (once per repo, before its first lane):** install the commit hook in that repo and record it, following [Units inside a lane](../../../references/lanes.md#units-inside-a-lane): with `core.hooksPath` set, do not install (tell the user; the ledger's trailer check still applies); otherwise apply the hook rule of that section: no hook at the path, record the `hooks` entry (absolute path and template) in that repo's resources, then copy; an identical hook already listed in that repo's resources is the run's own leftover, so keep the entry and do not copy; an identical hook not listed was there before the run, so do not record it and do not copy; a different hook, do not overwrite it, stop and tell the user. On resume, if the entry is already listed, do not add a second one. Create that repo's `.loop/resources-<repo>.json` here too (not needed for the first repo, whose resources are the checkpoint block).
- **Start:** the supervisor creates the lane worktree (`git worktree add .loop/worktrees/<lane> -b <branch> origin/<Base>` run in the lane's repo, with `<Base>` that repo's `Base:` from the marker), then launches the agent with the Agent tool: `subagent_type` the plugin's `lane-implementer`, `model: "sonnet"`, `effort` per the marker's implementers entry (medium; high on the lanes it names, and for an 8-point unit or an isolated lane), `run_in_background: true`. The prompt is the **fixed brief prefix** (the plan's agent brief with the plan path, the lane rules path and the safety rules; it names no lane and no branch, and is byte-identical for every lane and every launch so the prompt cache hits), followed last by the variable tail, the brief's last line: lane name, branch, worktree path and the first unit. Record the agent ID and the worktree in the checkpoint's resources.
- **Next unit:** `SendMessage` to that agent ID with the short **rule block** re-injected every time (owned files, no production writes, the gate, the commit format `U<n>: <title>` with the `Unit: <ISSUE-ID>` trailer, merge never rebase), then the unit. The rule block wins over anything earlier in the conversation. Smallest unit first within what is ready.
- **Refresh:** after `Lane agent refresh` units (the marker's value, default 3) or when the agent reports a large context, the agent writes a lane handoff note to `.loop/lanes/<lane>.md`; the supervisor ends that agent, removes its ID from the resources, and starts a fresh one with the brief prefix plus the note. The old agent is not left running.
- **Retry:** see M5. A retry is a fresh agent, so it also gets the prefix and the note.
- Per-unit unit gate: the agent runs only the unit's affected tests; the verifier confirms. The full suite runs once per lane PR (M3).

**M9. Wave close and stop.** A wave is done only after these four, in this order ([Graphify refresh](../../../references/lanes.md#graphify-refresh), [Waves](../../../references/lanes.md#waves)):

1. Every lane of the wave is merged to `staging` and the user approved it there (acceptance is verified on the staging deployment, [Branch flow: staging first](../../../references/lanes.md#branch-flow-staging-first)). With no deployed staging: every lane is merged into the base branch and its gate passed ([Tracking](../../../references/lanes.md#tracking)).
2. In a repo that uses graphify, the last refresh run is green and the graph PR (branch `chore/graphify-wave`) holds the final graph. In a repo without `graphify-out/graph.json` this step is a no-op.
3. The supervisor merges the graph PR through the normal gate, checking that its diff is limited to `graphify-out/` (`gh pr diff --name-only`).
4. The bookkeeper closes the wave's issues that are still open with their evidence, moving a Linear issue to Done only when the repo's Definition of Done is met; with no deployed staging, a unit whose PR said `Part of` stays open until what is missing is done.

Then the next wave starts with fresh lane branches, or the run stops. Every stop, including a stop because everything left is blocked, runs [disposal.md](disposal.md): after it, no agent, process, worktree or wake-up of the run is left.

## Failure modes to avoid

- In a multi-agent run: starting a lane before its `after:` lanes are merged, letting two agents own the same file, merging without the gate or against a `gate_check.py` exit 1, letting an agent apply a migration, backfill or flag, opening a PR or a branch per unit, rebasing or force-pushing a lane, or taking the ledger from memory instead of from `ledger.py` and the tracker.
- Starting a fresh agent for every unit of a lane instead of continuing the warm one, changing the brief prefix between launches, or sending a unit without the rule block.
- Putting the lane map or the unit tables in the `/loop` prompt instead of in `.loop/plan.md`.
- Closing a wave out of order: the graph PR before the lanes are approved (with no deployed staging, before they are merged and gated); with a deployed staging, issues closed before the graph PR is merged.
