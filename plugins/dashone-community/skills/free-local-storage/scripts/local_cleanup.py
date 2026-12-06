#!/usr/bin/env python3
"""Free local disk used by Claude Code, without any LLM call. macOS, Python 3.9+, stdlib only.

Nothing is removed without --apply. Worktrees are removed only with `git worktree remove`
(never --force), and only those listed in a recent dry-run report (--plan). When the state needed
to prove that a worktree is unused cannot be read, no worktree is removed.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path

DAY = 86400
MIN_DAYS = 7
DEFAULT_DAYS = 14
PLAN_MAX_AGE = DAY
MAX_LINES = 60
APP_SCHEMA = 2

# Ignored paths that a build or an install recreates. Anything else keeps the worktree.
DEPENDENCY_DIRS = {"node_modules", ".venv", "venv", ".pnpm-store"}
REGENERABLE_DIRS = DEPENDENCY_DIRS | {
    "dist", "build", ".next", ".nuxt", ".turbo", ".vite", ".astro", ".svelte-kit",
    ".parcel-cache", "coverage", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
    ".tox", "cdk.out", "target", ".gradle", ".vercel", ".netlify",
}
REGENERABLE_FILES = re.compile(r"(\.DS_Store|.*\.(pyc|pyo|tsbuildinfo))$")
PRECIOUS = re.compile(
    r"(\.env.*|\.dev\.vars.*|.*\.(pem|key|p12|sqlite3?|db)|handoff\.md|settings\.local\.json|"
    r"credentials.*|secrets?(\..*)?)$", re.I)
SKIP_DIRS = {"Library", "Applications", "Music", "Movies", "Pictures", "Public", "node_modules"}
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge",
               "rebase-apply", "sequencer")


class StateError(Exception):
    """State needed to decide safely is missing or has an unknown shape."""


def run(cmd, cwd=None, timeout=60):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="en_US.UTF-8",
               GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=10")
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, timeout=timeout, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.returncode, os.fsdecode(p.stdout), os.fsdecode(p.stderr)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)


def git(where, *args, **kw):
    return run(["git", "-C", str(where)] + list(args), **kw)


def must(result, what):
    if result[0] != 0:
        raise StateError("%s failed: %s" % (what, result[2].strip()[:160]))
    return result[1]


def canon(path):
    # APFS is case-insensitive by default and ignores how accents are composed.
    return unicodedata.normalize("NFC", os.path.realpath(str(path)).casefold())


def unescape(name):
    """lsof prints bytes it cannot show as \\xNN."""
    if "\\x" not in name:
        return name
    raw = re.sub(rb"\\x([0-9a-f]{2})", lambda m: bytes([int(m.group(1), 16)]), os.fsencode(name))
    return os.fsdecode(raw)


def entries(folder):
    """Names in a folder, [] when it does not exist. Any other failure is unclear state."""
    try:
        return sorted(os.listdir(str(folder)))
    except FileNotFoundError:
        return []
    except OSError as e:
        raise StateError("cannot list %s (%s)" % (Path(folder).name, type(e).__name__))


def present(path):
    try:
        os.stat(str(path))
        return True
    except FileNotFoundError:
        return False
    except OSError as e:
        raise StateError("cannot read %s (%s)" % (Path(path).name, type(e).__name__))


def find_files(folder, match, depth=4):
    """Files under `folder` whose name matches, failing closed on unreadable folders."""
    found = []
    for name in entries(folder):
        path = os.path.join(str(folder), name)
        if match(name):
            found.append(path)
            continue
        try:
            is_dir = stat.S_ISDIR(os.lstat(path).st_mode)
        except FileNotFoundError:
            continue
        except OSError as e:
            raise StateError("cannot read %s (%s)" % (name, type(e).__name__))
        if is_dir:
            if not depth:
                raise StateError("%s is nested deeper than expected" % name)
            found += find_files(path, match, depth - 1)
    return found


def inside(path, root):
    p, r = canon(path), canon(root)
    return p == r or p.startswith(r.rstrip("/") + "/")


def human(n):
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%.1f %s" if unit == "GB" else "%.0f %s") % (n, unit)
        n /= 1024.0


def du(path, timeout=120):
    rc, out, _ = run(["du", "-sk", str(path)], timeout=timeout)
    try:
        return int(out.split()[0]) * 1024
    except (IndexError, ValueError):
        return None


def supported(platform=None, environ=None):
    environ = os.environ if environ is None else environ
    if environ.get("CLAUDE_CODE_REMOTE") == "true":
        return "cloud session: nothing local to clean"
    if (platform or sys.platform) != "darwin":
        return "only macOS is supported"
    return None


# --- state ---------------------------------------------------------------------------------

_json_cache = {}


def cached(path, shape):
    """Parse `path`, reduce it with `shape`, and reuse the result while the file is unchanged."""
    name = Path(path).name
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
        hit = _json_cache.get(str(path))
        if hit and hit[0] == key:
            return hit[1]
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise StateError("cannot read %s (%s)" % (name, type(e).__name__))
    try:
        value = shape(data)
    except (KeyError, TypeError, AttributeError, ValueError):
        raise StateError("unknown format in %s" % name)
    _json_cache[str(path)] = (key, value)
    return value


def need(cond):
    if not cond:
        raise ValueError("shape")


def shape_app(d):
    need(d["schemaVersion"] == APP_SCHEMA and isinstance(d["worktrees"], dict))
    paths = [v["path"] for v in d["worktrees"].values()]
    need(all(isinstance(p, str) and p for p in paths))
    return {"paths": paths}


def shape_record(d):
    need(isinstance(d["cwd"], str) and isinstance(d["isArchived"], bool))
    return {"paths": [d[k] for k in ("cwd", "originCwd", "worktreePath")
                      if isinstance(d.get(k), str) and d[k]],
            "cwd": d["cwd"], "archived": d["isArchived"]}


def shape_live(d):
    need(isinstance(d["pid"], int) and not isinstance(d["pid"], bool) and d["pid"] > 0)
    need(isinstance(d["cwd"], str) and d["cwd"])
    return {"pid": d["pid"], "cwd": d["cwd"]}


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def profiles():
    home = Path.home()
    found = {home / n for n in entries(home) if n == ".claude" or n.startswith(".claude-")}
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        found.add(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    return sorted(p for p in found if p.is_file() is False
                  and (present(p / "projects") or present(p / "sessions")))


def process_cwds():
    _, out, err = run(["lsof", "-a", "-u", str(os.getuid()), "-d", "cwd", "-Fpn"], timeout=60)
    cwds = [unescape(line[1:]) for line in out.splitlines() if line.startswith("n")]
    if canon(os.getcwd()) not in {canon(c) for c in cwds}:
        raise StateError("lsof did not list this process: %s" % err.strip()[:80])
    return cwds


class State:
    """Everything that says a path is in use. Raises StateError instead of guessing."""

    def __init__(self):
        app = Path.home() / "Library" / "Application Support" / "Claude"
        sessions = app / "claude-code-sessions"
        records = find_files(sessions, lambda n: n.startswith("local_") and n.endswith(".json"))
        registry = app / "git-worktrees.json"
        self.app_paths = []
        if present(registry):
            self.app_paths = cached(registry, shape_app)["paths"]
            if self.app_paths and not records:
                raise StateError("the app lists worktrees but has no session records")
        elif present(sessions):
            raise StateError("git-worktrees.json is missing")
        self.session_paths = [p for r in records for p in cached(r, shape_record)["paths"]]
        self.live = []
        for prof in profiles():
            if not present(prof / "sessions"):
                raise StateError("%s has no sessions folder" % prof.name)
            for name in entries(prof / "sessions"):
                f = prof / "sessions" / name
                if not name.endswith(".json"):
                    continue
                try:
                    s = cached(f, shape_live)
                except StateError:
                    if present(f):
                        raise
                    continue  # the session ended while we were reading
                if alive(s["pid"]):
                    self.live.append(s["cwd"])
        self.cwds = process_cwds()

    def blocker(self, path):
        if any(inside(p, path) for p in self.app_paths):
            return "managed by the app"
        if any(inside(p, path) for p in self.session_paths):
            return "linked to a session (use the app's own cleanup)"
        if any(inside(p, path) for p in self.live):
            return "live session"
        if any(inside(p, path) for p in self.cwds):
            return "a process runs there"
        return None


# --- worktrees -----------------------------------------------------------------------------

def find_repos(roots, depth=2):
    found, seen = [], set()

    def walk(d, left):
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        if any(e.name == ".git" and e.is_dir(follow_symlinks=False) for e in entries):
            if canon(d) not in seen:
                seen.add(canon(d))
                found.append(str(d))
            return
        if left <= 0:
            return
        for e in entries:
            if e.name.startswith(".") or e.name in SKIP_DIRS:
                continue
            if e.is_dir(follow_symlinks=False):
                walk(e.path, left - 1)

    for r in roots:
        walk(str(r), depth)
    return sorted(found)


def list_worktrees(repo):
    out = must(git(repo, "worktree", "list", "--porcelain", "-z"), "git worktree list")
    items = []
    for block in out.split("\0\0"):
        fields = {}
        for line in block.split("\0"):
            if line:
                k, _, v = line.partition(" ")
                fields[k] = v
        if "worktree" in fields:
            items.append(fields)
    return items[1:]  # the first one is the main checkout


def github_slug(repo):
    rc, out, _ = git(repo, "remote", "get-url", "origin")
    m = re.search(r"github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", out.strip())
    return "%s/%s" % m.groups() if rc == 0 and m else None


def backed_up(repo, sha):
    rc, out, _ = git(repo, "for-each-ref", "--count=1", "--contains", sha,
                     "--format=%(refname)", "refs/remotes/origin")
    if rc == 0 and out.strip():
        return True
    slug = github_slug(repo)
    if not slug:
        return False
    rc, out, _ = run(["gh", "api", "repos/%s/commits/%s/pulls" % (slug, sha)], timeout=30)
    try:
        return rc == 0 and any(p.get("merged_at") and p["head"]["sha"] == sha
                               for p in json.loads(out))
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def unsafe_ignored(path):
    """First ignored path that a build would not recreate, or None."""
    out = must(git(path, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z"),
               "git ls-files")
    for rel in filter(None, out.split("\0")):
        parts = rel.rstrip("/").split("/")
        full = os.path.join(path, rel.rstrip("/"))
        if os.path.islink(full):
            if parts[-1] in DEPENDENCY_DIRS:
                continue
            return rel
        hit = next((i for i, p in enumerate(parts) if p in REGENERABLE_DIRS), None)
        is_dir = rel.endswith("/")
        if hit is not None and (is_dir or hit < len(parts) - 1):
            if not is_dir:
                if any(p in DEPENDENCY_DIRS for p in parts[:hit + 1]):
                    continue
                if PRECIOUS.match(parts[-1]):
                    return rel
                continue
            def unreadable(e):
                raise e

            for d, dirs, files in os.walk(full, onerror=unreadable):
                # Packages ship their own .env and .pem files, but a repo in there is real work.
                package = not DEPENDENCY_DIRS.isdisjoint(os.path.relpath(d, path).split("/"))
                bad = next((x for x in files + dirs
                            if x == ".git" or (not package and PRECIOUS.match(x))), None)
                if bad:
                    return os.path.relpath(os.path.join(d, bad), path)
        elif is_dir or not REGENERABLE_FILES.match(parts[-1]):
            return rel
    return None


def evaluate(repo, wt, state, days, all_paths, now=None):
    """(None, info) when eligible, else (reason, info)."""
    path = wt["worktree"]
    info = {"repo": repo, "path": path, "sha": wt.get("HEAD"),
            "branch": wt.get("branch", "").replace("refs/heads/", "", 1) or None}
    if "locked" in wt:
        return "locked", info
    if not os.path.isdir(path):
        return "missing", info
    if inside(os.getcwd(), path):
        return "current folder", info
    if any(canon(p) != canon(path) and inside(p, path) for p in all_paths):
        return "contains another worktree", info
    reason = state.blocker(path)
    if reason:
        return reason, info
    try:
        gitdir = must(git(path, "rev-parse", "--absolute-git-dir"), "git rev-parse").strip()
        sha = must(git(path, "rev-parse", "--verify", "HEAD^{commit}"), "git rev-parse").strip()
        info["sha"] = sha
        stamps = [os.path.getmtime(f) for f in
                  (os.path.join(gitdir, n) for n in ("HEAD", "logs/HEAD", "index"))
                  if os.path.exists(f)]
        if not stamps:
            return "unknown age", info
        info["idle_days"] = int(((now or time.time()) - max(stamps)) / DAY)
        if (now or time.time()) - max(stamps) <= days * DAY:
            return "recent", info
        if any(os.path.exists(os.path.join(gitdir, n)) for n in IN_PROGRESS):
            return "operation in progress", info
        if os.path.isdir(os.path.join(gitdir, "modules")):
            return "has submodules", info
        if must(git(path, "status", "--porcelain", "--untracked-files=all",
                    "--ignore-submodules=none"), "git status").strip():
            return "uncommitted changes", info
        listing = must(git(path, "ls-files", "-v"), "git ls-files")
        if any(line[:1].islower() or line[:1] == "S" for line in listing.splitlines()):
            return "files hidden from git status", info
        if any(line.startswith("160000") for line in
               must(git(path, "ls-files", "-s"), "git ls-files").splitlines()):
            return "has submodules", info
        bad = unsafe_ignored(path)
        if bad:
            info["ignored"] = bad
            return "ignored files to keep", info
        if not backed_up(repo, sha):
            return "commits not on the remote", info
    except (StateError, OSError) as e:
        info["error"] = str(e)[:200]
        return "could not check", info
    return None, info


def worktree_scan(args, state):
    eligible, skipped, missing = [], [], []
    for repo in find_repos(args.root):
        try:
            wts = list_worktrees(repo)
        except StateError as e:
            skipped.append({"repo": repo, "path": repo, "reason": "could not check",
                            "error": str(e)})
            continue
        paths = [w["worktree"] for w in wts]
        for wt in wts:
            reason, info = evaluate(repo, wt, state, args.older_than, paths)
            if reason is None:
                info["bytes"] = du(info["path"])
                eligible.append(info)
            elif reason == "missing":
                missing.append(info)
            else:
                info["reason"] = reason
                skipped.append(info)
    eligible.sort(key=lambda i: -(i["bytes"] or 0))
    return {"eligible": eligible, "skipped": skipped, "missing": missing}


def read_plan(path):
    try:
        with open(path, encoding="utf-8") as f:
            plan = json.load(f)
        if plan["apply"] or not 0 <= time.time() - plan["created"] <= PLAN_MAX_AGE:
            raise StateError("--plan needs a dry-run report less than 24 hours old")
        days = plan["older_than"]
        if not isinstance(days, int) or days < MIN_DAYS:
            raise ValueError("older_than")
        # Only the repos and worktrees the dry-run listed, with the age it used.
        repos = {}
        for i in plan["worktrees"]["eligible"]:
            repos.setdefault(i["repo"], set()).add(canon(i["path"]))
        return repos, days
    except (OSError, ValueError, KeyError, TypeError):
        raise StateError("cannot read the dry-run report given in --plan")


def fetch(repo):
    """Refresh refs/remotes/origin and nothing else: no tags, no other refs, no gc."""
    return git(repo, "-c", "fetch.pruneTags=false", "-c", "remote.origin.pruneTags=false",
               "-c", "gc.auto=0", "-c", "maintenance.auto=false", "fetch", "--prune", "--no-tags",
               "--no-recurse-submodules", "--no-write-fetch-head", "--refmap=", "origin",
               "+refs/heads/*:refs/remotes/origin/*", timeout=120)


def apply_repo(repo, allowed, days, limit, result, save):
    mine = [w for w in list_worktrees(repo) if canon(w["worktree"]) in allowed]
    if not mine:
        return
    rc, _, err = fetch(repo)
    if rc != 0:
        result["not_removed"] += [{"repo": repo, "path": w["worktree"], "reason": "could not fetch",
                                   "error": err.strip()[:160]} for w in mine]
        return
    for wt in mine:
        if limit is not None and len(result["removed"]) >= limit:
            return
        # Read again right before removing: things may have moved since the dry-run.
        now = list_worktrees(repo)
        fresh = next((w for w in now if w["worktree"] == wt["worktree"]), None)
        if fresh is None:
            continue
        reason, info = evaluate(repo, fresh, State(), days, [w["worktree"] for w in now])
        if reason:
            result["not_removed"].append(dict(info, reason=reason))
            continue
        info["bytes"] = du(info["path"])
        result["removing"] = info  # on disk first, so an interrupted run can be undone
        save()
        rc, _, err = git(repo, "worktree", "remove", "--", info["path"], timeout=300)
        result["removing"] = None
        if rc == 0:
            result["removed"].append(info)
        else:
            result["not_removed"].append(dict(info, reason="git refused", error=err.strip()[:160]))
        save()


def worktree_apply(args, result, save):
    repos, days = read_plan(args.plan)
    State()  # fail before touching anything
    for repo in sorted(repos):
        if args.limit is not None and len(result["removed"]) >= args.limit:
            return
        try:
            list_worktrees(repo)
        except StateError as e:
            result["not_removed"].append({"repo": repo, "path": repo, "reason": "could not check",
                                          "error": str(e)})
            continue
        apply_repo(repo, repos[repo], days, args.limit, result, save)


# --- caches --------------------------------------------------------------------------------

def commands_running():
    rc, out, err = run(["ps", "-axo", "pid=,command="])
    rows = [line.strip().partition(" ")[::2] for line in out.splitlines()]
    if rc != 0 or str(os.getpid()) not in {r[0] for r in rows}:
        raise StateError("ps failed: %s" % err.strip()[:80])
    return [(int(p), c) for p, c in rows if p.isdigit() and int(p) != os.getpid()]


def open_files():
    _, out, _ = run(["lsof", "-n", "-P", "-u", str(os.getuid()), "-Fpcn"], timeout=120)
    pid, name, rows = "", "", []
    for line in out.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("c"):
            name = line[1:]
        elif line.startswith("n/"):
            rows.append((pid, name, unescape(line[1:])))
    if str(os.getpid()) not in {r[0] for r in rows}:
        raise StateError("lsof did not list this process")
    return rows


def first_user(path, procs, files):
    for pid, cmd in procs:
        if path in cmd:
            return "%s (pid %d)" % (os.path.basename(cmd.split()[0]), pid)
    root = canon(path) + "/"
    for pid, name, f in files:
        if unicodedata.normalize("NFC", f.casefold()).startswith(root):
            return "%s (pid %s)" % (name, pid)
    return None


def cache_dir(cmd):
    rc, out, _ = run(cmd, timeout=30)
    path = out.strip().splitlines()[-1] if rc == 0 and out.strip() else ""
    return path if os.path.isabs(path) and os.path.isdir(path) else None


def cache_plan():
    procs, files = commands_running(), open_files()

    def busy(pattern):
        return next(("%s (pid %d)" % (os.path.basename(c.split()[0]), p) for p, c in procs
                     if c and re.search(pattern, c)), None)

    rows = []

    def add(tool, path, cmd, block, nbytes=None):
        if nbytes is None:  # a cache folder that does not exist yet holds 0 B, not "?"
            nbytes = (du(path) if os.path.isdir(path) else 0) if path else None
        rows.append({"tool": tool, "path": path, "command": cmd, "blocked": block,
                     "bytes": nbytes, "tier": "auto"})

    if shutil.which("npm"):
        base = cache_dir(["npm", "config", "get", "cache"])
        if base:
            add("npm", os.path.join(base, "_cacache"), ["npm", "cache", "clean", "--force"],
                busy(r"(^|/)npm(-cli\.js)? (i|install|ci|update|add)\b"))
    if shutil.which("uv"):
        base = cache_dir(["uv", "cache", "dir"])
        if base:
            add("uv", base, ["uv", "cache", "clean"],
                first_user(base, procs, files) or busy(r"(^|/)(uvx|uv (tool run|run|sync|pip))\b"))
    if shutil.which("pnpm"):
        base = cache_dir(["pnpm", "store", "path"])
        if base:
            add("pnpm", base, ["pnpm", "store", "prune"],
                busy(r"(^|/)pnpm(\.c?js)? (i|install|add|update)\b"))
    if shutil.which("brew"):
        base = cache_dir(["brew", "--cache"])
        if base:
            add("brew", base, ["brew", "cleanup", "--prune=all", "-s"],
                busy(r"Homebrew/brew\.sh|(^|/)brew "),
                brew_would_free())
    pw = os.path.join(str(Path.home()), "Library", "Caches", "ms-playwright")
    if os.path.isdir(pw) and shutil.which("npx") and (du(pw) or 0) > 0:
        add("playwright", pw, ["npx", "--no-install", "playwright", "uninstall", "--all"],
            busy(r"ms-playwright|playwright") or first_user(pw, procs, files))
    return rows


def brew_would_free():
    """`brew cleanup -n` ends with how much it would free; that is the dry-run size."""
    rc, out, _ = run(["brew", "cleanup", "-n", "--prune=all", "-s"], timeout=300)
    m = re.search(r"free approximately ([\d.]+)\s*([KMGT]?)B", out)
    if rc != 0 or not m:
        return None
    mult = {"": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}[m.group(2)]
    return int(float(m.group(1)) * mult)


def cache_apply():
    rows = cache_plan()
    for r in rows:
        if r["blocked"]:
            r["result"] = "skipped"
            continue
        rc, _, err = run(r["command"], timeout=900)
        after = du(r["path"]) if os.path.isdir(r["path"]) else 0
        r["result"] = "done" if rc == 0 else "failed: " + err.strip()[-120:]
        r["after"] = after
    return rows


# --- output --------------------------------------------------------------------------------

class Report:
    """Written through a temporary file, so a half-written report never replaces a good one."""

    def __init__(self, data):
        self.data = data
        folder = Path.home() / ".claude" / "local-cleanup"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = folder / (datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S-%f") + ".json")

    def save(self):
        tmp = str(self.path) + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, str(self.path))


def short(path):
    home = str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def show_worktrees(w):
    total = sum(i["bytes"] or 0 for i in w["eligible"])
    lines = ["Worktrees: %d removable, %s" % (len(w["eligible"]), human(total))]
    for i in w["eligible"][:8]:
        lines.append("  %9s  %s" % (human(i["bytes"]), short(i["path"])))
    if len(w["eligible"]) > 8:
        lines.append("  ... and %d more" % (len(w["eligible"]) - 8))
    for reason, n in Counter(i["reason"] for i in w["skipped"]).most_common(13):
        lines.append("  kept %4d: %s" % (n, reason))
    if w["missing"]:
        lines.append("  %d paths are gone but still registered (left alone)" % len(w["missing"]))
    return lines


def show_caches(rows):
    lines = ["Caches (auto, run with `caches --apply`):"]
    for r in rows:
        state = r.get("result") or ("skip, in use or unsupported" if r["blocked"] else "can clean")
        if r["blocked"]:
            state = "skipped: " + r["blocked"]
        size = human(r["bytes"]) + (" -> " + human(r["after"]) if "after" in r else "")
        lines.append("  %-10s %s  %s" % (r["tool"], size, state))
    return lines


def run_extra(args):
    """`handoffs`, `memory` and `node-modules` live in their own modules (avoids a cycle)."""
    apply = getattr(args, "apply", False)
    report = {"created": time.time(), "command": args.command, "apply": apply}
    report[args.command] = data = {}
    log = Report(report)
    log.save()
    code = 0
    try:
        if args.command == "handoffs":
            import handoffs as mod
            lines = mod.run(apply=apply, out=data)
        elif args.command == "node-modules":
            import deps_cleanup as mod
            report["free_before"] = shutil.disk_usage(str(Path.home())).free
            lines = mod.run(args.root or [str(Path.home())], apply=apply, out=data,
                           without_lockfile=args.without_lockfile)
            report["free_after"] = shutil.disk_usage(str(Path.home())).free
            if apply:
                lines.append("Free: %s -> %s" % (human(report["free_before"]),
                                                 human(report["free_after"])))
        else:
            import memory_check as mod
            lines = mod.run(out=data)
    except Exception as e:  # keeps whatever was already recorded in `data`
        why = str(e) if isinstance(e, StateError) else type(e).__name__
        report["error"] = why
        lines, code = ["%s: stopped, state unclear: %s" % (args.command, why)], 2
        if data.get("written"):
            lines.append("  notes written before the stop: %d" % len(data["written"]))
    log.save()
    print("\n".join(lines[:MAX_LINES - 1]))
    print("Report: %s" % log.path)
    return code


def build_parser():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("scan", "worktrees", "caches"):
        s = sub.add_parser(name)
        if name != "caches":
            s.add_argument("--root", action="append", help="folder with repos (default: home)")
            s.add_argument("--older-than", type=int, metavar="DAYS",
                           help="minimum idle days (default %d, at least %d)" % (
                               DEFAULT_DAYS, MIN_DAYS))
        if name != "scan":
            s.add_argument("--apply", action="store_true", help="really remove")
        if name == "worktrees":
            s.add_argument("--plan", help="dry-run report; required with --apply")
            s.add_argument("--limit", type=int, help="remove at most N")
        if name == "scan":
            s.add_argument("--target-free", metavar="SIZE",
                           help="free space wanted, like 40G: says whether auto actions reach it")
    sub.add_parser("handoffs").add_argument("--apply", action="store_true",
                                            help="write the handoff notes")
    sub.add_parser("memory")
    nm = sub.add_parser("node-modules", help="node_modules folders in local git checkouts")
    nm.add_argument("--root", action="append", help="folder with repos (default: home)")
    nm.add_argument("--apply", action="store_true", help="really remove")
    nm.add_argument("--without-lockfile", action="store_true",
                    help="also remove node_modules with no lockfile (versions may change)")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    reason = supported()
    if reason:
        print("free-local-storage: " + reason)
        return 0
    if args.command in ("handoffs", "memory", "node-modules"):
        return run_extra(args)
    apply = getattr(args, "apply", False)
    if hasattr(args, "older_than"):
        if apply and (args.root or args.older_than is not None):
            parser.error("with --apply, the folders and the age come from --plan")
        args.older_than = DEFAULT_DAYS if args.older_than is None else args.older_than
        if args.older_than < MIN_DAYS:
            parser.error("--older-than must be %d or more" % MIN_DAYS)
        args.root = args.root or [str(Path.home())]
    if getattr(args, "target_free", None):
        try:
            import inventory
            inventory.parse_size(args.target_free)
        except ValueError as e:
            parser.error("--target-free: %s" % e)
    if apply and args.command == "worktrees" and not args.plan:
        parser.error("--apply needs --plan <dry-run report>")
    free = shutil.disk_usage(str(Path.home())).free
    report = {"created": time.time(), "command": args.command, "apply": apply, "free_before": free}
    log = Report(report)
    log.save()
    lines, code = [], 0
    try:
        if args.command in ("scan", "worktrees"):
            if apply:
                r = report["worktrees"] = {"removed": [], "not_removed": [], "removing": None}
                try:
                    worktree_apply(args, r, log.save)
                except StateError as e:
                    report["error"] = str(e)
                    code = 2
                lines.append("Worktrees: %d removed, %s" % (
                    len(r["removed"]), human(sum(i["bytes"] or 0 for i in r["removed"]))))
                for why, n in Counter(i["reason"] for i in r["not_removed"]).most_common(12):
                    lines.append("  kept %4d: %s" % (n, why))
                if code:
                    lines.append("  stopped, state unclear: " + report["error"])
            else:
                report["older_than"] = args.older_than
                report["worktrees"] = worktree_scan(args, State())
                lines += show_worktrees(report["worktrees"])
    except StateError as e:
        report["error"] = str(e)
        lines.append("Worktrees: none can be removed, state unclear: %s" % e)
        code = 2
    try:
        if args.command in ("scan", "caches"):
            report["caches"] = cache_apply() if apply else cache_plan()
            lines += show_caches(report["caches"])
        if args.command == "scan":
            import inventory
            procs = commands_running()
            vms = inventory.vm_rows()
            apps = inventory.app_cache_rows(procs=procs)
            plan = None
            if args.target_free:
                plan = inventory.target_plan(
                    free, inventory.parse_size(args.target_free),
                    [r for r in report.get("caches", []) if not r["blocked"]], vms + apps)
            report["inventory"] = {"vms": vms, "app_caches": apps, "target": plan}
            lines += inventory.show(vms, apps, plan)
    except StateError as e:
        report["cache_error"] = str(e)
        lines.append("Caches: nothing cleaned: %s" % e)
        code = 2
    report["free_after"] = shutil.disk_usage(str(Path.home())).free
    log.save()
    print("\n".join(lines[:MAX_LINES - 3]))
    if apply:
        print("Free: %s -> %s" % (human(free), human(report["free_after"])))
    else:
        print("Free: %s. Dry-run, nothing removed." % human(free))
    print("Report: %s" % log.path)
    return code


if __name__ == "__main__":
    sys.modules.setdefault("local_cleanup", sys.modules[__name__])
    sys.exit(main())
