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
  parent-link    Reads the lane PR body. FAIL when no `Part of <parent>` is written in it (anywhere
                 in a sentence, alone or in a list of IDs joined by commas, "and" or "&"), or when a
                 closing keyword (close, fix, resolve, complete and their forms) targets the parent,
                 alone or in a list. A bracketed note after an ID and the next table cell are not
                 part of its list. Every
                 link and URL counts as one reference: the ID in its /issue/<ID> or /issues/<n>
                 path, else a label that is exactly an ID. Code (fenced, indented, spans, <pre>)
                 and HTML comments are ignored. --parent is a tracker ID (ABC-10) or a GitHub
                 issue; a plan with no parent issue passes --no-parent. Exactly one is required.
                 GitHub parent, forms that match:
                   --parent '#12'            Part of #12 or GH-12. Closing also counts any
                                             owner/repo#12 and issue URL number 12.
                   --parent owner/repo#12    Part of owner/repo#12 or its issue URL. Closing also
                                             counts the bare #12 and GH-12.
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
import bisect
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


TRACKER_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*-[0-9]+")
GITHUB_ID_RE = re.compile(r"(?P<repo>[\w.-]+/[\w.-]+)?#(?P<number>[0-9]+)")

# The PR body is read in three passes: drop what GitHub does not render as text (code and
# comments), reduce every link and URL to one issue reference, then match. No pattern here may
# backtrack badly: the body is free text.
SPACES_RE = re.compile("[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]")
QUOTE_RE = re.compile(r" {0,3}(?:> ?)+")
ITEM_RE = re.compile(r"( *)(?:[-*+]|[0-9]{1,9}[.)])(?: +|$)")
FENCE_RE = re.compile(r"(`{3,})[^`]*$|(~{3,})")
HEADING_RE = re.compile(r"#{1,6}(?: |$)")
PRE_RE = re.compile(r"<pre(?=[\s>/]|$)", re.I)
PRE_END_RE = re.compile(r"</pre\s*>", re.I)
INLINE_RE = re.compile(r"`+|<!--|<pre(?=[\s>/])", re.I)

DEFINITION_RE = re.compile(r"^ {0,3}\[([^\[\]\n]+)\]: *<?([^\s>]+)>?[^\n]*$", re.M)
TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?=[\s/>])[^<>]*>")
HREF_RE = re.compile(r"""\shref\s*=\s*["']?([^"'\s<>]+)""", re.I)
A_END_RE = re.compile(r"</a\s*>", re.I)
URL_RE = re.compile(
    r"<?(?:https?://|(?<![\w./@-])(?=(?:www\.)?(?:linear\.app|github\.com)/))[^\s<>()\[\]|\"',;]+>?", re.I)

# A reference after the links are reduced: owner/repo#12, #12, GH-12 or a tracker ID.
_REF = r"(?:(?:[\w.-]{1,100}/[\w.-]{1,100})?#[0-9]+|[A-Za-z][A-Za-z0-9]{0,30}-[0-9]+)"
REF_RE = re.compile(_REF)
# Right boundary. For closing, matching too much is the safer error, so `ABC-10-x` still counts;
# for `Part of` the ID must be exact.
CLOSING_END_RE = re.compile(r"(?!_*[A-Za-z0-9]|-[0-9])")
EXACT_END_RE = re.compile(r"(?!_*[A-Za-z0-9]|-[A-Za-z0-9])")

CLOSING_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:close[sd]?|closing|fix(?:es|ed|ing)?|resolve[sd]?|resolving|complete[sd]?"
    r"|completing)(?![A-Za-z0-9]|-[A-Za-z0-9])", re.I)
PART_OF_RE = re.compile(r"(?<![A-Za-z0-9])part +of(?![A-Za-z0-9])", re.I)

WRAP_RE = re.compile(r"(?:[*_~ \t\"'(\[\u201c\u2018\u2013\u2014-]|#(?![0-9]))*")
FILLER_RE = re.compile(r"(?:issues?|tickets?|parent|epic|the|our)(?=[ \t*_~\"'(\[#:])", re.I)
AFTER_KEYWORD_RE = re.compile(r"[*_~ \t]*(?:(?P<colon>:)[*_~ \t]*)?")
# A `|` is in neither: it ends a list, so the next table cell is never a member.
CLOSERS_RE = re.compile(r"[*_~)\]\"'\u201d\u2019 \t]*")
ANNOTATION_RE = re.compile(r"(?:\([^()\n]{0,300}\)|\[[^\[\]\n]{0,300}\])[*_~ \t]*")
# Lists after a closing keyword join loosely; after `Part of` only with a comma, "and" or "&".
JOIN_RE = re.compile(r"[,;/+&]?[ \t]*(?:(?:and|or|y)(?![A-Za-z0-9-])|&)?[ \t]*", re.I)
EXACT_JOIN_RE = re.compile(r",?[ \t]*(?:and(?![A-Za-z0-9-])|&)?[ \t]*", re.I)
NEXT_LINE_RE = re.compile(r"\n[ \t]*(?:(?:[-*+]|[0-9]{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?)?")
BULLET_RE = re.compile(r"(?:\n[ \t]*)+(?:[-*+]|[0-9]{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?")
BLANK_LINES_RE = re.compile(r"(?:[ \t]*\n)*[ \t]*")


def _blocks(body):
    """The body without code blocks, <pre> blocks and block comments, cut where a code span or
    an inline comment has to end: blank line, list item, heading, quote, table row, fence."""
    segments, current = [], []
    fence = None            # (character, length, quote depth, list column)
    until = None            # end marker of an open <pre> or comment block
    lists, depth, blank, after_block, code = [], 0, True, False, False

    def cut():
        if current:
            segments.append("\n".join(current))
            del current[:]

    for raw in body.split("\n"):
        line = raw.expandtabs(4)
        quote = QUOTE_RE.match(line)
        level = quote.group(0).count(">") if quote else 0
        text = line[quote.end():] if quote else line
        stripped = text.lstrip(" ")
        indent = len(text) - len(stripped)

        if until is not None:
            end = until.search(line)
            if not end:
                continue
            until = None
            text = stripped = line[end.end():]
            indent = 0
        if fence is not None:
            char, length, fence_depth, column = fence
            if level >= fence_depth and not (stripped and indent < column):
                closing = stripped.rstrip()
                if len(closing) >= length and closing == char * len(closing):
                    fence, after_block = None, True
                continue
            fence = None    # the quote or the list item holding the fence ended

        if not stripped:
            cut()
            blank = True
            continue
        if level > depth:
            cut()
        depth = level
        item = ITEM_RE.match(text)
        while lists and indent < lists[-1] and (blank or item):
            lists.pop()
        base = lists[-1] if lists else 0
        if indent >= base + 4 and (blank or after_block or code):
            code = True
            continue
        code = False
        rest = shown = stripped       # `shown` keeps the list marker, the matcher reads it
        if item and indent < base + 4:
            cut()
            lists.append(len(item.group(0)))
            rest = text[item.end():]
        blank = after_block = False

        opening = FENCE_RE.match(rest) if indent < base + 4 else None
        if opening:
            cut()
            run = opening.group(1) or opening.group(2)
            fence = (run[0], len(run), level, lists[-1] if lists and (item or indent >= lists[-1]) else 0)
            continue
        if PRE_RE.match(rest) or rest.startswith("<!--"):
            cut()
            marker = PRE_END_RE if PRE_RE.match(rest) else re.compile("-->")
            end = marker.search(rest, 2)
            if not end:
                until = marker
                continue
            rest = shown = rest[end.end():]
        if HEADING_RE.match(rest) or rest.startswith("|"):
            cut()
            current.append(shown)
            cut()
            after_block = True
            continue
        current.append(shown)
    cut()
    return segments


def _inline(segment):
    """`segment` without code spans, inline comments and inline <pre>, scanned left to right so
    that whichever opens first wins."""
    runs = {}
    for m in re.finditer("`+", segment):
        runs.setdefault(len(m.group(0)), []).append(m.start())
    out, done, pos = [], 0, 0
    missing = set()
    while True:
        m = INLINE_RE.search(segment, pos)
        if not m:
            break
        start, token = m.start(), m.group(0)
        pos = m.end()
        if token[0] == "`":
            slashes = start
            while slashes and segment[slashes - 1] == "\\":
                slashes -= 1
            if (start - slashes) % 2:       # an escaped backtick opens nothing
                start, token = start + 1, token[1:]
            same = runs.get(len(token), [])
            i = bisect.bisect_left(same, pos)
            if not token or i == len(same):
                continue
            # a code span stays as a non-space mark, so the words around it do not join up
            end, mark = same[i] + len(token), "\x00"
        else:
            closer = "-->" if token == "<!--" else "</pre"
            if closer in missing:
                continue
            if token == "<!--":
                end = segment.find(closer, start + 2)
            else:
                found = PRE_END_RE.search(segment, pos)
                end = found.start() if found else -1
            if end < 0:
                missing.add(closer)
                continue
            end, mark = segment.find(">", end) + 1, " "
        out.append(segment[done:start])
        out.append(mark)
        done = pos = end
    out.append(segment[done:])
    return "".join(out)


def _url_ref(url):
    """The issue a URL names, from its path only, or None."""
    url = url.strip("<>").rstrip(".,;:!?*_~")
    url = re.sub(r"^[A-Za-z]+://", "", url).split("?")[0].split("#")[0]
    parts = url.split("/")
    host = parts[0].lower()
    host = host[4:] if host.startswith("www.") else host
    if host == "linear.app":
        for word, value in zip(parts[1:], parts[2:]):
            if word == "issue" and TRACKER_ID_RE.fullmatch(value.rstrip(".,;:!*_~")):
                return value.rstrip(".,;:!*_~")
    if host == "github.com" and len(parts) >= 5 and parts[3] == "issues":
        number = re.match(r"[0-9]+(?![A-Za-z0-9_-])", parts[4])
        if number:
            return "%s/%s#%s" % (parts[1], parts[2], number.group(0))
    return None


def _label_ref(label):
    text = label.replace("\\", "").strip("*_[]()~ \t\n")
    return text if REF_RE.fullmatch(text) else None


def _reduce_link(url, label):
    return _url_ref(url or "") or _label_ref(label) or "\x00"


def _destination(text, pos):
    """(url, end) for `(url "title")` starting at text[pos] == "(", or None."""
    m = re.compile(r"\( *(<[^<>\n]*>|(?:[^\s()]|\([^\s()]{0,200}\)){0,2000})"
                   r"(?:[ \n]+(?:\"[^\"\n]{0,300}\"|'[^'\n]{0,300}'|\([^()\n]{0,300}\)))? *\)").match(text, pos)
    return (m.group(1), m.end()) if m else None


def _markdown_links(text, definitions):
    out, opens, done = [], [], 0      # opens: (index in text, length of `out` there)
    for m in re.finditer(r"\\.|\[|\]", text, re.S):
        token, i = m.group(0), m.start()
        if i < done:
            continue
        if token == "[":
            out.append(text[done:i])
            opens.append((i, len(out)))
            out.append("[")
            done = i + 1
        elif token == "]" and opens:
            start, mark = opens.pop()
            out.append(text[done:i])
            done = i + 1
            label = text[start + 1:i]
            found = _destination(text, done) if text.startswith("(", done) else None
            if found:
                url, done = found
            else:
                second = re.compile(r"\[([^\[\]\n]{0,300})\]").match(text, done)
                key = (second.group(1) or label) if second else label
                url = definitions.get(key.strip().lower()) if len(key) <= 300 else None
                if second:
                    done = second.end()
                elif url is None:
                    out.append("]")
                    continue
            # the whole link, brackets included, becomes the one reference
            del out[mark:]
            out.append(_reduce_link(url, label if len(label) <= 300 else ""))
    out.append(text[done:])
    return "".join(out)


def _html_links(text):
    out, done = [], 0
    for m in TAG_RE.finditer(text):
        if m.start() < done:
            continue
        out.append(text[done:m.start()])
        done = m.end()
        href = HREF_RE.search(m.group(0)) if m.group(0)[:3].lower() in ("<a ", "<a\n") else None
        ref = _url_ref(href.group(1)) if href else None
        if ref:
            out.append(ref)
            end = A_END_RE.search(text, done)
            if end:
                done = end.end()
    out.append(text[done:])
    return "".join(out)


def _bare_url(m):
    url = m.group(0)
    tail = url[len(url.rstrip(".:!?*_~")):]
    return (_url_ref(url) or "\x00") + tail


def _visible(body):
    body = body.replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "").replace("\u200b", "")
    text = "\n\n".join(_inline(s) for s in _blocks(SPACES_RE.sub(" ", body)))
    definitions = {}
    for m in DEFINITION_RE.finditer(text):
        definitions.setdefault(m.group(1).strip().lower(), m.group(2))
    text = DEFINITION_RE.sub("", text)
    return URL_RE.sub(_bare_url, _html_links(_markdown_links(text, definitions)))


def _item(text, pos, end_re, fillers):
    """The reference at `pos`, past wrappers and up to `fillers` filler words: (ref, end) or None."""
    pos = WRAP_RE.match(text, pos).end()
    for _ in range(fillers):
        filler = FILLER_RE.match(text, pos)
        if not filler:
            break
        pos = WRAP_RE.match(text, filler.end()).end()
        if text.startswith(":", pos):
            pos = WRAP_RE.match(text, pos + 1).end()
    ref = REF_RE.match(text, pos)
    if ref and end_re.match(text, ref.end()):
        return ref.group(0), ref.end()
    return None


def _ref_list(text, pos, closing):
    """The references written after a magic word that ends at `pos`: (refs, end of the last).
    `closing` reads the list loosely; a `Part of` list is read strictly. A bracketed group after
    a reference is a note about it, never a member."""
    end_re, join_re = (CLOSING_END_RE, JOIN_RE) if closing else (EXACT_END_RE, EXACT_JOIN_RE)
    head = AFTER_KEYWORD_RE.match(text, pos)
    pos, colon, bullets = head.end(), head.group("colon"), False
    if colon:
        bullet = BULLET_RE.match(text, pos)
        if bullet:
            pos, bullets = bullet.end(), True
        else:
            pos = BLANK_LINES_RE.match(text, pos).end()
    refs, end = [], pos
    found = _item(text, pos, end_re, 3)
    while found:
        refs.append(found[0])
        end, found = found[1], None
        pos = CLOSERS_RE.match(text, end).end()
        note = ANNOTATION_RE.match(text, pos)
        while note:
            pos = note.end()
            note = ANNOTATION_RE.match(text, pos)
        # closing only: a space alone also joins
        if closing and pos > end and not text.startswith(("(", "["), pos):
            found = _item(text, pos, end_re, 0)
        if not found:
            join = join_re.match(text, pos)
            after, joined = join.end(), join.group(0).strip().lower()
            if "," in joined:
                line = NEXT_LINE_RE.match(text, after)
                after = line.end() if line else after
            if joined:
                # "... and the parent ABC-10" still closes it
                found = _item(text, after, end_re, 3 if closing and ("and" in joined or "&" in joined) else 0)
        if not found and bullets:
            newline = text.find("\n", end)
            bullet = BULLET_RE.match(text, newline) if newline >= 0 else None
            if bullet:
                found = _item(text, bullet.end(), end_re, 3 if closing else 0)
    return refs, end


def _names_parent(ref, parent, closing):
    """True when the reference `ref` is the parent issue. For a GitHub parent `closing` also
    counts the forms that could name it: the script does not know which repo the PR is in."""
    github = GITHUB_ID_RE.fullmatch(parent)
    if not github:
        return ref.lower() == parent.lower()
    number = github.group("number")
    if ref.upper() == "GH-" + number:
        ref = "#" + number
    other = GITHUB_ID_RE.fullmatch(ref)
    if not other or other.group("number") != number:
        return False
    repo, other_repo = github.group("repo"), other.group("repo")
    if closing and (not repo or not other_repo):
        return True
    return (other_repo or "").lower() == (repo or "").lower()


def check_parent_link(body, parent):
    if parent is None:
        return {"check": "parent-link", "status": "PASS", "evidence": "the plan has no parent issue (--no-parent)"}
    text = _visible(body)
    part_of = []
    for m in PART_OF_RE.finditer(text):
        part_of += _ref_list(text, m.end(), False)[0]
    closing = []
    for m in CLOSING_RE.finditer(text):
        refs, end = _ref_list(text, m.end(), True)
        if any(_names_parent(r, parent, True) for r in refs):
            closing.append(" ".join(text[m.start():end].split())[:80])
    problems = []
    if not any(_names_parent(r, parent, False) for r in part_of):
        problem = "the PR body has no `Part of %s`" % parent
        # a bare #12 cannot tell whether acme/app#12 is it
        qualified = [r for r in part_of if parent.startswith("#") and r.endswith(parent) and r != parent]
        if qualified:
            problem += " (found %s: pass --parent %s if that is the parent)" % (qualified[0], qualified[0])
        problems.append(problem)
    if closing:
        problems.append("the PR body closes the parent: %s" % ", ".join("'%s'" % c for c in closing[:5]))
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
                      help="parent issue the lane PR body must carry as 'Part of' and never close. "
                           "ABC-10; or '#12' (matches Part of #12 or GH-12); or owner/repo#12 "
                           "(matches Part of owner/repo#12 or its issue URL)")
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
