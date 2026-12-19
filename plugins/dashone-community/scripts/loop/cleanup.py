#!/usr/bin/env python3
"""Dispose of the resources a loop run started, and only those. Default is a dry run.

Implements references/lanes.md ("Disposal", "Warm agents", "Context and sessions"). The
checkpoint lists every resource the run created; this script touches nothing that is not on
that list. Standard library only; Python 3.9+.

Usage
  cleanup.py [--checkpoint FILE | --resources-file FILE.json]
             [--base REF] [--repo-dir DIR] [--apply] [--force-worktrees] [--json]

  The default checkpoint is `.loop/checkpoint.md` of the MAIN worktree (found with `git rev-parse
  --git-common-dir`), so it is the same file from a linked lane worktree. Relative paths under
  `.loop/` in the resource list resolve against the main worktree too; any other relative path
  is relative to the repo root of --repo-dir.

Resource list format
  The checkpoint holds a section whose heading line is exactly `## Resources` (it ends at the
  next `# ` or `## ` heading). The section holds exactly one fenced ```json block with an
  object. `--resources-file` takes the same object as a bare JSON file. Every key is optional
  (missing = none); an unknown key, at the top level or inside an item, is an input error.

    {"agents":     [{"id": "agent-id", "note": "lane be-api implementer"}],
     "processes":  [{"pid": 4242, "cmd": "npm run dev", "started": "Mon Dec 14 10:00:00 2026"}],
     "worktrees":  [".loop/worktrees/be-api"],
     "wakeups":    [{"id": "abc123", "kind": "cron|trigger|wakeup"}],
     "test_data":  [{"description": "rows tagged loop-run-7", "command": "make seed-down"}],
     "working_files": [".loop/cache", ".loop/lanes/be-api.md"],
     "hooks":      [{"path": "/abs/repo/.git/hooks/commit-msg", "template": "/abs/plugin/templates/commit-msg"}],
     "branches":   ["owner/abc-1-be-api"]}

  `hooks` lists git hooks the run installed: `path` is the installed file (absolute, or relative to
  the repo root) and `template` the file it was copied from.

  `note` and `command` are optional strings; `pid` is an integer above 1; `cmd` is the process's
  full command line and `started` its start time, both recorded when the run started it:
  `ps -o args= -p PID` and `LC_ALL=C ps -o lstart= -p PID`. Branch names must not start with "-".

What it does itself (only with --apply; without it every action is reported as "planned")
  processes      For each listed pid: the pid must exist, its FULL command line (`ps -o args=`)
                 must equal the listed `cmd` and its start time (`ps -o lstart=`, C locale) must
                 equal `started` (whitespace-normalised); then SIGTERM. A pid that is gone, or
                 whose command line or start time no longer matches, is skipped with a warning
                 (pid reuse). SIGTERM goes to that pid only: its children (workers spawned by
                 `npm run dev`, a shell's jobs) are NOT signalled and may survive; list every
                 pid that matters and check with `ps` afterwards.
  worktrees      `git worktree remove <path>` only for a listed path that `git worktree list
                 --porcelain` reports as a linked worktree (never the main one). A worktree with
                 uncommitted changes is refused unless --force-worktrees. `git worktree prune`
                 runs once after any removal.
  hooks          Deletes a listed hook only when it is a regular file (not a symlink) inside the
                 repo's own `<git-common-dir>/hooks/` and its bytes are identical to `template`.
                 A hook that differs (the user's own, or edited since), a missing one or an
                 unreadable template is skipped with the reason and left in place.
  working_files  Deletes only UNTRACKED paths (anything `git ls-files` lists, or a directory that
                 holds a tracked file, is refused) that resolve (symlinks followed) inside the
                 repo root or the main worktree's `.loop/`; the root itself and `.git` are
                 refused, as is any path that equals or contains a registered git worktree
                 (those go under `worktrees`). A file is deleted, a directory only if empty, except under the main
                 worktree's `.loop/` where a directory is removed whole.

What a script cannot do: stop Claude agents, cancel harness wake-ups or tear down test data
the run created. For `agents`, `wakeups` and `test_data` it prints a checklist labelled
"supervisor must do" (TaskStop, SendMessage ending the agent, ScheduleWakeup stop, CronDelete,
delete_trigger, the listed teardown command); the supervisor performs it with its own tools.

Branches are never deleted here: deleting needs the user's one grouped confirmation. Listed
branches merged into --base (default origin/staging; a repo without staging, an approved
exception, passes --base origin/main) are printed once as "merged branches, confirm to delete:
..." with the exact delete commands (shell-quoted); the base branch, main, master and staging
are never offered; unmerged branches are reported as kept. "Merged" means `git branch --merged`
OR a MERGED PR into the base whose head commit is the branch tip (`gh pr list --state merged`),
which is how a squash merge shows; if gh fails, squash merges are not detected and the kept
detail says so.

Output: human text, or --json with one entry per resource: kind, target, status, detail.
Status: done | planned (dry run) | skipped (reason in detail) | supervisor | confirm | failed.

Exit codes
  0  everything listed was handled or reported
  1  an apply action failed
  2  input error (missing section, bad JSON or shape, unknown key, git failure, bad usage)
"""
import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from pathlib import Path

TOP_KEYS = {"agents", "processes", "worktrees", "wakeups", "test_data", "working_files", "branches",
            "hooks"}
ITEM_KEYS = {
    "agents": ({"id"}, {"note"}),
    "processes": ({"pid", "cmd", "started"}, set()),
    "wakeups": ({"id", "kind"}, set()),
    "test_data": ({"description"}, {"command"}),
    "hooks": ({"path", "template"}, set()),
}
WAKEUP_KINDS = ("cron", "trigger", "wakeup")
PROTECTED_BRANCHES = {"main", "master", "staging"}
SECTION_RE = re.compile(r"^## Resources[ \t]*$")
HEADING_RE = re.compile(r"^#{1,2} ")
FENCE_OPEN_RE = re.compile(r"^```json[ \t]*$")
FENCE_CLOSE_RE = re.compile(r"^```[ \t]*$")


class InputError(Exception):
    """Bad input; reported on stderr with exit code 2."""


def _run(cmd, what, cwd=None):
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, cwd=cwd)
    except OSError as e:
        raise InputError("cannot run %s (%s)" % (cmd[0], type(e).__name__))


def _read(path, what):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        raise InputError("cannot read %s file %s (%s)" % (what, path, type(e).__name__))
    except UnicodeDecodeError:
        raise InputError("%s file %s is not UTF-8 text" % (what, path))


# ---------------------------------------------------------------- parsing

def extract_resources_json(text):
    """The JSON text of the one fenced block inside the `## Resources` section."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if SECTION_RE.match(line):
            if start is not None:
                raise InputError("checkpoint has more than one '## Resources' section")
            start = i + 1
    if start is None:
        raise InputError("checkpoint has no '## Resources' section")
    blocks, cur, in_block = [], None, False
    for line in lines[start:]:
        if not in_block and HEADING_RE.match(line):
            break
        if not in_block and FENCE_OPEN_RE.match(line):
            in_block, cur = True, []
        elif in_block and FENCE_CLOSE_RE.match(line):
            blocks.append("\n".join(cur))
            in_block = False
        elif in_block:
            cur.append(line)
    if in_block:
        raise InputError("'## Resources' json block is not closed")
    if len(blocks) != 1:
        raise InputError("'## Resources' must hold exactly one ```json block, found %d" % len(blocks))
    return blocks[0]


def _nonempty_str(v):
    return isinstance(v, str) and v.strip() != ""


def parse_resources(text):
    try:
        data = json.loads(text)
    except ValueError as e:
        raise InputError("resource list is not valid JSON (%s)" % e)
    if not isinstance(data, dict):
        raise InputError("resource list must be a JSON object")
    unknown = sorted(set(data) - TOP_KEYS)
    if unknown:
        raise InputError("unknown key(s) in resource list: %s" % ", ".join(unknown))
    out = {k: [] for k in sorted(TOP_KEYS)}
    for key in ("worktrees", "working_files", "branches"):
        v = data.get(key, [])
        if not isinstance(v, list) or not all(_nonempty_str(x) for x in v):
            raise InputError("'%s' must be a list of non-empty strings" % key)
        if key == "branches" and any(x.startswith("-") for x in v):
            raise InputError("'branches' entries must not start with '-'")
        out[key] = list(v)
    for key, (required, optional) in ITEM_KEYS.items():
        v = data.get(key, [])
        if not isinstance(v, list):
            raise InputError("'%s' must be a list" % key)
        for i, item in enumerate(v):
            if not isinstance(item, dict):
                raise InputError("%s[%d] must be an object" % (key, i))
            extra = sorted(set(item) - required - optional)
            if extra:
                raise InputError("%s[%d]: unknown key(s): %s" % (key, i, ", ".join(extra)))
            missing = sorted(required - set(item))
            if missing:
                raise InputError("%s[%d]: missing key(s): %s" % (key, i, ", ".join(missing)))
            for k in (required | optional) - {"pid"}:
                if k in item and not isinstance(item[k], str):
                    raise InputError("%s[%d]: '%s' must be a string" % (key, i, k))
            for k in required - {"pid"}:
                if not _nonempty_str(item[k]):
                    raise InputError("%s[%d]: '%s' must be a non-empty string" % (key, i, k))
            if key == "processes":
                pid = item["pid"]
                if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 1:
                    raise InputError("processes[%d]: 'pid' must be an integer above 1" % i)
            if key == "wakeups" and item["kind"] not in WAKEUP_KINDS:
                raise InputError("wakeups[%d]: 'kind' must be one of %s" % (i, ", ".join(WAKEUP_KINDS)))
        out[key] = [dict(x) for x in v]
    return out


# ---------------------------------------------------------------- helpers

def res(kind, target, status, detail=""):
    return {"kind": kind, "target": target, "status": status, "detail": detail}


def repo_root(repo_dir):
    p = _run(["git", "rev-parse", "--show-toplevel"], "git", cwd=repo_dir)
    if p.returncode != 0 or not p.stdout.strip():
        raise InputError("%s is not inside a git repo (git rev-parse failed)" % repo_dir)
    return os.path.realpath(p.stdout.strip())


def main_worktree(root):
    """Root of the main worktree (`git rev-parse --git-common-dir`); root itself if unclear."""
    p = _run(["git", "rev-parse", "--git-common-dir"], "git", cwd=root)
    if p.returncode != 0 or not p.stdout.strip():
        raise InputError("git rev-parse --git-common-dir failed (exit %d)" % p.returncode)
    common = os.path.realpath(os.path.join(root, p.stdout.strip()))
    return os.path.dirname(common) if os.path.basename(common) == ".git" else root


def is_tracked(cwd, absolute):
    """True when git tracks the path or anything under it. `cwd` is the worktree the path
    belongs to: the main one for `.loop/` paths, the repo root for the rest."""
    rel = os.path.relpath(absolute, cwd)
    p = _run(["git", "ls-files", "-z", "--", rel], "git", cwd=cwd)
    if p.returncode != 0:
        raise InputError("git ls-files failed (exit %d)" % p.returncode)
    return bool(p.stdout.strip("\0"))


def _norm_ws(text):
    return " ".join(text.split())


def _inside(root, path):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


# ---------------------------------------------------------------- supervisor items

def supervisor_items(r):
    out = []
    for a in r["agents"]:
        note = " (%s)" % a["note"] if a.get("note") else ""
        out.append(res("agent", a["id"], "supervisor",
                       "supervisor must do: stop agent %s%s with TaskStop, or end it with SendMessage" % (a["id"], note)))
    how = {"cron": "CronDelete", "trigger": "delete_trigger", "wakeup": "ScheduleWakeup stop"}
    for w in r["wakeups"]:
        out.append(res("wakeup", w["id"], "supervisor",
                       "supervisor must do: cancel %s %s with %s" % (w["kind"], w["id"], how[w["kind"]])))
    for t in r["test_data"]:
        cmd = " by running: %s" % t["command"] if t.get("command") else ""
        out.append(res("test_data", t["description"], "supervisor",
                       "supervisor must do: tear down data the run created%s" % cmd))
    return out


# ---------------------------------------------------------------- processes

def handle_processes(procs, apply):
    out = []
    for p in procs:
        pid, cmd = p["pid"], p["cmd"]
        target = "pid %d" % pid
        if pid == os.getpid():
            out.append(res("process", target, "skipped", "WARNING: pid is this script; not stopped"))
            continue
        st = _run(["env", "LC_ALL=C", "ps", "-o", "lstart=", "-p", str(pid)], "ps")
        started = _norm_ws(st.stdout or "") if st.returncode == 0 else ""
        ps = _run(["env", "LC_ALL=C", "ps", "-o", "args=", "-p", str(pid)], "ps")
        line = _norm_ws(ps.stdout or "") if ps.returncode == 0 else ""
        if not line or not started:
            out.append(res("process", target, "skipped", "not running"))
        elif line != _norm_ws(cmd):
            out.append(res("process", target, "skipped",
                           "WARNING: full command line no longer equals %r (pid reused?); not stopped" % cmd))
        elif started != _norm_ws(p["started"]):
            out.append(res("process", target, "skipped",
                           "WARNING: start time is %r, not %r (pid reused?); not stopped"
                           % (started, _norm_ws(p["started"]))))
        elif not apply:
            out.append(res("process", target, "planned", "would send SIGTERM (%s)" % cmd))
        else:
            try:
                os.kill(pid, signal.SIGTERM)
                out.append(res("process", target, "done", "SIGTERM sent (%s)" % cmd))
            except ProcessLookupError:
                out.append(res("process", target, "skipped", "exited before SIGTERM"))
            except OSError as e:
                out.append(res("process", target, "failed", "kill failed (%s)" % type(e).__name__))
    return out


# ---------------------------------------------------------------- worktrees

def parse_worktrees(text):
    """Real paths of the worktrees in `git worktree list --porcelain`; the first is the main one."""
    paths = []
    for line in text.splitlines():
        if line.startswith("worktree "):
            paths.append(os.path.realpath(line[len("worktree "):].strip()))
    return paths


def known_worktrees(root):
    p = _run(["git", "worktree", "list", "--porcelain"], "git", cwd=root)
    if p.returncode != 0:
        raise InputError("git worktree list failed (exit %d)" % p.returncode)
    return parse_worktrees(p.stdout)


def handle_worktrees(listed, root, apply, force, main_root=None):
    if not listed:
        return []
    p = _run(["git", "worktree", "list", "--porcelain"], "git", cwd=root)
    if p.returncode != 0:
        raise InputError("git worktree list failed (exit %d)" % p.returncode)
    known = parse_worktrees(p.stdout)
    out, removed = [], False
    main_root = main_root or root
    for raw in listed:
        # `.loop/...` is always the main worktree's, from any lane worktree
        base = main_root if _is_loop_rel(raw) else root
        path = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(base, raw))
        if path not in known:
            out.append(res("worktree", raw, "skipped", "not a worktree of this repo"))
            continue
        if path == known[0]:
            out.append(res("worktree", raw, "skipped", "main worktree; never removed"))
            continue
        st = _run(["git", "status", "--porcelain"], "git", cwd=path)
        if st.returncode != 0:
            out.append(res("worktree", raw, "failed", "git status failed (exit %d)" % st.returncode))
            continue
        dirty = bool(st.stdout.strip())
        if dirty and not force:
            out.append(res("worktree", raw, "skipped",
                           "refused: uncommitted changes (use --force-worktrees to discard them)"))
            continue
        if not apply:
            out.append(res("worktree", raw, "planned",
                           "would remove%s" % (" with --force (uncommitted changes)" if dirty else "")))
            continue
        cmd = ["git", "worktree", "remove"] + (["--force"] if dirty else []) + [path]
        r = _run(cmd, "git", cwd=main_root)  # never from inside the worktree being removed
        if r.returncode != 0:
            out.append(res("worktree", raw, "failed", "git worktree remove failed (exit %d)" % r.returncode))
        else:
            removed = True
            out.append(res("worktree", raw, "done", "removed"))
    if removed:
        _run(["git", "worktree", "prune"], "git", cwd=main_root)
    return out


# ---------------------------------------------------------------- working files

def _is_loop_rel(raw):
    n = os.path.normpath(raw)
    return not os.path.isabs(raw) and (n == ".loop" or n.startswith(".loop" + os.sep))


def handle_files(listed, root, apply, main_root, worktree_paths=()):
    out = []
    loop_dir = os.path.join(main_root, ".loop")
    git_dir = os.path.join(root, ".git")
    for raw in listed:
        # `.loop/...` is always the main worktree's: the same files from any lane worktree
        base = main_root if _is_loop_rel(raw) else root
        absolute = os.path.abspath(raw if os.path.isabs(raw) else os.path.join(base, raw))
        real = os.path.realpath(absolute)
        if not (_inside(root, real) or _inside(loop_dir, real)):
            out.append(res("working_file", raw, "skipped", "refused: resolves outside the repo root"))
            continue
        if real in (root, main_root):
            out.append(res("working_file", raw, "skipped", "refused: the repo root"))
            continue
        if _inside(git_dir, real) or _inside(git_dir, absolute):
            out.append(res("working_file", raw, "skipped", "refused: inside .git"))
            continue
        link = os.path.islink(absolute)
        if not os.path.lexists(absolute):
            out.append(res("working_file", raw, "skipped", "does not exist"))
            continue
        # a path that is, or holds, a registered worktree is never deleted here: removing it
        # would bypass the dirty-worktree refusal of `worktrees`
        probe = os.path.realpath(os.path.dirname(absolute)) + os.sep + os.path.basename(absolute) if link else real
        if any(_inside(probe, w) for w in worktree_paths):
            out.append(res("working_file", raw, "skipped",
                           "refused: is or contains a git worktree (list it under worktrees)"))
            continue
        if is_tracked(main_root if _inside(loop_dir, absolute) else root, absolute):
            out.append(res("working_file", raw, "skipped", "refused: tracked by git"))
            continue
        if link:
            kind, target = "symlink", absolute
        elif os.path.isdir(real):
            kind, target = "directory", real
            if not _inside(loop_dir, real) and os.listdir(real):
                out.append(res("working_file", raw, "skipped", "refused: directory not empty and not under .loop/"))
                continue
        else:
            kind, target = "file", real
        if not apply:
            out.append(res("working_file", raw, "planned", "would delete %s" % kind))
            continue
        try:
            if kind == "directory":
                shutil.rmtree(target) if _inside(loop_dir, real) else os.rmdir(target)
            else:
                os.unlink(target)
            out.append(res("working_file", raw, "done", "deleted %s" % kind))
        except OSError as e:
            out.append(res("working_file", raw, "failed", "delete failed (%s)" % type(e).__name__))
    return out


# ---------------------------------------------------------------- hooks

def handle_hooks(listed, root, apply):
    """Remove an installed hook only if it is still byte-identical to its template."""
    out = []
    if not listed:
        return out
    p = _run(["git", "rev-parse", "--git-common-dir"], "git", cwd=root)
    if p.returncode != 0 or not p.stdout.strip():
        raise InputError("git rev-parse --git-common-dir failed (exit %d)" % p.returncode)
    hooks_dir = os.path.join(os.path.realpath(os.path.join(root, p.stdout.strip())), "hooks")
    for h in listed:
        raw = h["path"]
        absolute = os.path.abspath(raw if os.path.isabs(raw) else os.path.join(root, raw))
        real = os.path.join(os.path.realpath(os.path.dirname(absolute)), os.path.basename(absolute))
        if real == hooks_dir or not _inside(hooks_dir, real):
            out.append(res("hook", raw, "skipped", "refused: not inside this repo's git hooks directory"))
            continue
        if os.path.islink(real):
            out.append(res("hook", raw, "skipped", "refused: is a symlink"))
            continue
        if not os.path.exists(real):
            out.append(res("hook", raw, "skipped", "does not exist"))
            continue
        if not os.path.isfile(real):
            out.append(res("hook", raw, "skipped", "refused: not a regular file"))
            continue
        try:
            with open(real, "rb") as f, open(h["template"], "rb") as t:
                same = f.read() == t.read()
        except OSError as e:
            out.append(res("hook", raw, "skipped", "kept: cannot compare with the template (%s)" % type(e).__name__))
            continue
        if not same:
            out.append(res("hook", raw, "skipped", "kept: differs from the template"))
        elif not apply:
            out.append(res("hook", raw, "planned", "would delete (identical to the template)"))
        else:
            try:
                os.unlink(real)
                out.append(res("hook", raw, "done", "deleted (identical to the template)"))
            except OSError as e:
                out.append(res("hook", raw, "failed", "delete failed (%s)" % type(e).__name__))
    return out


# ---------------------------------------------------------------- branches

def _branch_names(text, remote):
    names = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or "->" in line:
            continue
        line = re.sub(r"^[*+]\s+", "", line)
        if remote:
            line = re.sub(r"^(remotes/)?origin/", "", line)
        names.add(line)
    return names


def merged_branches(base, root):
    names = set()
    for args, remote in ((["branch", "--merged", base], False), (["branch", "-r", "--merged", base], True)):
        p = _run(["git"] + args, "git", cwd=root)
        if p.returncode != 0:
            raise InputError("git %s failed (exit %d); check --base %s" % (" ".join(args), p.returncode, base))
        names |= _branch_names(p.stdout, remote)
    return names


def squash_merged(base_short, root):
    """{head branch: {head oids}} of PRs MERGED into the base, or None when gh cannot say."""
    p = _run(["gh", "pr", "list", "--state", "merged", "--base", base_short, "--json",
              "headRefName,headRefOid", "--limit", "1000"], "gh", cwd=root)
    if p.returncode != 0:
        return None
    try:
        data = json.loads(p.stdout)
        found = {}
        for x in data:
            found.setdefault(x["headRefName"], set()).add(x["headRefOid"])
        return found
    except (ValueError, KeyError, TypeError):
        return None


def branch_tip(name, root):
    for cand in ("origin/" + name, name):
        p = _run(["git", "rev-parse", "--verify", "--quiet", cand + "^{commit}"], "git", cwd=root)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
    return None


def handle_branches(listed, base, root):
    if not listed:
        return [], None
    merged = merged_branches(base, root)
    base_short = re.sub(r"^origin/", "", base)
    squashed = None
    if any(re.sub(r"^origin/", "", b) not in merged for b in listed):
        squashed = squash_merged(base_short, root)
    out, offer = [], []
    for raw in listed:
        name = re.sub(r"^origin/", "", raw)
        if name in PROTECTED_BRANCHES or name == base_short:
            out.append(res("branch", raw, "skipped", "kept: protected or base branch"))
        elif name in merged:
            offer.append(name)
            out.append(res("branch", raw, "confirm", "merged into %s; deleting needs the grouped confirmation" % base))
        elif squashed is not None and branch_tip(name, root) in squashed.get(name, ()):
            offer.append(name)
            out.append(res("branch", raw, "confirm",
                           "squash-merged into %s (PR head is the branch tip); deleting needs the "
                           "grouped confirmation" % base))
        else:
            note = "" if squashed is not None else " (gh unavailable: squash merges not checked)"
            out.append(res("branch", raw, "skipped", "kept: not merged into %s%s" % (base, note)))
    group = None
    if offer:
        group = {"base": base, "branches": offer,
                 "commands": ["git branch -d %s" % shlex.quote(n) for n in offer]
                             + ["git push origin --delete %s" % shlex.quote(n) for n in offer]}
    return out, group


# ---------------------------------------------------------------- main

def run(args):
    root = repo_root(args.repo_dir)
    main_root = main_worktree(root)
    if args.resources_file:
        r = parse_resources(_read(args.resources_file, "resources"))
    else:
        cp = args.checkpoint or os.path.join(main_root, ".loop", "checkpoint.md")
        r = parse_resources(extract_resources_json(_read(cp, "checkpoint")))
    results = []
    results += handle_processes(r["processes"], args.apply)
    results += handle_worktrees(r["worktrees"], root, args.apply, args.force_worktrees, main_root)
    results += handle_files(r["working_files"], root, args.apply, main_root,
                            known_worktrees(root) if r["working_files"] else ())
    results += handle_hooks(r["hooks"], root, args.apply)
    branch_results, group = handle_branches(r["branches"], args.base, root)
    results += branch_results
    results += supervisor_items(r)
    failed = any(x["status"] == "failed" for x in results)
    return {"mode": "apply" if args.apply else "dry-run", "root": root, "results": results,
            "merged_branches": group, "ok": not failed}


def render_text(out):
    lines = ["cleanup (%s)" % out["mode"]]
    for x in out["results"]:
        lines.append("%-10s %-9s %s: %s" % (x["status"], x["kind"], x["target"], x["detail"]))
    sup = [x for x in out["results"] if x["status"] == "supervisor"]
    if sup:
        lines.append("")
        lines.append("supervisor must do (a script cannot):")
        lines += ["  [ ] %s: %s" % (x["kind"], x["detail"].replace("supervisor must do: ", "")) for x in sup]
    g = out["merged_branches"]
    if g:
        lines.append("")
        lines.append("merged branches, confirm to delete: " + ", ".join(g["branches"]))
        lines.append("after the user confirms, run:")
        lines += ["  " + c for c in g["commands"]]
    if out["mode"] == "dry-run":
        lines.append("")
        lines.append("dry run: nothing was changed; pass --apply to act")
    return "\n".join(lines)


def make_parser():
    p = argparse.ArgumentParser(
        prog="cleanup.py",
        description="Dispose only of the resources listed in the checkpoint '## Resources' section. "
                    "Dry run unless --apply. Exit codes: 0 handled, 1 an action failed, 2 input error.")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--checkpoint", default=None, metavar="FILE",
                     help="checkpoint with a '## Resources' json block (default: .loop/checkpoint.md "
                          "of the main worktree)")
    src.add_argument("--resources-file", metavar="FILE", help="bare JSON resource list; the path is opened as given, relative to the current directory, not to --repo-dir")
    p.add_argument("--base", default="origin/staging", metavar="REF",
                   help="ref merged branches are measured against (default origin/staging; repos "
                        "without staging, an approved exception, pass --base origin/main)")
    p.add_argument("--repo-dir", default=".", metavar="DIR", help="repo for git (default .)")
    p.add_argument("--apply", action="store_true", help="perform process, worktree, file and hook actions")
    p.add_argument("--dry-run", action="store_true", help="report only (the default)")
    p.add_argument("--force-worktrees", action="store_true",
                   help="remove listed worktrees even with uncommitted changes")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def main(argv=None):
    try:
        args = make_parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    if args.apply and args.dry_run:
        sys.stderr.write("error: --apply and --dry-run are exclusive\n")
        return 2
    try:
        out = run(args)
    except InputError as e:
        sys.stderr.write("error: %s\n" % e)
        return 2
    print(json.dumps(out, indent=2) if args.json else render_text(out))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
