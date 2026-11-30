---
name: local-cleanup
description: Frees local disk used by Claude Code on a Mac, with a script that spends no tokens. Removes unused, fully backed-up git worktrees and cleans the npm, uv, pnpm and Homebrew caches. Always shows a dry-run first and removes only after a yes. Local sessions only. Use when the user says "clean my local", "free up space", "remove old worktrees", "disk is full", "limpia mi local", "libera espacio", "borra worktrees viejos" or "mi disco está lleno". To close the current session use close-session instead.
argument-hint: "[--older-than DAYS]"
---

# Local cleanup

The script decides and removes; you only run it and relay its output. `SCRIPT` is `scripts/local_cleanup.py` in this skill's folder.

## Steps (3 calls)

1. **Dry-run.** Run `python3 SCRIPT scan` (it can take a minute). Show its output as is, with the report path. Do not open the report: it is long and the output already has what matters.
2. **Ask.** Say what would be removed and that worktrees are removed permanently (their branches stay) while caches download again on use. Wait for a yes in this conversation. A yes given before this dry-run does not count. If the user names only caches or only worktrees, run only that one.
3. **Apply**, with the report path from step 1:
   - `python3 SCRIPT worktrees --apply --plan REPORT`. The first time on a machine add `--limit 1`, have the user check that their Claude app still opens a session, then run it again without the limit. A run with `--limit` does not prune missing paths.
   - `python3 SCRIPT caches --apply`.

   Relay the output, including what was kept and why.

## What it never does

- It never uses `--force`, `rm` or `git clean`, and never touches branches, chats, or the app's data folder.
- It keeps any worktree that is locked, in use, managed by the app or linked to a session, recent (14 days by default, minimum 7), dirty, mid-rebase, with submodules, with commits that are not on `origin` (a merged PR with that exact head counts), or with ignored files a build would not recreate (`.env`, `Handoff.md`).
- When it cannot read the state it needs, it removes no worktree and exits with code 2. Report that; do not work around it or delete by hand.

## Undo

The apply report lists path, branch and SHA of each removed worktree: `git worktree add PATH BRANCH` (or the SHA when there was no branch).

## Without Claude

The same commands work in a terminal. `--root DIR` limits the search (repeatable, default home, two levels deep); `--older-than DAYS` raises the age.
