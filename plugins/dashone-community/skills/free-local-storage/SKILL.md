---
name: free-local-storage
description: Tidies Claude Code's local footprint on a Mac with a script that spends no tokens - frees disk, writes redacted handoffs of archived chats and checks memory folders for duplicates and broken links. Removes unused, fully backed-up git worktrees and cleans the npm, uv and pnpm caches. Always shows a dry-run first and removes only after a yes. Local sessions only. Use when the user says "clean my local", "free up space", "remove old worktrees", "disk is full", "limpia mi local", "libera espacio", "borra worktrees viejos" or "mi disco está lleno", "handoffs of my archived chats", "check my memory", "haz handoffs de mis chats archivados" or "revisa mi memoria". To close the current session use close-session instead.
argument-hint: "[--older-than DAYS]"
---

# Free local storage

The script decides and removes; you only run it and relay its output. `SCRIPT` is `scripts/local_cleanup.py` in this skill's folder.

## Steps (one call for the dry-run, one or two to apply)

1. **Dry-run.** Run `python3 SCRIPT scan` (it can take a few minutes; use the longest command timeout). Pass `--older-than DAYS` or `--root DIR` here if the user asked for them. Show its output as is, with the report path. Do not open the report: it is long and the output already has what matters.
2. **Ask.** Say what would be removed and that worktrees are removed permanently (their branches stay) while caches download again on use. Wait for a yes in this conversation. A yes given before this dry-run does not count. If the user names only caches or only worktrees, run only that one.
3. **Apply**, with the report path from step 1 and the longest command timeout. The age and the folders come from that report.
   - `python3 SCRIPT worktrees --apply --plan REPORT`. The first time on a machine add `--limit 1`, have the user check that their Claude app still opens a session, then run it again without the limit. If a run is cut short, run it again with the same report; what is gone is skipped.
   - `python3 SCRIPT caches --apply`.

   Relay the output, including what was kept and why.

## Handoffs and memory

- **Handoffs.** Run `python3 SCRIPT handoffs` (dry-run, counts only), show it, ask, and on a yes run `python3 SCRIPT handoffs --apply`. It writes `~/.claude/handoffs/<project>/<date>-<slug>.md` for each archived chat (title, folder, branch, PRs, first and last request, last wrap-up), redacts secrets, skips chats that already have a note and never changes a transcript. It does not delete or compress chats.
- **Memory.** Run `python3 SCRIPT memory`. It only reads: exact duplicate notes, unresolved `[[links]]` (may be intended), index entries without a file, notes missing from `MEMORY.md`. No findings: stop, make no model call.
- **Merging memory** (only when the user asks, and only the flagged files, never across profiles): one Haiku subagent proposes the merge, show the diff, copy the originals to `~/.claude/local-cleanup/memory-backup-<timestamp>/` first, and write only after an explicit yes.

## What it never does

- It never forces a worktree removal, never uses `rm` or `git clean`, and never touches local branches, tags, chats, Homebrew, npx, or the app's data folder.
- It keeps any worktree that is locked, in use, managed by the app or linked to a session, recent (14 days by default, minimum 7), dirty, mid-rebase, with submodules, with commits that are not on `origin` (a merged PR with that exact head counts), or with ignored files a build would not recreate (`.env`, `Handoff.md`).
- It only refreshes `origin` branches (`git fetch --prune` of `refs/remotes/origin`), never tags or other refs. It leaves registrations of missing worktrees alone.
- When it cannot read the state it needs, it removes no worktree and exits with code 2. Report that; do not work around it or delete by hand.

## Undo

The apply report lists path, branch and SHA of each removed worktree: `git worktree add PATH BRANCH` (or the SHA when there was no branch). After an interrupted run, look at `removing` too.

## Without Claude

The same commands work in a terminal. `scan --root DIR` limits the search (repeatable, default home, two levels deep); `--older-than DAYS` raises the age.
