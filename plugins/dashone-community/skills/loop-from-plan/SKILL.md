---
name: loop-from-plan
description: Takes an approved plan and launches its autonomous execution in one move. Builds the execution-authorization prompt (via loop-instructions-builder), makes sure every phase or slice has a GitHub issue (cross-referenced when a slice spans repos), classifies the plan as normal (sequential) or multi-agent (parallel units under a supervisor, from plan-multi-agent), and starts the matching /loop with the plan's acceptance criteria as the stop condition. Implementers run on Sonnet and reviewers on Opus, set on each call; it never uses Fable. Takes an optional /loop interval (e.g. "10m"); omitted means self-paced. Works in Spanish or English. Use to go from "plan approved" to "running in a loop", e.g. "ejecuta este plan en loop", "arranca el loop con este plan", "corre el plan hasta que se cumplan los ACs", "run this plan in a loop", "/loop-from-plan".
---

# Loop From Plan

## What this is

`loop-instructions-builder` produces an execution-authorization prompt and stops, and the user then pastes it into `/loop` by hand. This skill removes that manual hop: same analysis, same prompt quality, but the output is **fed directly into `/loop`** and execution starts immediately. It also makes sure the plan is tracked before any code gets touched.

Pipeline: find plan → classify it (Step 0) → analyze blockers (Step 1) → set up tracking (Step 2) → build and adapt the prompt (Step 3) → invoke `/loop` (Step 4).

This file is only the entry point, because everything here is injected again each time the skill is invoked and after every compaction. The rest is in files, read when their step comes:

| File | Read it | Holds |
|---|---|---|
| [references/normal.md](references/normal.md) | Normal plan only, at Step 2 | Issues per phase, agent per phase |
| [references/multi-agent.md](references/multi-agent.md) | Multi-agent plan only, at Step 2, and again after a compaction | M1 to M9: ledger, tick, gate, lanes, wave close |
| [references/launch.md](references/launch.md) | Every plan, at Step 3 | Prompt adaptations shared by both modes |
| [references/checkpoint.md](references/checkpoint.md) | Every plan, before writing the first checkpoint | Checkpoint format, pauses, resuming |
| [references/disposal.md](references/disposal.md) | At every stop, and when a lane merges | Cleaning up what the run started |

**Read only what the step needs.**

- Read one mode file, never both.
- If this skill is already loaded in the conversation, do not call it again. If the user typed the command a second time, continue from the step you were on; do not re-read files that are still in context.
- The rules both skills share (lanes, routing, warm agents, disposal, concurrency, graphify) live in [references/lanes.md](../../references/lanes.md), a long file. Do not print it whole: when a step links to one of its headings, read that section only:

  ```bash
  awk -v h="## <Heading>" '$0==h{p=1;print;next} /^## /{p=0} p' "<skill base>/../../references/lanes.md"
  ```

Scripts are called as `<skill base>/../../scripts/loop/<x>.py`, with the skill's base directory as given when it loads.

## Step 0: Normal plan or multi-agent plan

Classify the plan before anything else. A plan written by `plan-multi-agent` says it in its marker: `Execution mode: normal` or `Execution mode: multi-agent`, followed by its tracker. The marker wins. Without a marker, it is **multi-agent** only when one of these is true:

1. Its first lines contain `Execution mode: multi-agent` together with a tracking issue (a marker written by hand).
2. It names a tracking issue as the ledger and its units have `depends_on` and owned files.
3. The user asks for it explicitly ("multi-agent", "several agents in parallel", "varios agentes en paralelo").

The marker of a lane plan also carries `Base:`, `Lanes:`, `Waves:`, `Previews:`, `Staging deploy:`, `Models:`, `Effort:` and `Lane agent refresh:`; read them, they feed the run (the base for every script's `--base`, one per repo when the marker says `Base: web=staging, api=main`; the lanes for the lane map; the effort per role, with the implementers' level per lane, for each Agent call; the refresh threshold for the warm agents). `Staging deploy:` decides when a unit is Done ([Tracking](../../references/lanes.md#tracking)); if a lane plan's marker lacks it, verify whether a staging environment is running or ask the user, and treat it as `yes` until known. Anything else is **normal**. For a normal plan written by `plan-multi-agent`, Step 2 reuses the Linear and GitHub issues it created instead of creating new ones. If a plan has independent-looking phases but none of the three signals, stay normal and say in the pre-launch summary that it could run in parallel once it is planned with `plan-multi-agent`. Never infer parallelism silently: without owned-files analysis, parallel agents collide on the same files.

For a normal plan, follow Steps 1 to 4 with `normal.md`. For a multi-agent plan, follow Steps 1 to 4 with the changes in `multi-agent.md`.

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

## Step 2: Set up tracking

Right after Step 1 and before building the prompt, read the file of the plan's mode and follow it: [normal.md](references/normal.md) (one GitHub issue per phase or slice) or [multi-agent.md](references/multi-agent.md) (M1, the ledger rebuilt by script, replaces it).

## Step 3: Adapt the prompt for /loop

Read [launch.md](references/launch.md) and apply its items on top of the builder's prompt, with items 4 and 5 from the mode file. The acceptance criteria as termination condition and the checkpoint-and-resume block are mandatory in both modes.

## Step 4: Launch /loop

Invoke the `loop` skill (Skill tool) with args = `[interval] <adapted prompt>`:

- If the user passed an interval to this skill (e.g. `/loop-from-plan 10m`), prepend it.
- Otherwise omit the interval. Self-paced dynamic mode is the default and correct for plan execution (pace matches the work, not a timer).

Before launching, show the user, **outside** any code block, a summary covering: what's authorized, what's carved out as theirs (if anything), the issues created or reused per phase (`repo#number` list, flagging any cross-repo pairs), the models and effort per role ("implementers Sonnet, reviewers Opus, helpers Haiku", noting any plan model this overrides), and the ACs that will stop the loop. Then launch immediately; do not ask for confirmation (the user invoked this skill precisely to skip that hop). Exception: if Step 1's analysis found a hard-blocked step that the ENTIRE plan depends on, or Step 2 could not get a usable main repo (`gh` unauthenticated, target not a git repo), don't start the loop. Surface the blocker first and stop.

The run follows [checkpoint.md](references/checkpoint.md) at every pause and [disposal.md](references/disposal.md) at every stop.

## Failure modes to avoid

- Reusing a prior run's authorization wording instead of re-analyzing this plan.
- Calling the Agent tool without an explicit `model` and `effort`, running any subagent on Fable, running an implementer on Haiku, or moving an implementer to a stronger model after it fails (a retry raises effort, never the model). Implementers are Sonnet, reviewers are Opus, helpers are Haiku.
- Padding a blockers section when the plan has zero hard-blocked steps. The builder's rule applies: say "full autonomy" and move on.
- Launching a loop whose prompt has no termination condition. ACs are mandatory in the adapted prompt; a loop that can't tell when it's done never stops.
- Delivering the prompt as text and stopping. That's `loop-instructions-builder`'s job, not this skill's. This skill ends with /loop running (or a surfaced total blocker).
- Treating a plan as multi-agent without the marker or the owned-files analysis, or treating a marked multi-agent plan as normal and running its units one by one.
- Stopping without running `cleanup.py`, forgetting the supervisor-only items (agents, wake-ups, test data), or leaving a started process, worktree or agent off the checkpoint's resources.
- Reading both mode files, or printing `lanes.md` whole.

Each file above ends with the failure modes of its own part.
