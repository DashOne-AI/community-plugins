#!/usr/bin/env python3
"""Rebuild unit and lane state from `Unit:` trailers on lane branches and from PRs. Read-only.

Implements references/lanes.md ("Units inside a lane", "Tracking"). Never writes to git,
GitHub or Linear. Standard library only; Python 3.9+.

Subcommand
  status --lanes FILE [--base REF] [--repo-dir DIR] [--git-log-file LANE=FILE ...]
         [--prs-file FILE] [--json]

Inputs
  --lanes FILE         JSON object: lane name -> {"branch": "owner/abc-1-be-api", "units": ["ABC-1"]}
                       (units in plan order). "-" reads stdin.
  --git-log-file L=F   Raw output of `git log <base>..<branch> --format=%H%x1f%B%x1e` for lane L.
                       For a lane whose PR is MERGED the file stands for the FULL log instead
                       (`git log <branch>`, or `git log <base>` when the branch is gone): after a
                       merge `base..branch` is empty, so the trailers are only in the full history.
                       Without it for a lane, the script runs git itself (a branch that does not
                       exist yet counts as no commits).
  --prs-file FILE      Raw output of `gh pr list --json number,state,headRefName,baseRefName,
                       mergedAt,title,url --state all`. Without it, the script runs gh itself.
  --base REF           Base for `git log` (default origin/staging; a repo without staging, an
                       approved exception, passes --base origin/main).
  --repo-dir DIR       Directory for every git and gh call (default `.`). A multi-repo plan runs
                       the script once per repo, each with its own lanes file, base and DIR.

States
  unit   done  its `Unit:` trailer is on its lane branch; todo otherwise.
  lane   merged       a PR with headRefName == branch is MERGED
         in-review    a PR is open
         closed       the PR was closed without merging (not done)
         in-progress  no PR, but the branch carries unit commits
         todo         nothing yet
  A merged lane reads its trailers from the full log; only the lane's own units are considered
  there (other units' trailers in base history are not warnings). Because a squash merge folds the
  branch commits into ONE commit on the base, `Unit:` lines count there anywhere in the body (not
  only in the last paragraph; the subject never counts). In git mode the script also reads the
  commits of the merged PR (`gh pr view N --json commits`), so a squash whose body lost the lines
  still counts when the PR commits carry them; if that call fails it only warns.
  Git mode prefers `origin/<branch>` over a local branch of the same name (a stale local copy
  would hide commits), then falls back to the local branch.
  When a lane has several PRs, merged beats open, and open beats closed.
Warnings (never change a state): a trailer on the branch of a lane the unit does not belong to,
a trailer for a unit in no lane, a merged lane whose unit has no trailer anywhere (the unit stays
todo), and a `gh pr list` result as long as its limit (1000: older PRs may be missing).

Parsing is strict: the gh JSON must be a list of objects with exactly the keys above, else exit 2.

Exit codes
  0  ok
  2  input error (bad JSON or shape, bad file, git/gh failure, bad usage)
"""
import argparse
import json
import re
import subprocess
import sys

PR_KEYS = {"number", "state", "headRefName", "baseRefName", "mergedAt", "title", "url"}
PR_STATES = {"OPEN", "CLOSED", "MERGED"}
PR_LIMIT = 1000
GH_ARGS = ["gh", "pr", "list", "--json", ",".join(sorted(PR_KEYS)), "--state", "all",
           "--limit", str(PR_LIMIT)]
GIT_FORMAT = "--format=%H%x1f%B%x1e"
TRAILER_RE = re.compile(r"^Unit: ([A-Z][A-Z0-9]+-[0-9]+)$")


class InputError(Exception):
    """Bad input; reported on stderr with exit code 2."""


def parse_lanes(data):
    if not isinstance(data, dict) or not data:
        raise InputError("lanes must be a non-empty JSON object: lane -> {branch, units}")
    out, branches, owner = {}, {}, {}
    for lane, v in data.items():
        if not isinstance(v, dict):
            raise InputError("lane %r must be an object with 'branch' and 'units'" % lane)
        extra = set(v) - {"branch", "units"}
        if extra:
            raise InputError("lane %r: unknown key(s): %s" % (lane, ", ".join(sorted(extra))))
        br, units = v.get("branch"), v.get("units")
        if not isinstance(br, str) or not br.strip():
            raise InputError("lane %r: missing or empty 'branch'" % lane)
        if not isinstance(units, list) or not all(isinstance(u, str) and u.strip() for u in units):
            raise InputError("lane %r: 'units' must be a list of unit ids" % lane)
        if br in branches:
            raise InputError("lanes %r and %r share the branch %s" % (branches[br], lane, br))
        branches[br] = lane
        for u in units:
            if u in owner:
                raise InputError("unit %s is listed in lanes %r and %r" % (u, owner[u], lane))
            owner[u] = lane
        out[lane] = {"branch": br, "units": list(units)}
    return out


def parse_git_log(text, anywhere=False):
    """Parse `git log --format=%H%x1f%B%x1e` text into [{"sha", "units": [ids]}].

    Only the trailer block (the last paragraph of the body, never the subject) counts, unless
    anywhere=True (squash-merge commits): then a `Unit:` line anywhere after the subject counts.
    """
    commits = []
    for rec in text.split("\x1e"):
        if not rec.strip():
            continue
        sha, sep, body = rec.partition("\x1f")
        sha = sha.strip()
        if not sep or not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
            raise InputError("git log record without a commit hash and \\x1f separator")
        paras, cur = [], []
        for line in body.splitlines():
            if line.strip():
                cur.append(line.rstrip())
            elif cur:
                paras.append(cur)
                cur = []
        if cur:
            paras.append(cur)
        units = []
        if anywhere:
            candidates = [l for para in paras[1:] for l in para] + paras[0][1:] if paras else []
        else:
            candidates = paras[-1] if len(paras) >= 2 else []
        for line in candidates:
            m = TRAILER_RE.match(line)
            if m and m.group(1) not in units:
                units.append(m.group(1))
        commits.append({"sha": sha, "units": units})
    return commits


def parse_prs(text):
    """Parse the `gh pr list --json` output. Unknown or missing keys, or a non-list, fail."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise InputError("PR data is not valid JSON (%s)" % e)
    if not isinstance(data, list):
        raise InputError("PR data must be a JSON list (gh pr list --json ...)")
    out = []
    for i, p in enumerate(data):
        if not isinstance(p, dict):
            raise InputError("PR #%d must be an object" % i)
        missing, extra = PR_KEYS - set(p), set(p) - PR_KEYS
        if missing or extra:
            raise InputError("PR #%d: unexpected shape (missing: %s; unknown: %s)"
                             % (i, ",".join(sorted(missing)) or "-", ",".join(sorted(extra)) or "-"))
        if p["state"] not in PR_STATES:
            raise InputError("PR #%d: unknown state %r" % (i, p["state"]))
        if isinstance(p["number"], bool) or not isinstance(p["number"], int):
            raise InputError("PR #%d: 'number' must be an integer" % i)
        for k in ("headRefName", "baseRefName", "title", "url"):
            if not isinstance(p[k], str):
                raise InputError("PR #%d: %r must be a string" % (i, k))
        if p["mergedAt"] is not None and not isinstance(p["mergedAt"], str):
            raise InputError("PR #%d: 'mergedAt' must be a string or null" % i)
        out.append(p)
    return out


def _pick_pr(prs):
    for state in ("MERGED", "OPEN", "CLOSED"):
        hits = sorted((p for p in prs if p["state"] == state), key=lambda p: -p["number"])
        if hits:
            return hits[0]
    return None


def build(lanes, logs, prs):
    """lanes: parse_lanes output; logs: lane -> parsed commits; prs: parse_prs output."""
    owner = {u: lane for lane, v in lanes.items() for u in v["units"]}
    warnings, result = [], []
    for lane, v in lanes.items():
        commits = logs.get(lane, [])
        found = []
        for c in commits:
            for u in c["units"]:
                if u not in found:
                    found.append(u)
        pr = _pick_pr([p for p in prs if p["headRefName"] == v["branch"]])
        merged = pr is not None and pr["state"] == "MERGED"
        if merged:
            found = [u for u in found if u in v["units"]]
        for u in found:
            if u not in owner:
                warnings.append("unit %s has a trailer on lane %s (%s) but is in no lane"
                                % (u, lane, v["branch"]))
            elif owner[u] != lane:
                warnings.append("unit %s has a trailer on lane %s (%s) but belongs to lane %s"
                                % (u, lane, v["branch"], owner[u]))
        if merged:
            state = "merged"
        elif pr is not None and pr["state"] == "OPEN":
            state = "in-review"
        elif pr is not None:
            state = "closed"
        elif any(u in v["units"] for u in found):
            state = "in-progress"
        else:
            state = "todo"
        units = [{"id": u, "state": "done" if u in found else "todo"} for u in v["units"]]
        if state == "merged":
            for u in units:
                if u["state"] == "todo":
                    warnings.append("lane %s is merged but unit %s has no trailer on %s or in the base history"
                                    % (lane, u["id"], v["branch"]))
        result.append({
            "lane": lane, "branch": v["branch"], "state": state,
            "pr": None if pr is None else {k: pr[k] for k in ("number", "state", "url")},
            "units": units,
        })
    return {"lanes": result, "warnings": warnings}


def render_text(res):
    lines = []
    for l in res["lanes"]:
        pr = "no PR" if l["pr"] is None else "PR #%d %s" % (l["pr"]["number"], l["pr"]["state"].lower())
        lines.append("%s [%s] %s (%s)" % (l["lane"], l["state"], l["branch"], pr))
        for u in l["units"]:
            lines.append("  %s %s" % (u["id"], u["state"]))
    for w in res["warnings"]:
        lines.append("warning: %s" % w)
    return "\n".join(lines)


def _read(path, what):
    try:
        if path == "-":
            return sys.stdin.read()
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        raise InputError("cannot read %s file %s (%s)" % (what, path, type(e).__name__))


def _run(cmd, what, cwd=None):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, cwd=cwd)
    except OSError as e:
        raise InputError("cannot run %s (%s)" % (cmd[0], type(e).__name__))
    return p


def git_log_text(base, branch, merged=False, cwd=None):
    """Run git for one lane; a branch that does not exist yet yields no commits.

    merged=True reads the full history: `git log <branch>`, or `git log <base>` if the branch
    is gone (the merged trailers are then in the base history).
    """
    if _run(["git", "rev-parse", "--verify", "--quiet", base + "^{commit}"], "git", cwd=cwd).returncode != 0:
        raise InputError("base %s does not exist; pass --base" % base)
    ref = None
    for cand in ("origin/" + branch, branch):
        if _run(["git", "rev-parse", "--verify", "--quiet", cand + "^{commit}"], "git", cwd=cwd).returncode == 0:
            ref = cand
            break
    if ref is None and not merged:
        return ""
    rng = (ref or base) if merged else "%s..%s" % (base, ref)
    p = _run(["git", "log", rng, GIT_FORMAT], "git", cwd=cwd)
    if p.returncode != 0:
        raise InputError("git log failed for %s (exit %d)" % (ref, p.returncode))
    return p.stdout


def pr_commits(number, cwd=None):
    """Commits of a PR from `gh pr view N --json commits`, parsed like a squash body.

    Returns (commits, warning); a failed call gives ([], warning), never an error.
    """
    p = _run(["gh", "pr", "view", str(number), "--json", "commits"], "gh", cwd=cwd)
    if p.returncode != 0:
        return [], "could not read the commits of PR #%d (gh exit %d)" % (number, p.returncode)
    try:
        data = json.loads(p.stdout)
        raw = data["commits"]
        recs = ["%s\x1f%s\n\n%s\x1e" % (c["oid"], c.get("messageHeadline", ""),
                                         c.get("messageBody", "")) for c in raw]
    except (ValueError, KeyError, TypeError):
        return [], "could not parse the commits of PR #%d (unexpected gh output)" % number
    try:
        return parse_git_log("".join(recs), anywhere=True), None
    except InputError:
        return [], "could not parse the commits of PR #%d (unexpected commit data)" % number


def gh_prs_text(cwd=None):
    p = _run(GH_ARGS, "gh", cwd=cwd)
    if p.returncode != 0:
        raise InputError("gh pr list failed (exit %d); pass --prs-file or fix gh auth" % p.returncode)
    return p.stdout


def make_parser():
    p = argparse.ArgumentParser(
        prog="ledger.py",
        description="Rebuild unit and lane state from Unit trailers and PRs (read-only). "
                    "Exit codes: 0 ok, 2 input error.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status", help="print the state of every lane and unit",
                       description="Unit done = trailer on its lane branch; lane merged = PR merged.")
    s.add_argument("--lanes", required=True, metavar="FILE",
                   help='JSON: lane -> {"branch", "units"}; "-" = stdin')
    s.add_argument("--base", default="origin/staging", metavar="REF",
                   help="base ref for git log base..branch (default origin/staging; repos without "
                        "staging, an approved exception, pass --base origin/main)")
    s.add_argument("--repo-dir", default=".", metavar="DIR",
                   help="directory for git and gh (default .); one run per repo in a multi-repo plan")
    s.add_argument("--git-log-file", action="append", default=[], metavar="LANE=FILE",
                   help="raw git log text for a lane (repeatable); default: run git")
    s.add_argument("--prs-file", metavar="FILE",
                   help="raw gh pr list --json output; default: run gh")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def main(argv=None):
    try:
        args = make_parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    try:
        try:
            lanes = parse_lanes(json.loads(_read(args.lanes, "lanes")))
        except ValueError as e:
            raise InputError("lanes file %s is not valid JSON (%s)" % (args.lanes, e))
        files = {}
        for spec in args.git_log_file:
            lane, sep, path = spec.partition("=")
            if not sep or not path:
                raise InputError("--git-log-file expects LANE=FILE, got %r" % spec)
            if lane not in lanes:
                raise InputError("--git-log-file: unknown lane %r" % lane)
            files[lane] = path
        prs = parse_prs(_read(args.prs_file, "PR") if args.prs_file else gh_prs_text(args.repo_dir))
        logs, extra = {}, []
        for lane, v in lanes.items():
            merged_pr = _pick_pr([p for p in prs if p["headRefName"] == v["branch"]])
            merged = merged_pr is not None and merged_pr["state"] == "MERGED"
            text = (_read(files[lane], "git log") if lane in files
                    else git_log_text(args.base, v["branch"], merged, args.repo_dir))
            logs[lane] = parse_git_log(text, anywhere=merged)
            if merged and lane not in files:
                more, warn = pr_commits(merged_pr["number"], args.repo_dir)
                logs[lane] = logs[lane] + more
                if warn:
                    extra.append("lane %s: %s" % (lane, warn))
        res = build(lanes, logs, prs)
        res["warnings"].extend(extra)
        if len(prs) >= PR_LIMIT:
            res["warnings"].append("PR list has %d entries, the gh limit: older PRs may be missing"
                                   % len(prs))
    except InputError as e:
        sys.stderr.write("error: %s\n" % e)
        return 2
    print(json.dumps(res, indent=2) if args.json else render_text(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
