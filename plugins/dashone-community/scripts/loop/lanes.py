#!/usr/bin/env python3
"""Propose lanes from owned files and derive lane `after:` edges from unit dependencies.

Implements the rules in references/lanes.md ("Lane kinds", "When a change gets its own lane").
Standard library only; Python 3.9+. Input is JSON only (no YAML parser is bundled).

Inputs
  --path-map FILE   JSON object: lane name -> list of glob patterns, e.g.
                    {"fe": ["apps/web/**"], "be-api": ["services/api/**"], "infra": ["infra/**"]}
  --units FILE      JSON list of units: {"id": "ABC-1", "owned": ["paths..."],
                    "depends_on": ["ABC-0"], "isolate": 1..6 or a rule name (optional)}
                    Use "-" to read from stdin (only one of the two files may be "-").

Subcommands
  propose           Assign every unit to a lane; print lane -> units, in dependency order.
  edges             Print the lane edges ("A after B") derived from unit depends_on.
  Both accept --default-lane NAME (home for files matching no pattern) and --json.

Glob syntax: segments split on "/"; "*", "?" and "[...]" match within one segment; "**" as a
whole segment matches zero or more segments. Patterns are anchored at the repo root. A file
matching several lanes goes to the first lane in path-map order.

A unit with `isolate` gets its own lane, named after its id (lowercased), with the rule
recorded; its owned files are not matched against the path map.

Exit codes
  0  ok
  1  cycle in the unit graph or the lane graph (named in order, e.g. "cycle: be-api -> fe -> be-api")
  2  input error (bad JSON or shape, unknown dependency, unmatched file, unit spanning lanes,
     bad usage)
"""
import argparse
import fnmatch
import json
import re
import sys

ISOLATION_RULES = {
    1: "migration-or-backfill",
    2: "new-external-system",
    3: "own-tests-or-environment",
    4: "own-flag-or-release",
    5: "other-repo",
    6: "independent-rollback",
}
_RULE_BY_NAME = {v: k for k, v in ISOLATION_RULES.items()}


class InputError(Exception):
    """Bad input; reported on stderr with exit code 2."""


class CycleError(Exception):
    """A dependency cycle; `path` lists the nodes in order, first node repeated at the end."""

    def __init__(self, kind, path):
        self.kind = kind
        self.path = path
        Exception.__init__(self, "%s cycle: %s" % (kind, " -> ".join(path)))


def _norm(path):
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.strip("/")


def glob_match(pattern, path):
    """Match a repo-relative path against a glob where "**" spans directories."""
    pat = [s for s in _norm(pattern).split("/") if s != ""]
    segs = [s for s in _norm(path).split("/") if s != ""]
    memo = {}

    def rec(i, j):
        key = (i, j)
        if key in memo:
            return memo[key]
        if i == len(pat):
            res = j == len(segs)
        elif pat[i] == "**":
            res = rec(i + 1, j) or (j < len(segs) and rec(i, j + 1))
        elif j == len(segs):
            res = False
        else:
            res = fnmatch.fnmatchcase(segs[j], pat[i]) and rec(i + 1, j + 1)
        memo[key] = res
        return res

    return rec(0, 0)


def _is_str_list(v):
    return isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)


def parse_path_map(data):
    if not isinstance(data, dict) or not data:
        raise InputError("path map must be a non-empty JSON object: lane name -> list of globs")
    out = {}
    for lane, pats in data.items():
        if not isinstance(lane, str) or not lane.strip():
            raise InputError("path map: lane names must be non-empty strings")
        if not _is_str_list(pats) or not pats:
            raise InputError("path map: lane %r must map to a non-empty list of glob strings" % lane)
        out[lane] = list(pats)
    return out


def _parse_isolate(uid, v):
    if isinstance(v, bool):
        raise InputError("unit %s: isolate must be a rule number 1-6 or a rule name" % uid)
    if isinstance(v, int):
        if v not in ISOLATION_RULES:
            raise InputError("unit %s: isolate %d is not a rule (1-6)" % (uid, v))
        return v
    if isinstance(v, str):
        if v.isdigit() and int(v) in ISOLATION_RULES:
            return int(v)
        if v in _RULE_BY_NAME:
            return _RULE_BY_NAME[v]
        raise InputError("unit %s: isolate %r is not a rule (numbers 1-6 or one of: %s)"
                         % (uid, v, ", ".join(sorted(_RULE_BY_NAME))))
    raise InputError("unit %s: isolate must be a rule number 1-6 or a rule name" % uid)


def parse_units(data):
    if not isinstance(data, list) or not data:
        raise InputError("units must be a non-empty JSON list of unit objects")
    units, seen = [], set()
    for i, u in enumerate(data):
        if not isinstance(u, dict):
            raise InputError("unit #%d must be an object" % i)
        uid = u.get("id")
        if not isinstance(uid, str) or not uid.strip():
            raise InputError("unit #%d: missing or non-string 'id'" % i)
        if uid in seen:
            raise InputError("duplicate unit id %s" % uid)
        seen.add(uid)
        extra = set(u) - {"id", "owned", "depends_on", "isolate"}
        if extra:
            raise InputError("unit %s: unknown key(s): %s" % (uid, ", ".join(sorted(extra))))
        owned = u.get("owned", [])
        if not _is_str_list(owned):
            raise InputError("unit %s: 'owned' must be a list of path strings" % uid)
        deps = u.get("depends_on", [])
        if not _is_str_list(deps):
            raise InputError("unit %s: 'depends_on' must be a list of unit ids" % uid)
        rule = _parse_isolate(uid, u["isolate"]) if u.get("isolate") is not None else None
        units.append({"id": uid, "owned": list(owned), "depends_on": list(deps), "isolate": rule})
    ids = {u["id"] for u in units}
    for u in units:
        for d in u["depends_on"]:
            if d not in ids:
                raise InputError("unit %s depends on unknown unit %s" % (u["id"], d))
    return units


def _slug(uid):
    return re.sub(r"[^a-z0-9]+", "-", uid.lower()).strip("-")


def assign(units, path_map, default_lane=None):
    """Return {unit id: lane}, {lane: rule number} for isolated lanes."""
    taken = set(path_map)
    if default_lane:
        taken.add(default_lane)
    lane_of, isolated = {}, {}
    for u in units:
        if u["isolate"] is not None:
            lane = _slug(u["id"])
            if not lane or lane in taken or lane in isolated:
                raise InputError("unit %s: isolated lane name %r collides with another lane"
                                 % (u["id"], lane))
            isolated[lane] = u["isolate"]
            lane_of[u["id"]] = lane
            continue
        if not u["owned"] and not default_lane:
            raise InputError("unit %s owns no files; list them or pass --default-lane" % u["id"])
        lanes, unmatched = [], []
        for f in u["owned"]:
            hit = next((l for l, pats in path_map.items()
                        if any(glob_match(p, f) for p in pats)), None)
            if hit is None:
                unmatched.append(f)
            elif hit not in lanes:
                lanes.append(hit)
        if unmatched and not default_lane:
            raise InputError("unit %s: files match no lane: %s (add a pattern or pass --default-lane)"
                             % (u["id"], ", ".join(unmatched)))
        if unmatched and default_lane not in lanes:
            lanes.append(default_lane)
        if not lanes:
            lanes = [default_lane]
        if len(lanes) > 1:
            raise InputError("unit %s spans several lanes (%s); split the unit or isolate it"
                             % (u["id"], ", ".join(lanes)))
        lane_of[u["id"]] = lanes[0]
    return lane_of, isolated


def find_cycle(nodes, edges):
    """edges: node -> iterable of nodes it points to. Return a cycle as a list (first == last) or None."""
    state, stack = {}, []

    def visit(n):
        state[n] = 1
        stack.append(n)
        for m in sorted(edges.get(n, ())):
            if state.get(m) == 1:
                return stack[stack.index(m):] + [m]
            if m not in state:
                found = visit(m)
                if found:
                    return found
        stack.pop()
        state[n] = 2
        return None

    for n in nodes:
        if n not in state:
            found = visit(n)
            if found:
                return found
    return None


def unit_graph(units):
    return {u["id"]: set(u["depends_on"]) for u in units}


def lane_edges(units, lane_of):
    """Map lane -> set of lanes it comes after. Intra-lane dependencies are ignored."""
    edges = {}
    for u in units:
        for d in u["depends_on"]:
            a, b = lane_of[u["id"]], lane_of[d]
            if a != b:
                edges.setdefault(a, set()).add(b)
    return edges


def lane_order(lanes, edges):
    """Stable topological order: a lane comes after the lanes it depends on."""
    done, order = set(), []
    remaining = list(lanes)
    while remaining:
        for l in remaining:
            if edges.get(l, set()) <= done:
                order.append(l)
                done.add(l)
                remaining.remove(l)
                break
    return order


def build(units, path_map, default_lane=None):
    """Full pipeline. Raises InputError or CycleError."""
    cyc = find_cycle([u["id"] for u in units], unit_graph(units))
    if cyc:
        raise CycleError("unit", cyc)
    lane_of, isolated = assign(units, path_map, default_lane)
    lanes = [l for l in path_map] + ([default_lane] if default_lane else []) + list(isolated)
    lanes = [l for l in lanes if l in set(lane_of.values())]
    edges = lane_edges(units, lane_of)
    cyc = find_cycle(lanes, edges)
    if cyc:
        raise CycleError("lane", cyc)
    ordered = lane_order(lanes, edges)
    members = {l: [u["id"] for u in units if lane_of[u["id"]] == l] for l in ordered}
    return {
        "lanes": [
            {"lane": l, "units": members[l],
             "isolated_rule": (ISOLATION_RULES[isolated[l]] if l in isolated else None),
             "isolated_rule_number": isolated.get(l),
             "after": sorted(edges.get(l, set()))}
            for l in ordered
        ],
        "edges": [{"lane": l, "after": sorted(edges[l])} for l in ordered if edges.get(l)],
    }


def _load(path, what):
    try:
        if path == "-":
            return json.load(sys.stdin)
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except OSError as e:
        raise InputError("cannot read %s file %s (%s)" % (what, path, type(e).__name__))
    except ValueError as e:
        raise InputError("%s file %s is not valid JSON (%s)" % (what, path, e))


def _text_propose(res):
    lines = []
    for l in res["lanes"]:
        tag = " [isolated: rule %d, %s]" % (l["isolated_rule_number"], l["isolated_rule"]) \
            if l["isolated_rule"] else ""
        lines.append("%s%s: %s" % (l["lane"], tag, ", ".join(l["units"])))
    return "\n".join(lines)


def _text_edges(res):
    if not res["edges"]:
        return "no lane edges"
    return "\n".join("%s after %s" % (e["lane"], ", ".join(e["after"])) for e in res["edges"])


def make_parser():
    p = argparse.ArgumentParser(
        prog="lanes.py",
        description="Propose lanes and derive lane edges. Input is JSON only (no YAML). "
                    "Exit codes: 0 ok, 1 cycle, 2 input error.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, hlp in (("propose", "assign units to lanes"),
                      ("edges", "derive lane 'after' edges from unit depends_on")):
        s = sub.add_parser(name, help=hlp, description=hlp + ". JSON input only.")
        s.add_argument("--path-map", required=True, metavar="FILE",
                       help="JSON object: lane name -> list of globs")
        s.add_argument("--units", required=True, metavar="FILE",
                       help='JSON list of {"id","owned","depends_on","isolate"}; "-" = stdin')
        s.add_argument("--default-lane", metavar="NAME",
                       help="lane for files that match no pattern (instead of an error)")
        s.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def main(argv=None):
    try:
        args = make_parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    try:
        if args.path_map == "-" and args.units == "-":
            raise InputError("only one of --path-map and --units may read stdin")
        path_map = parse_path_map(_load(args.path_map, "path map"))
        units = parse_units(_load(args.units, "units"))
        if args.default_lane is not None and not args.default_lane.strip():
            raise InputError("--default-lane must not be empty")
        res = build(units, path_map, args.default_lane)
    except InputError as e:
        sys.stderr.write("error: %s\n" % e)
        return 2
    except CycleError as e:
        sys.stderr.write("cycle: %s\n" % " -> ".join(e.path))
        return 1
    if args.json:
        out = res if args.cmd == "propose" else {"edges": res["edges"]}
        print(json.dumps(out, indent=2))
    else:
        print(_text_propose(res) if args.cmd == "propose" else _text_edges(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
