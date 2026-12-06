"""node_modules folders in local git checkouts: list them and, with --apply, remove them.

A node_modules folder comes back with the package manager's install, so only these are removed:
folders named exactly `node_modules`, not a symlink, not tracked by git, with a lockfile in their
package or above it inside the checkout, and not used by a running JavaScript process. This is the
only module of the skill that deletes files itself; local_cleanup.py still never does.
"""
import os
import shutil
from pathlib import Path

import local_cleanup as lc

LOCKFILES = ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock",
             "bun.lockb", "bun.lock")
JS_RUNTIMES = {"node", "bun", "deno", "npm", "npx", "pnpm", "yarn", "tsx", "vite", "next",
               "turbo", "esbuild", "electron"}
MAX_DEPTH = 6


def checkouts(roots):
    """Main checkouts under `roots` plus every worktree git knows for them."""
    seen, found = set(), []
    for repo in lc.find_repos(roots):
        paths = [repo]
        try:
            paths += [w["worktree"] for w in lc.list_worktrees(repo)]
        except lc.StateError:
            pass
        for p in paths:
            if os.path.isdir(p) and lc.canon(p) not in seen:
                seen.add(lc.canon(p))
                found.append(p)
    return found


def find(root, depth=MAX_DEPTH):
    """node_modules folders of one checkout, without entering nested checkouts or hidden dirs."""
    found = []

    def walk(d, left):
        try:
            items = list(os.scandir(d))
        except OSError:
            return
        for e in items:
            if not e.is_dir(follow_symlinks=False):
                continue
            if e.name == "node_modules":
                found.append(e.path)
                continue
            if e.name.startswith(".") or left <= 0:
                continue
            if os.path.lexists(os.path.join(e.path, ".git")):
                continue  # a nested checkout is scanned on its own
            walk(e.path, left - 1)

    walk(root, depth)
    return sorted(found)


def has_lockfile(nm, root):
    d = os.path.dirname(nm)
    while True:
        if any(os.path.isfile(os.path.join(d, n)) for n in LOCKFILES):
            return True
        if lc.canon(d) == lc.canon(root) or os.path.dirname(d) == d:
            return False
        d = os.path.dirname(d)


def js_cwds():
    """(command, cwd) for this user's JavaScript processes."""
    _, out, _ = lc.run(["lsof", "-a", "-u", str(os.getuid()), "-d", "cwd", "-Fpcn"], timeout=60)
    rows, name = [], ""
    for line in out.splitlines():
        if line.startswith("c"):
            name = line[1:]
        elif line.startswith("n") and name.lower() in JS_RUNTIMES:
            rows.append((name, lc.unescape(line[1:])))
    return rows


def blocker(nm, root, procs, files, cwds, without_lockfile=False):
    if os.path.islink(nm) or os.path.basename(nm) != "node_modules":
        return "not a plain node_modules folder"
    rel = os.path.relpath(nm, root)
    rc, out, _ = lc.git(root, "ls-files", "--", rel)
    if rc != 0:
        return "git could not tell if it is tracked"
    if out.strip():
        return "tracked by git"
    if not without_lockfile and not has_lockfile(nm, root):
        return "no lockfile, a reinstall could change versions"
    for name, cwd in cwds:
        if lc.inside(cwd, root):
            return "%s runs in this checkout" % name
    prefix = root.rstrip("/") + "/"
    for pid, cmd in procs:
        exe = os.path.basename(cmd.split()[0]) if cmd else ""
        if exe.lower() in JS_RUNTIMES and prefix in cmd:
            return "%s (pid %d) runs from this checkout" % (exe, pid)
    return lc.first_user(nm, procs, files)


def plan(roots, without_lockfile=False):
    procs, files, cwds = lc.commands_running(), lc.open_files(), js_cwds()
    eligible, kept = [], []
    for root in checkouts(roots):
        for nm in find(root):
            why = blocker(nm, root, procs, files, cwds, without_lockfile)
            row = {"path": nm, "checkout": root, "bytes": lc.du(nm)}
            if why:
                row["reason"] = why
                kept.append(row)
            else:
                eligible.append(row)
    eligible.sort(key=lambda r: -(r["bytes"] or 0))
    return eligible, kept


def run(roots, apply, out, without_lockfile=False):
    eligible, kept = plan(roots, without_lockfile)
    out.update(eligible=eligible, kept=kept, removed=[], failed=[])
    total = sum(r["bytes"] or 0 for r in eligible)
    verb = "removing" if apply else "removable"
    lines = ["node_modules: %d %s, %s" % (len(eligible), verb, lc.human(total))]
    for r in eligible[:10]:
        lines.append("  %9s  %s" % (lc.human(r["bytes"]), lc.short(r["path"])))
    if len(eligible) > 10:
        lines.append("  ... and %d more" % (len(eligible) - 10))
    counts = {}
    for r in kept:
        counts[r["reason"]] = counts.get(r["reason"], 0) + 1
    for why, n in sorted(counts.items(), key=lambda x: -x[1])[:8]:
        lines.append("  kept %4d: %s" % (n, why))
    if not apply:
        return lines
    for r in eligible:
        nm = r["path"]
        if os.path.islink(nm) or not os.path.isdir(nm) or Path(nm).name != "node_modules":
            r["error"] = "changed since the scan"
            out["failed"].append(r)
            continue
        try:
            shutil.rmtree(nm)
            out["removed"].append(r)
        except OSError as e:
            r["error"] = type(e).__name__
            out["failed"].append(r)
    lines.append("  removed %d, %s" % (len(out["removed"]), lc.human(
        sum(r["bytes"] or 0 for r in out["removed"]))))
    if out["failed"]:
        lines.append("  failed %d (see report)" % len(out["failed"]))
    return lines
