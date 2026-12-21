# Launch: adapt the prompt (both modes)

Step 3 of [loop-from-plan](../SKILL.md). Items 4 and 5 depend on the mode: [normal.md](normal.md) has them for a normal plan; in a multi-agent plan they become the lane map and the warm lane agents (M2 and M8 in [multi-agent.md](multi-agent.md)).

The builder's prompt is written as a one-shot authorization. A /loop prompt re-fires every iteration, so add these adaptations on top of the builder output. For a multi-agent plan, items 4 and 5 become the lane map and the warm lane agents (M2, M8), and the prompt stays short (end of this step).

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

4 and 5. From the mode file.

6. **Checkpoint and resume.** Embed this block so every iteration, including the first one after a `/compact`, follows [checkpoint.md](checkpoint.md). Fill `<plan path>` with the plan file (or `.loop/plan.md`, see that file) and `<rules files>` with the absolute paths of `checkpoint.md` and `disposal.md`, plus `multi-agent.md` for a multi-agent plan:

   ```
   ### Checkpoint and resume (every iteration)
   First, before anything else: read .loop/checkpoint.md and the plan it points
   to (<plan path>). If the checkpoint exists, verify that its current step
   matches the plan and the real state of its issue(s). If they match, continue
   from its "Next exact action". If they do not match, stop and ask the user;
   do not guess.
   The rules of this run are in <rules files>. They are not re-injected after a
   compaction: if they are not in your context, read them before acting (the
   disposal file only at a stop or when a lane merges).
   At every pause, in this order: finish the step in progress (never leave it
   half done), update the issues as above, overwrite .loop/checkpoint.md
   (written at, plan path, current step and state, completed steps, blocked
   items, decisions and why, next exact action, issue/PR/plan links), and only
   then tell the user: "You can compact now: /compact keep the plan, the
   current step, the decisions and the issue and PR IDs".
   ```

   If the `daily-driver:handoff` skill is available in the session, add one line to the block: "After writing the checkpoint, save the handoff note with daily-driver:handoff, pointing to .loop/checkpoint.md."

7. **Keep the prompt short.** The `/loop` prompt carries the authorization, the termination rule (ACs), the hard carve-outs and a pointer to `.loop/plan.md` and `.loop/checkpoint.md`. Tables (lane map, units, agent routing, the plan's brief and rule block, the issue mapping once it passes about ten rows) live in those files, written once at launch under a `## Run tables` heading of `.loop/plan.md` (copy the plan there first if it only exists in the conversation, see [checkpoint.md](checkpoint.md)), and every iteration reads them from there instead of from the prompt. See [Context and sessions](../../../references/lanes.md#context-and-sessions).

Keep everything else from the builder's prompt verbatim (carve-outs, sequencing, anti-blanket clause). Language: the template blocks above are written in English. If the plan or conversation is in another language, translate the blocks into that language before embedding them in the prompt.
