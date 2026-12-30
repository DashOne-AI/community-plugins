#!/usr/bin/env python3
"""Checks to run before a lane gate. Read-only; never writes to git or GitHub.

Implements references/lanes.md ("Gates", "Concurrency controls", "Graphify refresh",
"Caching", "Tracking"). Standard library only; Python 3.9+.

Usage
  gate_check.py --lane BRANCH [--base REF] (--owned FILE... | --owned-file JSON)
                (--parent ID | --no-parent) [options]

Checks (each prints PASS or FAIL with evidence)
  freshness      FAIL when the lane is behind its base: `git rev-list --count <lane>..<base>`
                 is not 0 (the count of base commits the lane lacks).
  overlap        FAIL when an open PR from other work touches an owned file. Own PR = the one
                 whose headRefName equals the lane branch (a leading `origin/` is ignored).
                 `--owned` patterns accept `**` globs (matcher imported from lanes.py).
                 Note: `gh pr list` returns at most 100 files per PR.
  parent-link    Reads the lane PR body. FAIL when it has no line starting `Part of <parent>`
                 (a list item, checkbox or markdown link is fine), or when a closing keyword
                 (close, fix, resolve, complete and their forms) targets the parent, alone or in
                 a comma/"and" list on the same line. IDs match whole. Fenced code, inline code
                 and HTML comments are ignored. --parent is a tracker ID (ABC-10) or a GitHub
                 issue (#12, owner/repo#12); a plan with no parent issue passes --no-parent.
                 Exactly one of the two is required.
  graphify-out   FAIL when `git diff --name-only <base>...<lane>` touches `graphify-out/`
                 (a leading `./` is ignored; `../` and other prefixes do not match).
  cache          With --cache-file, the key is sha256("<base_sha>:<lane_sha>") from
                 `git rev-parse`. The key covers only what depends on those two commits:
                 freshness and graphify-out. A key that already PASSED skips those two (SKIP)
                 but overlap and parent-link ALWAYS run, because open PRs and the PR body change
                 without either sha moving. SKIP is the overall status when both pass; a FAIL
                 exits 1. The key is written only when every check passes; a FAIL is never cached.

Local refs only: the script never fetches. It compares the refs as they are in the local clone,
so run `git fetch origin` first or a stale origin/staging gives a wrong freshness answer.
--lane and --base must not start with "-" (rejected, exit 2).

Defaults and overrides
  --base defaults to origin/staging (lanes branch from and merge to staging; for a repo with an
  approved no-staging exception, pass the default branch). Every external call has a file or
  value override so tests never touch git or gh: --behind-count N, --prs-file (raw
  `gh pr list --state open --json files,headRefName,number`), --body-file (the PR body as
  text; default `gh pr view <lane without origin/> --json body`), --diff-file (raw name-only
  list), --base-sha / --lane-sha. --repo-dir sets the directory for git and gh (default .).

Parsing is strict: the gh JSON must be a list of objects with exactly the keys number,
headRefName and files, and `files` a list of objects with a string `path`; the behind count
must be a non-negative integer; the PR view must be an object with exactly the string key body;
else exit 2.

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

TRACKER_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*-[0-9]+")
GITHUB_ID_RE = re.compile(r"(?P<repo>[\w.-]+/[\w.-]+)?#(?P<number>[0-9]+)")

# What GitHub does not render as text. One alternation, scanned left to right, so whichever of
# a comment, a fence or a code span opens first wins over the ones written inside it.
HIDDEN_RE = re.compile(
    r"(?P<comment><!--.*?-->|^[ \t]*<!--.*\Z)"
    r"|^[ \t>]*(?:(?:[-*+]|[0-9]+[.)])[ \t]+)?(?P<fence>`{3,}(?=[^`\n]*$)|~{3,})[^\n]*$"
    r"(?:.*?^[ \t>]*(?P=fence)[`~]*[ \t]*$|.*\Z)"
    r"|(?<!`)(?P<tick>`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=tick)(?!`)",
    re.M | re.S)

# One issue reference as written after a magic word: markdown link, URL, #12 or tracker ID.
_REF = (r"(?:\[[^\]\n]*\]\([^)\s]*\)|<?https?://[^\s,<>)]+>?"
        r"|(?:[\w.-]+/[\w.-]+)?#[0-9]+|[A-Za-z][A-Za-z0-9]*-[0-9]+)")
_REF_LIST = (r"[*_]*%s[*_]*(?:[ \t]*(?:,[ \t]*(?:and[ \t]+|&[ \t]*)?|and[ \t]+|&[ \t]*)[*_]*%s[*_]*)*"
             % (_REF, _REF))
_SEP = r"[*_]*[ \t]*:?[*_]*[ \t]*"
CLOSING_RE = re.compile(
    r"\b(?:close[sd]?|closing|fix(?:es|ed|ing)?|resolve[sd]?|resolving|complete[sd]?|completing)\b"
    + _SEP + "(?P<refs>" + _REF_LIST + ")", re.I)
PART_OF_RE = re.compile(
    r"^[ \t>]*(?:(?:[-*+]|[0-9]+[.)])[ \t]+)?(?:\[[ xX]\][ \t]+)?[*_]*part[ \t]+of\b"
    + _SEP + "(?P<refs>" + _REF_LIST + ")", re.I | re.M)
REF_RE = re.compile(_REF)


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


def parse_parent(value):
    if not (TRACKER_ID_RE.fullmatch(value) or GITHUB_ID_RE.fullmatch(value)):
        raise InputError("--parent must be a tracker ID (ABC-10) or a GitHub issue (#12, "
                         "owner/repo#12), got %r" % value[:60])
    return value


def parse_body(text):
    try:
        data = json.loads(text)
    except ValueError as e:
        raise InputError("PR view is not valid JSON (%s)" % e)
    if not isinstance(data, dict) or set(data) != {"body"} or not isinstance(data["body"], str):
        raise InputError("PR view must be an object with exactly the string key 'body'")
    return data["body"]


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


def _visible(body):
    def blank(m):
        if m.group("comment") is not None:
            return " "
        # a code span stays as a non-space mark, so the words around it do not join up
        return "\x00" if m.group("tick") is not None else ""
    return HIDDEN_RE.sub(blank, body.replace("\r\n", "\n").replace("\r", "\n"))


def _names_parent(ref, parent, closing):
    """True when the reference `ref` is the parent issue. `closing` also counts the forms that
    could name it (a repo qualifier the parent was given without, or the reverse)."""
    github = GITHUB_ID_RE.fullmatch(parent)
    if not github:
        return re.search(r"(?<![A-Za-z0-9_-])%s(?![A-Za-z0-9_]|-[0-9])" % re.escape(parent),
                         ref, re.I) is not None
    repo, number = github.group("repo"), github.group("number")
    found = [(m.group("repo"), m.group("number")) for m in GITHUB_ID_RE.finditer(ref)]
    found += re.findall(r"github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/([0-9]+)", ref)
    for other_repo, other_number in found:
        if other_number != number:
            continue
        if closing and (not repo or not other_repo):
            return True
        if (other_repo or "").lower() == (repo or "").lower():
            return True
    return False


def _refs_parent(match, parent, closing):
    return any(_names_parent(r, parent, closing) for r in REF_RE.findall(match.group("refs")))


def check_parent_link(body, parent):
    if parent is None:
        return {"check": "parent-link", "status": "PASS", "evidence": "the plan has no parent issue (--no-parent)"}
    text = _visible(body)
    problems = []
    if not any(_refs_parent(m, parent, False) for m in PART_OF_RE.finditer(text)):
        problems.append("the PR body has no `Part of %s` line" % parent)
    closing = [m.group(0).strip() for m in CLOSING_RE.finditer(text) if _refs_parent(m, parent, True)]
    if closing:
        problems.append("the PR body closes the parent: %s" % ", ".join("'%s'" % c for c in closing))
    if problems:
        return {"check": "parent-link", "status": "FAIL", "evidence": "; ".join(problems)}
    return {"check": "parent-link", "status": "PASS",
            "evidence": "the PR body has `Part of %s` and does not close it" % parent}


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


def body_text(lane, repo_dir):
    p = _run(["gh", "pr", "view", _lane_name(lane), "--json", "body"], "gh", cwd=repo_dir)
    if p.returncode != 0:
        raise InputError("gh pr view failed (exit %d); open the lane PR first, pass --body-file or "
                         "fix gh auth" % p.returncode)
    return p.stdout


# ---------------------------------------------------------------- main

def _parent_link(args):
    if args.no_parent:
        return check_parent_link("", None)
    body = _read(args.body_file, "body") if args.body_file else \
        parse_body(body_text(args.lane, args.repo_dir))
    return check_parent_link(body, args.parent)

def run(args):
    owned = list(args.owned or [])
    if args.owned_file:
        owned += parse_owned_file(_read(args.owned_file, "owned"))
    owned = _check_owned(owned) if owned else owned
    if not owned:
        raise InputError("owned files are required: pass --owned FILE... or --owned-file")
    lane, base, rd = args.lane, args.base, args.repo_dir
    for flag, ref in (("--lane", lane), ("--base", base)):
        if not ref.strip() or ref.startswith("-") or _lane_name(ref).startswith("-"):
            raise InputError("%s must be a ref name, not an option (got %r)" % (flag, ref[:40]))
    if args.parent is not None:
        parse_parent(args.parent)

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
            # Freshness and graphify-out depend only on the two shas: cached. The others do not.
            prs = parse_prs(_read(args.prs_file, "PR") if args.prs_file else prs_text(rd))
            overlap = check_overlap(owned, prs, lane)
            link = _parent_link(args)
            note = "cached: already passed for base %s + lane %s" % (base_sha[:12], lane_sha[:12])
            checks = [{"check": "freshness", "status": "SKIP", "evidence": note},
                      overlap,
                      link,
                      {"check": "graphify-out", "status": "SKIP", "evidence": note}]
            passed = overlap["status"] == link["status"] == "PASS"
            return {"status": "SKIP" if passed else "FAIL", "key": key,
                    "checks": checks, "evidence": note}

    behind = args.behind_count if args.behind_count is not None else parse_count(behind_text(lane, base, rd))
    if behind < 0:
        raise InputError("--behind-count must be a non-negative integer")
    prs = parse_prs(_read(args.prs_file, "PR") if args.prs_file else prs_text(rd))
    diff = parse_name_list(_read(args.diff_file, "diff") if args.diff_file else diff_text(lane, base, rd))

    checks = [check_freshness(behind, base), check_overlap(owned, prs, lane), _parent_link(args),
              check_graphify(diff)]
    ok = all(c["status"] == "PASS" for c in checks)
    if ok and cache is not None:
        cache["version"] = CACHE_VERSION
        cache["passed"][key] = {"lane": lane, "base": base}
        save_cache(args.cache_file, cache)
    return {"status": "PASS" if ok else "FAIL", "key": key, "checks": checks, "evidence": None}


def render_text(res):
    lines = ["%s %s: %s" % (c["status"], c["check"], c["evidence"]) for c in res["checks"]]
    lines.append("gate checks: " + res["status"]
                 + (" (cached checks skipped; overlap and parent-link re-checked)" if res["status"] == "SKIP" else ""))
    if res["status"] == "SKIP":
        lines.insert(0, "SKIP: " + res["evidence"])
    return "\n".join(lines)


def make_parser():
    p = argparse.ArgumentParser(
        prog="gate_check.py",
        description="Pre-gate checks: freshness, overlap with open PRs, the PR body's link to the "
                    "parent issue, graphify-out, gate cache (read-only; never fetches, so run git "
                    "fetch first; overlap and parent-link always run, even on a cache hit). Exit "
                    "codes: 0 pass or skip, 1 a check failed, 2 input error.")
    p.add_argument("--lane", required=True, metavar="BRANCH",
                   help="lane branch (local ref; must not start with '-')")
    p.add_argument("--base", default="origin/staging", metavar="REF",
                   help="base ref (default origin/staging; a repo without staging, an approved "
                        "exception, passes its default branch)")
    p.add_argument("--owned", nargs="+", metavar="FILE", help="owned files or ** globs")
    p.add_argument("--owned-file", metavar="FILE", help="JSON list of owned files or globs")
    link = p.add_mutually_exclusive_group(required=True)
    link.add_argument("--parent", metavar="ID",
                      help="parent issue the lane PR body must carry as 'Part of' and never close "
                           "(ABC-10, #12 or owner/repo#12)")
    link.add_argument("--no-parent", action="store_true", help="the plan has no parent issue")
    p.add_argument("--body-file", metavar="FILE",
                   help="PR body text (default: gh pr view of the lane branch)")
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
