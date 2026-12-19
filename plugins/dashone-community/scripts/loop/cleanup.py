#!/usr/bin/env python3
"""Dispose of the resources a loop run started, and only those. Default is a dry run.

Implements references/lanes.md ("Disposal", "Warm agents", "Context and sessions"). The
checkpoint lists every resource the run created; this script touches nothing that is not on
that list. Standard library only; Python 3.9+.

Usage
  cleanup.py [--checkpoint .loop/checkpoint.md | --resources-file FILE.json]
             [--base REF] [--repo-dir DIR] [--apply] [--force-worktrees] [--json]

Resource list format
  The checkpoint holds a section whose heading line is exactly `## Resources` (it ends at the
  next `# ` or `## ` heading). The section holds exactly one fenced ```json block with an
  object. `--resources-file` takes the same object as a bare JSON file. Every key is optional
  (missing = none); an unknown key, at the top level or inside an item, is an input error.

    {"agents":     [{"id": "agent-id", "note": "lane be-api implementer"}],
     "processes":  [{"pid": 4242, "cmd": "npm run dev"}],
     "worktrees":  [".loop/worktrees/be-api"],
     "wakeups":    [{"id": "abc123", "kind": "cron|trigger|wakeup"}],
     "test_data":  [{"description": "rows tagged loop-run-7", "command": "make seed-down"}],
     "working_files": [".loop/cache", ".loop/lanes/be-api.md"],
     "branches":   ["owner/abc-1-be-api"]}

  `note` and `command` are optional strings; `pid` is an integer above 1; relative paths are
  relative to the repo root.

What it does itself (only with --apply; without it every action is reported as "planned")
  processes      For each listed pid: the pid must exist and its command line (`ps -o args= -p
                 PID`) must still contain the listed `cmd`; then SIGTERM. A pid that is gone or
                 whose command no longer matches is skipped with a warning (pid reuse).
  worktrees      `git worktree remove <path>` only for a listed path that `git worktree list
                 --porcelain` reports as a linked worktree (never the main one). A worktree with
                 uncommitted changes is refused unless --force-worktrees. `git worktree prune`
                 runs once after any removal.
  working_files  Deletes only listed paths that resolve (symlinks followed) inside the repo
                 root; the root itself and `.git` are refused. A file is deleted, a directory
                 only if empty, except under `.loop/` where a directory is removed whole.

What a script cannot do: stop Claude agents, cancel harness wake-ups or tear down test data
the run created. For `agents`, `wakeups` and `test_data` it prints a checklist labelled
"supervisor must do" (TaskStop, SendMessage ending the agent, ScheduleWakeup stop, CronDelete,
delete_trigger, the listed teardown command); the supervisor performs it with its own tools.

Branches are never deleted here: deleting needs the user's one grouped confirmation. Listed
branches merged into --base (default origin/main; lanes.md branches lanes from and merges to
`staging`, so pass --base origin/staging for a repo that uses it) are printed once as
"merged branches, confirm to delete: ..." with the exact delete commands; the base branch,
main, master and staging are never offered; unmerged branches are reported as kept.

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
import shutil
import signal
import subprocess
import sys
from pathlib import Path

TOP_KEYS = {"agents", "processes", "worktrees", "wakeups", "test_data", "working_files", "branches"}
ITEM_KEYS = {
    "agents": ({"id"}, {"note"}),
    "processes": ({"pid", "cmd"}, set()),
    "wakeups": ({"id", "kind"}, set()),
    "test_data": ({"description"}, {"command"}),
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
        ps = _run(["ps", "-o", "args=", "-p", str(pid)], "ps")
        line = (ps.stdout or "").strip() if ps.returncode == 0 else ""
        if not line:
            out.append(res("process", target, "skipped", "not running"))
        elif cmd not in line:
            out.append(res("process", target, "skipped",
                           "WARNING: command no longer matches %r (pid reused?); not stopped" % cmd))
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


def handle_worktrees(listed, root, apply, force):
    if not listed:
        return []
    p = _run(["git", "worktree", "list", "--porcelain"], "git", cwd=root)
    if p.returncode != 0:
        raise InputError("git worktree list failed (exit %d)" % p.returncode)
    known = parse_worktrees(p.stdout)
    out, removed = [], False
    for raw in listed:
        path = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(root, raw))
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
        r = _run(cmd, "git", cwd=root)
        if r.returncode != 0:
            out.append(res("worktree", raw, "failed", "git worktree remove failed (exit %d)" % r.returncode))
        else:
            removed = True
            out.append(res("worktree", raw, "done", "removed"))
    if removed:
        _run(["git", "worktree", "prune"], "git", cwd=root)
    return out


# ---------------------------------------------------------------- working files

def handle_files(listed, root, apply):
    out = []
    loop_dir = os.path.join(root, ".loop")
    git_dir = os.path.join(root, ".git")
    for raw in listed:
        absolute = os.path.abspath(raw if os.path.isabs(raw) else os.path.join(root, raw))
        real = os.path.realpath(absolute)
        if not _inside(root, real):
            out.append(res("working_file", raw, "skipped", "refused: resolves outside the repo root"))
            continue
        if real == root:
            out.append(res("working_file", raw, "skipped", "refused: the repo root"))
            continue
        if _inside(git_dir, real) or _inside(git_dir, absolute):
            out.append(res("working_file", raw, "skipped", "refused: inside .git"))
            continue
        link = os.path.islink(absolute)
        if not os.path.lexists(absolute):
            out.append(res("working_file", raw, "skipped", "does not exist"))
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


def handle_branches(listed, base, root):
    if not listed:
        return [], None
    merged = merged_branches(base, root)
    base_short = re.sub(r"^origin/", "", base)
    out, offer = [], []
    for raw in listed:
        name = re.sub(r"^origin/", "", raw)
        if name in PROTECTED_BRANCHES or name == base_short:
            out.append(res("branch", raw, "skipped", "kept: protected or base branch"))
        elif name in merged:
            offer.append(name)
            out.append(res("branch", raw, "confirm", "merged into %s; deleting needs the grouped confirmation" % base))
        else:
            out.append(res("branch", raw, "skipped", "kept: not merged into %s" % base))
    group = None
    if offer:
        group = {"base": base, "branches": offer,
                 "commands": ["git branch -d %s" % n for n in offer]
                             + ["git push origin --delete %s" % n for n in offer]}
    return out, group


# ---------------------------------------------------------------- main

def run(args):
    if args.resources_file:
        r = parse_resources(_read(args.resources_file, "resources"))
    else:
        r = parse_resources(extract_resources_json(_read(args.checkpoint, "checkpoint")))
    root = repo_root(args.repo_dir)
    results = []
    results += handle_processes(r["processes"], args.apply)
    results += handle_worktrees(r["worktrees"], root, args.apply, args.force_worktrees)
    results += handle_files(r["working_files"], root, args.apply)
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
    src.add_argument("--checkpoint", default=".loop/checkpoint.md", metavar="FILE",
                     help="checkpoint with a '## Resources' json block (default .loop/checkpoint.md)")
    src.add_argument("--resources-file", metavar="FILE", help="bare JSON resource list")
    p.add_argument("--base", default="origin/main", metavar="REF",
                   help="ref merged branches are measured against (default origin/main; "
                        "lanes.md merges to staging: pass origin/staging there)")
    p.add_argument("--repo-dir", default=".", metavar="DIR", help="repo for git (default .)")
    p.add_argument("--apply", action="store_true", help="perform process, worktree and file actions")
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
