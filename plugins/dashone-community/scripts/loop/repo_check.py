#!/usr/bin/env python3
"""Report, for one repo, the facts the lane rules depend on. Read-only.

Implements references/lanes.md ("Branch flow: staging first", "Repos without staging",
"Concurrency controls", "Graphify refresh"). Never writes to git, GitHub or the repo.
Standard library only; Python 3.9+; no PyYAML.

Usage
  repo_check.py [--repo-dir DIR] [--ls-remote-file FILE] [--rulesets-file FILE] [--json]

Reports
  staging       whether a `staging` branch exists on origin. Parsed from the raw output of
                `git ls-remote --heads origin` (--ls-remote-file, or the script runs git in
                --repo-dir). If git cannot answer, the value is null ("unknown"), not a failure.
  previews      "likely" when a workflow triggered by pull_request, or by push without a
                `branches` filter (or with a wildcard one), mentions vercel, netlify, preview
                or deploy, or when vercel.json / netlify.toml sits at the repo root. It is a
                heuristic: it names its evidence and never claims certainty.
  merge_queue   workflows triggered by `merge_group`; with --rulesets-file also an active
                ruleset with a rule of type `merge_queue`. The file must carry the rules, so it is
                NOT the output of the list endpoint `gh api repos/{owner}/{repo}/rulesets`
                (that returns summaries without `rules`; such a file exits 2). Use either:
                  - `gh api repos/{owner}/{repo}/rulesets/{id}` for each id (one object, or a
                    JSON list of those objects), or
                  - `gh api repos/{owner}/{repo}/rules/branches/staging` (the rules that apply
                    to a branch: a list of rule objects with `type` and `ruleset_id`; all count
                    as active).
                Only `name`, `enforcement` and `rules[].type` (or `type`/`ruleset_id`) are read.
  concurrency   workflows declaring `concurrency:` at the top level or in a job, with the group
                expression (a shorthand `concurrency: group-name` is the group).
  path_filters  workflows whose on.push / on.pull_request / on.pull_request_target use
                `paths:` or `paths-ignore:`.
  graphify      `graphify-out/graph.json` present; a refresh workflow installed (a file named
                *graphify* or containing `graphify update`).
  gaps          what is missing, as setup gaps (no staging, previews likely, workflows without
                concurrency, no path filters, graphify repo without the refresh workflow).

Workflow scanner (not a YAML parser)
  Reads `.github/workflows/*.yml|*.yaml` with a line-based, indentation-aware scanner that
  understands: comments, block mappings, block sequences of scalars (also at the same indent
  as their key), single-line flow lists and maps (`on: [push, pull_request]`,
  `concurrency: {group: x, cancel-in-progress: true}`), quoted keys and values, and block
  scalars (`run: |`, skipped). Not supported: anchors, multi-line flow collections, mappings
  inside sequence items (their content is skipped, which does not matter for the keys above).
  A file it cannot make sense of is listed under `warnings`; it never raises.

Exit codes
  0  report produced (always, even with gaps)
  2  input error (bad directory, unreadable or malformed input file, bad usage)
"""
import argparse
import json
import os
import re
import subprocess
import sys

PREVIEW_WORDS = ("vercel", "netlify", "preview", "deploy")
PREVIEW_CONFIGS = ("vercel.json", "netlify.toml")
FILTER_EVENTS = ("push", "pull_request", "pull_request_target")
GRAPH_PATH = os.path.join("graphify-out", "graph.json")


class InputError(Exception):
    """Bad input; reported on stderr with exit code 2."""


# ---------------------------------------------------------------- minimal YAML scanner

def _strip_comment(line):
    """Drop a trailing ` # comment` that is not inside quotes; keep `#` inside values."""
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _unquote(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    return s


def _split_key(text):
    """Split `key: value` (key may be quoted). Return (key, rest) or None if no mapping colon."""
    quote = None
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"" and i == 0:
            quote = ch
        elif ch == ":" and (i + 1 == len(text) or text[i + 1] in " \t"):
            return _unquote(text[:i]), text[i + 1:].strip()
    return None


def _parse_flow(s):
    """Parse a single-line flow list/map/scalar. Raises ValueError when it is not well formed."""
    pos = [0]

    def ws():
        while pos[0] < len(s) and s[pos[0]] in " \t":
            pos[0] += 1

    def scalar(stops):
        ws()
        start = pos[0]
        if pos[0] < len(s) and s[pos[0]] in "'\"":
            q = s[pos[0]]
            pos[0] += 1
            while pos[0] < len(s) and s[pos[0]] != q:
                pos[0] += 1
            if pos[0] >= len(s):
                raise ValueError("unterminated quote")
            pos[0] += 1
            return s[start + 1:pos[0] - 1]
        while pos[0] < len(s) and s[pos[0]] not in stops:
            pos[0] += 1
        return s[start:pos[0]].strip()

    def value():
        ws()
        if pos[0] >= len(s):
            raise ValueError("unexpected end")
        if s[pos[0]] == "[":
            pos[0] += 1
            out = []
            ws()
            if pos[0] < len(s) and s[pos[0]] == "]":
                pos[0] += 1
                return out
            while True:
                out.append(value())
                ws()
                if pos[0] >= len(s):
                    raise ValueError("unterminated list")
                c = s[pos[0]]
                pos[0] += 1
                if c == "]":
                    return out
                if c != ",":
                    raise ValueError("bad list")
        if s[pos[0]] == "{":
            pos[0] += 1
            out = {}
            ws()
            if pos[0] < len(s) and s[pos[0]] == "}":
                pos[0] += 1
                return out
            while True:
                key = scalar(":,}")
                ws()
                if pos[0] < len(s) and s[pos[0]] == ":":
                    pos[0] += 1
                    out[key] = value()
                else:
                    out[key] = None
                ws()
                if pos[0] >= len(s):
                    raise ValueError("unterminated map")
                c = s[pos[0]]
                pos[0] += 1
                if c == "}":
                    return out
                if c != ",":
                    raise ValueError("bad map")
        return scalar(",]}")

    v = value()
    ws()
    if pos[0] != len(s):
        raise ValueError("trailing text")
    return v


def _inline_value(raw):
    raw = raw.strip()
    if raw[:1] in ("[", "{"):
        try:
            return _parse_flow(raw)
        except ValueError:
            return raw
    return _unquote(raw)


def _prepare(text):
    """Return [(indent, content)] without blank lines and comments."""
    out = []
    for line in text.splitlines():
        line = line.replace("\t", "  ").rstrip()
        stripped = _strip_comment(line).rstrip()
        if not stripped.strip() or stripped.strip() in ("---", "..."):
            continue
        out.append((len(stripped) - len(stripped.lstrip(" ")), stripped.strip()))
    return out


def _skip_deeper(lines, i, indent):
    while i < len(lines) and lines[i][0] > indent:
        i += 1
    return i


def _block(lines, i, indent):
    """Parse the block starting at lines[i] (whose indent is `indent`). Return (value, next i)."""
    if lines[i][1].startswith("- ") or lines[i][1] == "-":
        items = []
        while i < len(lines) and lines[i][0] == indent and (
                lines[i][1].startswith("- ") or lines[i][1] == "-"):
            rest = lines[i][1][1:].strip()
            i += 1
            items.append(_inline_value(rest) if rest else None)
            i = _skip_deeper(lines, i, indent)
        return items, i
    mapping = {}
    while i < len(lines) and lines[i][0] == indent:
        kv = _split_key(lines[i][1])
        i += 1
        if kv is None:
            continue
        key, rest = kv
        if rest[:1] in ("|", ">"):
            mapping[key] = ""
            i = _skip_deeper(lines, i, indent)
        elif rest:
            mapping[key] = _inline_value(rest)
        elif i < len(lines) and (lines[i][0] > indent or (
                lines[i][0] == indent and (lines[i][1].startswith("- ") or lines[i][1] == "-"))):
            mapping[key], i = _block(lines, i, lines[i][0])
        else:
            mapping[key] = None
    return mapping, i


def parse_yaml_subset(text):
    """Parse the supported YAML subset into dicts, lists and strings. Never raises."""
    lines = _prepare(text)
    if not lines:
        return {}
    try:
        value, i = _block(lines, 0, lines[0][0])
    except (IndexError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def workflow_events(doc):
    """Return {event: config dict} from the `on` key (also `"on"` and the YAML 1.1 `true`)."""
    raw = None
    for k in ("on", "true", "True"):
        if k in doc:
            raw = doc[k]
            break
    if isinstance(raw, str):
        return {raw: {}} if raw else {}
    if isinstance(raw, list):
        return {e: {} for e in raw if isinstance(e, str) and e}
    if isinstance(raw, dict):
        return {e: (c if isinstance(c, dict) else {}) for e, c in raw.items()}
    return {}


def _concurrency_entry(file, scope, value):
    if isinstance(value, str) and value:
        return {"file": file, "scope": scope, "group": value, "cancel_in_progress": None}
    if isinstance(value, dict):
        cancel = value.get("cancel-in-progress")
        return {"file": file, "scope": scope, "group": value.get("group") or "",
                "cancel_in_progress": cancel if isinstance(cancel, str) else None}
    return None


def workflow_concurrency(file, doc):
    out = []
    top = _concurrency_entry(file, "workflow", doc.get("concurrency"))
    if top:
        out.append(top)
    jobs = doc.get("jobs")
    if isinstance(jobs, dict):
        for name, job in jobs.items():
            if isinstance(job, dict):
                e = _concurrency_entry(file, "job:%s" % name, job.get("concurrency"))
                if e:
                    out.append(e)
    return out


def _strip_text(text):
    return "\n".join(_strip_comment(l) for l in text.splitlines())


def _push_counts(config):
    br = config.get("branches")
    if br is None:
        return True
    items = br if isinstance(br, list) else [br]
    return any(isinstance(b, str) and "*" in b for b in items)


def preview_evidence(events, text):
    triggers = ("pull_request" in events or "pull_request_target" in events
                or ("push" in events and _push_counts(events["push"])))
    if not triggers:
        return []
    low = _strip_text(text).lower()
    return [w for w in PREVIEW_WORDS if w in low]


def has_filters(events):
    found = []
    for ev in FILTER_EVENTS:
        cfg = events.get(ev)
        if isinstance(cfg, dict):
            for k in ("paths", "paths-ignore"):
                if cfg.get(k):
                    found.append("%s.%s" % (ev, k))
    return found


# ---------------------------------------------------------------- git and rulesets

def _run(cmd, what, cwd=None):
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, cwd=cwd)
    except OSError as e:
        raise InputError("cannot run %s (%s)" % (cmd[0], type(e).__name__))


def parse_ls_remote(text):
    """Return the set of branch names from raw `git ls-remote --heads` output."""
    branches = set()
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        sha, sep, ref = line.partition("\t")
        if not sep or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha.strip()) \
                or not ref.startswith("refs/heads/"):
            raise InputError("ls-remote output line %d is not '<sha><TAB>refs/heads/<name>'" % n)
        branches.add(ref[len("refs/heads/"):].strip())
    return branches


def staging_status(repo_dir, ls_remote_file):
    if ls_remote_file:
        branches = parse_ls_remote(_read(ls_remote_file, "ls-remote"))
        return {"exists": "staging" in branches, "source": "ls-remote-file"}
    p = _run(["git", "ls-remote", "--heads", "origin"], "git", cwd=repo_dir)
    if p.returncode != 0:
        return {"exists": None, "source": "git ls-remote failed (exit %d); unknown" % p.returncode}
    return {"exists": "staging" in parse_ls_remote(p.stdout), "source": "git ls-remote"}


def parse_rulesets(text):
    """Return names of active rulesets that carry a merge_queue rule."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise InputError("rulesets file is not valid JSON (%s)" % e)
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise InputError("rulesets JSON must be a list of rulesets or one ruleset object")
    names = []
    for i, rs in enumerate(data):
        if not isinstance(rs, dict):
            raise InputError("rulesets entry #%d must be an object" % i)
        if "type" in rs and "ruleset_id" in rs and "rules" not in rs:  # rules/branches/<branch>
            if not isinstance(rs["type"], str):
                raise InputError("rulesets entry #%d: 'type' must be a string" % i)
            if rs["type"] == "merge_queue":
                names.append("ruleset %s" % rs["ruleset_id"])
            continue
        if "rules" not in rs:
            raise InputError(
                "rulesets entry #%d has no 'rules': the list endpoint omits them; pass "
                "`gh api repos/{owner}/{repo}/rulesets/{id}` per ruleset or "
                "`gh api repos/{owner}/{repo}/rules/branches/<branch>`" % i)
        rules = rs["rules"]
        if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
            raise InputError("rulesets entry #%d: 'rules' must be a list of objects" % i)
        enforcement = rs.get("enforcement", "active")
        if not isinstance(enforcement, str):
            raise InputError("rulesets entry #%d: 'enforcement' must be a string" % i)
        if enforcement == "active" and any(r.get("type") == "merge_queue" for r in rules):
            names.append(str(rs.get("name") or "ruleset #%d" % i))
    return names


def _read(path, what):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        raise InputError("cannot read %s file %s (%s)" % (what, path, type(e).__name__))
    except UnicodeDecodeError:
        raise InputError("%s file %s is not UTF-8 text" % (what, path))


# ---------------------------------------------------------------- report

def check_repo(repo_dir, ls_remote_file=None, rulesets_file=None):
    if not os.path.isdir(repo_dir):
        raise InputError("--repo-dir %s is not a directory" % repo_dir)
    wf_dir = os.path.join(repo_dir, ".github", "workflows")
    names = sorted(n for n in os.listdir(wf_dir) if n.endswith((".yml", ".yaml"))) \
        if os.path.isdir(wf_dir) else []

    preview, queue, conc, filters, warnings = [], [], [], [], []
    graphify_wf, ci_without_conc = [], []
    for name in names:
        rel = ".github/workflows/" + name
        try:
            text = _read(os.path.join(wf_dir, name), "workflow")
        except InputError as e:
            warnings.append(str(e))
            continue
        doc = parse_yaml_subset(text)
        events = workflow_events(doc)
        if not events:
            warnings.append("%s: no `on:` triggers recognised" % rel)
        words = preview_evidence(events, text)
        if words:
            preview.append({"file": rel, "kind": "workflow", "matched": words})
        if "merge_group" in events:
            queue.append({"file": rel, "kind": "workflow", "trigger": "merge_group"})
        found = workflow_concurrency(rel, doc)
        conc.extend(found)
        pf = has_filters(events)
        if pf:
            filters.append({"file": rel, "filters": pf})
        if "graphify" in name.lower() or "graphify update" in _strip_text(text):
            graphify_wf.append(rel)
        if not found and ("push" in events or "pull_request" in events
                          or "pull_request_target" in events):
            ci_without_conc.append(rel)
    for cfg in PREVIEW_CONFIGS:
        if os.path.isfile(os.path.join(repo_dir, cfg)):
            preview.append({"file": cfg, "kind": "config", "matched": []})

    if rulesets_file:
        for n in parse_rulesets(_read(rulesets_file, "rulesets")):
            queue.append({"file": rulesets_file, "kind": "ruleset", "trigger": "merge_queue: " + n})

    staging = staging_status(repo_dir, ls_remote_file)
    graph = os.path.isfile(os.path.join(repo_dir, GRAPH_PATH))
    graphify = {"present": graph, "refresh_workflow": bool(graphify_wf),
                "evidence": graphify_wf}

    gaps = []
    if staging["exists"] is False:
        gaps.append("no staging branch: needs the approved exception in lanes.md")
    if preview:
        gaps.append("lane branches likely build previews (%s)" % ", ".join(e["file"] for e in preview))
    if ci_without_conc:
        gaps.append("workflows without concurrency: " + ", ".join(ci_without_conc))
    if names and not filters:
        gaps.append("no workflow filters by paths")
    if graph and not graphify_wf:
        gaps.append("graphify repo without the refresh workflow")
    return {
        "repo_dir": repo_dir,
        "workflows": [".github/workflows/" + n for n in names],
        "staging": staging,
        "previews": {"likely": bool(preview), "evidence": preview},
        "merge_queue": {"detected": bool(queue), "evidence": queue},
        "concurrency": conc,
        "path_filters": filters,
        "graphify": graphify,
        "gaps": gaps,
        "warnings": warnings,
    }


def render_text(r):
    s = r["staging"]["exists"]
    lines = ["staging: " + {True: "yes", False: "NO", None: "unknown"}[s]
             + " (%s)" % r["staging"]["source"]]
    p = r["previews"]
    lines.append("previews on lane branches: " + ("likely" if p["likely"] else "not detected")
                 + "".join("\n  - %s (%s%s)" % (e["file"], e["kind"],
                                                ": " + ", ".join(e["matched"]) if e["matched"] else "")
                           for e in p["evidence"]))
    q = r["merge_queue"]
    lines.append("merge queue: " + ("detected" if q["detected"] else "not detected")
                 + "".join("\n  - %s (%s)" % (e["file"], e["trigger"]) for e in q["evidence"]))
    lines.append("concurrency groups: %d" % len(r["concurrency"]))
    for c in r["concurrency"]:
        lines.append("  - %s %s: %s%s" % (c["file"], c["scope"], c["group"] or "(none)",
                                          " (cancel-in-progress: %s)" % c["cancel_in_progress"]
                                          if c["cancel_in_progress"] is not None else ""))
    lines.append("path filters: %d workflow(s)" % len(r["path_filters"]))
    for f in r["path_filters"]:
        lines.append("  - %s: %s" % (f["file"], ", ".join(f["filters"])))
    g = r["graphify"]
    lines.append("graphify: graph.json %s; refresh workflow %s"
                 % ("present" if g["present"] else "absent",
                    "installed" if g["refresh_workflow"] else "not installed"))
    lines.append("gaps:" + (" none" if not r["gaps"] else ""))
    lines.extend("  - " + g_ for g_ in r["gaps"])
    for w in r["warnings"]:
        lines.append("warning: " + w)
    return "\n".join(lines)


def make_parser():
    p = argparse.ArgumentParser(
        prog="repo_check.py",
        description="Report staging, previews, merge queue, concurrency, path filters and graphify "
                    "status of a repo (read-only). Exit codes: 0 report, 2 input error.")
    p.add_argument("--repo-dir", default=".", metavar="DIR", help="repo root (default .)")
    p.add_argument("--ls-remote-file", metavar="FILE",
                   help="raw `git ls-remote --heads origin` output; default: run git")
    p.add_argument("--rulesets-file", metavar="FILE",
                   help="JSON with the rules: `gh api repos/{owner}/{repo}/rulesets/{id}` (per ruleset) or "
                        "`.../rules/branches/<branch>`; the list endpoint has no rules and exits 2")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def main(argv=None):
    try:
        args = make_parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    try:
        res = check_repo(args.repo_dir, args.ls_remote_file, args.rulesets_file)
    except InputError as e:
        sys.stderr.write("error: %s\n" % e)
        return 2
    print(json.dumps(res, indent=2) if args.json else render_text(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
