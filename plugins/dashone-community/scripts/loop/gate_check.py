#!/usr/bin/env python3
"""Checks to run before a lane gate. Read-only; never writes to git or GitHub.

Implements references/lanes.md ("Gates", "Concurrency controls", "Graphify refresh",
"Caching"). Standard library only; Python 3.9+.

Usage
  gate_check.py --lane BRANCH [--base REF] (--owned FILE... | --owned-file JSON) [options]

Checks (each prints PASS or FAIL with evidence)
  freshness      FAIL when the lane is behind its base: `git rev-list --count <lane>..<base>`
                 is not 0 (the count of base commits the lane lacks).
  overlap        FAIL when an open PR from other work touches an owned file. Own PR = the one
                 whose headRefName equals the lane branch (a leading `origin/` is ignored).
                 `--owned` patterns accept `**` globs (matcher imported from lanes.py).
                 Note: `gh pr list` returns at most 100 files per PR.
  graphify-out   FAIL when `git diff --name-only <base>...<lane>` touches `graphify-out/`
                 (a leading `./` is ignored; `../` and other prefixes do not match).
  cache          With --cache-file, the key is sha256("<base_sha>:<lane_sha>") from
                 `git rev-parse`. The key covers only what depends on those two commits:
                 freshness and graphify-out. A key that already PASSED skips those two (SKIP)
                 but the overlap check ALWAYS runs, because open PRs change without either sha
                 moving. SKIP is the overall status when overlap passes; a FAIL exits 1. The
                 key is written only when every check passes; a FAIL is never cached.

Local refs only: the script never fetches. It compares the refs as they are in the local clone,
so run `git fetch origin` first or a stale origin/staging gives a wrong freshness answer.
--lane and --base must not start with "-" (rejected, exit 2).

Defaults and overrides
  --base defaults to origin/staging (lanes branch from and merge to staging; for a repo with an
  approved no-staging exception, pass the default branch). Every external call has a file or
  value override so tests never touch git or gh: --behind-count N, --prs-file (raw
  `gh pr list --state open --json files,headRefName,number`), --diff-file (raw name-only list),
  --base-sha / --lane-sha. --repo-dir sets the directory for git and gh (default .).

Parsing is strict: the gh JSON must be a list of objects with exactly the keys number,
headRefName and files, and `files` a list of objects with a string `path`; the behind count
must be a non-negative integer; else exit 2.

Exit codes
  0  every check passed (or SKIP)
  1  at least one check FAILED
  2  input error (bad JSON or shape, missing owned files, git/gh failure, bad usage)
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "lanes_for_gate_check", Path(__file__).resolve().parent / "lanes.py")
_lanes = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_lanes)
glob_match = _lanes.glob_match

PR_KEYS = {"number", "headRefName", "files"}
GH_ARGS = ["gh", "pr", "list", "--state", "open", "--json", "files,headRefName,number",
           "--limit", "1000"]
SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
CACHE_VERSION = 1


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


def _lane_name(lane):
    return lane[len("origin/"):] if lane.startswith("origin/") else lane


# ---------------------------------------------------------------- parsing

def parse_count(text):
    t = text.strip()
    if not re.fullmatch(r"[0-9]+", t):
        raise InputError("behind count must be a non-negative integer, got %r" % t[:40])
    return int(t)


def parse_sha(text, what):
    t = text.strip()
    if not SHA_RE.match(t):
        raise InputError("%s is not a full git sha: %r" % (what, t[:70]))
    return t


def parse_owned_file(text):
    try:
        data = json.loads(text)
    except ValueError as e:
        raise InputError("owned file is not valid JSON (%s)" % e)
    return _check_owned(data)


def _check_owned(data):
    if not isinstance(data, list) or not all(isinstance(x, str) and x.strip() for x in data):
        raise InputError("owned files must be a JSON list of non-empty path/glob strings")
    return list(data)


def parse_prs(text):
    try:
        data = json.loads(text)
    except ValueError as e:
        raise InputError("PR list is not valid JSON (%s)" % e)
    if not isinstance(data, list):
        raise InputError("PR list must be a JSON list")
    out = []
    for i, pr in enumerate(data):
        if not isinstance(pr, dict):
            raise InputError("PR #%d must be an object" % i)
        if set(pr) != PR_KEYS:
            raise InputError("PR #%d: keys must be exactly %s" % (i, ", ".join(sorted(PR_KEYS))))
        if isinstance(pr["number"], bool) or not isinstance(pr["number"], int):
            raise InputError("PR #%d: 'number' must be an integer" % i)
        if not isinstance(pr["headRefName"], str):
            raise InputError("PR #%d: 'headRefName' must be a string" % i)
        files = pr["files"]
        if not isinstance(files, list) or not all(
                isinstance(f, dict) and isinstance(f.get("path"), str) for f in files):
            raise InputError("PR #%d: 'files' must be a list of objects with a string 'path'" % i)
        out.append({"number": pr["number"], "head": pr["headRefName"],
                    "files": [f["path"] for f in files]})
    return out


def parse_name_list(text):
    return [l.strip() for l in text.splitlines() if l.strip()]


# ---------------------------------------------------------------- checks

def check_freshness(behind, base):
    if behind == 0:
        return {"check": "freshness", "status": "PASS", "evidence": "lane is up to date with %s" % base}
    return {"check": "freshness", "status": "FAIL",
            "evidence": "lane is behind %s by %d commit(s); merge %s into the lane" % (base, behind, base)}


def check_overlap(owned, prs, lane):
    own = _lane_name(lane)
    hits = []
    for pr in prs:
        if pr["head"] == own:
            continue
        files = sorted(f for f in pr["files"] if any(glob_match(p, f) for p in owned))
        if files:
            hits.append((pr["number"], pr["head"], files))
    if not hits:
        return {"check": "overlap", "status": "PASS", "evidence": "no open PR from other work touches an owned file"}
    return {"check": "overlap", "status": "FAIL",
            "evidence": "; ".join("PR %d (%s) touches %s" % (n, h, ", ".join(fs)) for n, h, fs in sorted(hits))}


def _norm_path(name):
    n = name.replace("\\", "/")
    while n.startswith("./"):
        n = n[2:]
    return n


def check_graphify(diff_names):
    bad = sorted(n for n in diff_names
                 if _norm_path(n).startswith("graphify-out/") or _norm_path(n) == "graphify-out")
    if not bad:
        return {"check": "graphify-out", "status": "PASS", "evidence": "diff does not touch graphify-out/"}
    return {"check": "graphify-out", "status": "FAIL",
            "evidence": "lane diff touches graphify-out/: " + ", ".join(bad)}


def cache_key(base_sha, lane_sha):
    return hashlib.sha256(("%s:%s" % (base_sha, lane_sha)).encode("utf-8")).hexdigest()


def load_cache(path):
    if not os.path.exists(path):
        return {"version": CACHE_VERSION, "passed": {}}
    try:
        data = json.loads(_read(path, "cache"))
    except ValueError as e:
        raise InputError("cache file %s is not valid JSON (%s)" % (path, e))
    if not isinstance(data, dict) or not isinstance(data.get("passed"), dict):
        raise InputError("cache file %s must be an object with a 'passed' object" % path)
    return data


def save_cache(path, data):
    d = os.path.dirname(os.path.abspath(path))
    try:
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".gate-cache-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except OSError as e:
        raise InputError("cannot write cache file %s (%s)" % (path, type(e).__name__))


# ---------------------------------------------------------------- external calls

def _git(args, what, repo_dir):
    p = _run(["git"] + args, "git", cwd=repo_dir)
    if p.returncode != 0:
        raise InputError("git %s failed (exit %d); pass the matching override flag or fix the refs"
                         % (what, p.returncode))
    return p.stdout


def behind_text(lane, base, repo_dir):
    return _git(["rev-list", "--count", "%s..%s" % (lane, base)], "rev-list", repo_dir)


def diff_text(lane, base, repo_dir):
    return _git(["diff", "--name-only", "%s...%s" % (base, lane)], "diff", repo_dir)


def sha_text(ref, repo_dir):
    return _git(["rev-parse", "--verify", ref + "^{commit}"], "rev-parse " + ref, repo_dir)


def prs_text(repo_dir):
    p = _run(GH_ARGS, "gh", cwd=repo_dir)
    if p.returncode != 0:
        raise InputError("gh pr list failed (exit %d); pass --prs-file or fix gh auth" % p.returncode)
    return p.stdout


# ---------------------------------------------------------------- main

def run(args):
    owned = list(args.owned or [])
    if args.owned_file:
        owned += parse_owned_file(_read(args.owned_file, "owned"))
    owned = _check_owned(owned) if owned else owned
    if not owned:
        raise InputError("owned files are required: pass --owned FILE... or --owned-file")
    lane, base, rd = args.lane, args.base, args.repo_dir
    for flag, ref in (("--lane", lane), ("--base", base)):
        if not ref.strip() or ref.startswith("-"):
            raise InputError("%s must be a ref name, not an option (got %r)" % (flag, ref[:40]))

    key = None
    cache = None
    if args.cache_file:
        base_sha = parse_sha(args.base_sha, "--base-sha") if args.base_sha else \
            parse_sha(sha_text(base, rd), "base sha")
        lane_sha = parse_sha(args.lane_sha, "--lane-sha") if args.lane_sha else \
            parse_sha(sha_text(lane, rd), "lane sha")
        key = cache_key(base_sha, lane_sha)
        cache = load_cache(args.cache_file)
        if key in cache["passed"]:
            # Freshness and graphify-out depend only on the two shas: cached. Overlap does not.
            prs = parse_prs(_read(args.prs_file, "PR") if args.prs_file else prs_text(rd))
            overlap = check_overlap(owned, prs, lane)
            note = "cached: already passed for base %s + lane %s" % (base_sha[:12], lane_sha[:12])
            checks = [{"check": "freshness", "status": "SKIP", "evidence": note},
                      overlap,
                      {"check": "graphify-out", "status": "SKIP", "evidence": note}]
            return {"status": "SKIP" if overlap["status"] == "PASS" else "FAIL", "key": key,
                    "checks": checks, "evidence": note}

    behind = args.behind_count if args.behind_count is not None else parse_count(behind_text(lane, base, rd))
    if behind < 0:
        raise InputError("--behind-count must be a non-negative integer")
    prs = parse_prs(_read(args.prs_file, "PR") if args.prs_file else prs_text(rd))
    diff = parse_name_list(_read(args.diff_file, "diff") if args.diff_file else diff_text(lane, base, rd))

    checks = [check_freshness(behind, base), check_overlap(owned, prs, lane), check_graphify(diff)]
    ok = all(c["status"] == "PASS" for c in checks)
    if ok and cache is not None:
        cache["version"] = CACHE_VERSION
        cache["passed"][key] = {"lane": lane, "base": base}
        save_cache(args.cache_file, cache)
    return {"status": "PASS" if ok else "FAIL", "key": key, "checks": checks, "evidence": None}


def render_text(res):
    lines = ["%s %s: %s" % (c["status"], c["check"], c["evidence"]) for c in res["checks"]]
    lines.append("gate checks: " + res["status"]
                 + (" (cached checks skipped; overlap re-checked)" if res["status"] == "SKIP" else ""))
    if res["status"] == "SKIP":
        lines.insert(0, "SKIP: " + res["evidence"])
    return "\n".join(lines)


def make_parser():
    p = argparse.ArgumentParser(
        prog="gate_check.py",
        description="Pre-gate checks: freshness, overlap with open PRs, graphify-out, gate cache "
                    "(read-only; never fetches, so run git fetch first; overlap always runs, "
                    "even on a cache hit). Exit codes: 0 pass or skip, 1 a check failed, 2 input error.")
    p.add_argument("--lane", required=True, metavar="BRANCH",
                   help="lane branch (local ref; must not start with '-')")
    p.add_argument("--base", default="origin/staging", metavar="REF",
                   help="base ref (default origin/staging; a repo without staging, an approved "
                        "exception, passes its default branch)")
    p.add_argument("--owned", nargs="+", metavar="FILE", help="owned files or ** globs")
    p.add_argument("--owned-file", metavar="FILE", help="JSON list of owned files or globs")
    p.add_argument("--repo-dir", default=".", metavar="DIR", help="repo for git and gh (default .)")
    p.add_argument("--cache-file", metavar="PATH", help="JSON gate result cache")
    p.add_argument("--behind-count", type=int, metavar="N", help="override git rev-list --count")
    p.add_argument("--prs-file", metavar="FILE", help="raw gh pr list --json output")
    p.add_argument("--diff-file", metavar="FILE", help="raw git diff --name-only output")
    p.add_argument("--base-sha", metavar="SHA", help="override git rev-parse of the base")
    p.add_argument("--lane-sha", metavar="SHA", help="override git rev-parse of the lane")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def main(argv=None):
    try:
        args = make_parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    try:
        res = run(args)
    except InputError as e:
        sys.stderr.write("error: %s\n" % e)
        return 2
    print(json.dumps(res, indent=2) if args.json else render_text(res))
    return 1 if res["status"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
