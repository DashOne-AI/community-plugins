"""Handoff notes for archived desktop-app chats. No LLM, no network, transcripts are read-only.

Dry-run prints counts. --apply writes ~/.claude/handoffs/<project>/<date>-<slug>.md, one per
archived session, never overwriting, and skipping sessions that already have one (the note's
header carries `session: <id>`). Every field is redacted before it is trimmed.
"""
import datetime
import json
import os
import re
import stat
from pathlib import Path

import local_cleanup as lc

MAX_FILE_LINES = 60
BLOCK_LINES = 12
BLOCK_CHARS = 1200
BOUND = 6000
MAX_PRS = 5
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
SKIP_TEXT = ("[Request interrupted", "Caveat:", "[SYSTEM NOTIFICATION")
SKIP_TAGS = ("local-command-stdout", "local-command-stderr", "command-name", "bash-stdout",
             "bash-stderr", "ci-monitor-event", "side-sessions-event", "task-notification",
             "system-reminder", "bash-input", "agent-message", "cross-session-message")
PR_LINK = re.compile(r"https://\S{1,300}")
WORKTREE_SUFFIX = re.compile(r"/\.claude/worktrees(/.*)?$")
R = "[redacted]"
RUN_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.~+/=-"
NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-"
                       "\u00f1\u00d1\u00e1\u00e9\u00ed\u00f3\u00fa")


class RootUnsafe(lc.StateError):
    """~/.claude/handoffs is not a plain folder."""


class ProjectUnsafe(Exception):
    """A project folder inside handoffs is a symlink or not a folder."""


# --- redaction -----------------------------------------------------------------------------
# Every pattern here is linear: a literal first, then bounded or single-class runs. Anything
# that needs "up to a closing marker" is a manual scan that only moves forward.

KEYWORD = re.compile(r"key|token|secret|pass|pwd|credential|auth|contrase|clave", re.I)
IS_VALUE = re.compile(r" {1,3}(?:is|es)\b", re.I)
CURL_USER = re.compile(r"((?<!\S)(?:-u|--user)[ =]{1,3})\S{3,512}")
SECRET_SET = re.compile(r"(\bsecrets? set )[^\n]{1,4000}", re.I)
WEBHOOK = re.compile(r"(https://(?:hooks\.slack\.com/|discord(?:app)?\.com/api/webhooks/))\S{4,512}")
USERINFO = re.compile(r"://[^\s\"'?#]{1,4000}")
BEARER = re.compile(r"\b(bearer|basic)(\s{1,20})([\"']?)([A-Za-z0-9._~+/=-]{6,512})", re.I)
PREFIX = re.compile(
    r"(?:sb_|gh[pousr]_|github_pat_|sk-|sk_(?:live|test)_|[rp]k_(?:live|test)_|whsec_|xox[A-Za-z]-"
    r"|xapp-|npm_|ntn_|glpat-|lin_api_|dp\.[a-z]{1,8}\.|AIza|AKIA|ASIA|A3T|eyJ)[A-Za-z0-9_.+/=-]{4,}")
TOKEN = re.compile(r"([A-Za-z0-9_.~+/=-]+)((?:\r?\n[A-Za-z0-9_.~+/=-]{4,}(?=\r?\n|\Z))?)")
HEX = re.compile(r"[0-9a-fA-F]+")
UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
FILE_EXT = re.compile(r"\.[A-Za-z0-9]{1,6}")


def _pem(text):
    """Any -----BEGIN ...----- block (PEM, PGP) up to its END line, or to the end of the text."""
    out, i = [], 0
    while True:
        b = text.find("-----BEGIN ", i)
        if b < 0:
            break
        out.append(text[i:b])
        e = text.find("-----END ", b + 11)
        k = text.find("-----", e + 9) if e >= 0 else -1
        i = len(text) if k < 0 else k + 5
        out.append(R)
    out.append(text[i:])
    return "".join(out)


def _userinfo(m):
    span = m.group(0)[3:]
    at = span.rfind("@")
    return m.group(0) if at < 0 else "://" + R + "@" + span[at + 1:]


def _bearer(m):
    token = m.group(4)
    if m.group(1).lower() == "basic" and token.isalpha() and (token.islower() or token.istitle()):
        return m.group(0)
    return m.group(1) + m.group(2) + m.group(3) + R


def _value_end(text, k):
    n = len(text)
    quote = text[k:k + 2] if text.startswith(("\\\"", "\\'"), k) else text[k:k + 1]
    if quote in ('"', "'"):
        i = k + 1
        while True:
            i = text.find(quote, i)
            if i < 0:
                return n
            back = 0
            while i - back - 1 > k and text[i - back - 1] == "\\":
                back += 1
            if back % 2 == 0:
                return i + 1
            i += 1
    if len(quote) == 2:
        i = text.find(quote, k + 2)
        return n if i < 0 else i + 2
    if text.startswith(R, k):
        return k + len(R)  # already redacted: a second pass changes nothing
    eol = text.find("\n", k)
    return n if eol < 0 else eol


def _assignments(text):
    """NAME=value, "name": "value", --flag value and Header: value for secret-like names."""
    n, out, pos = len(text), [], 0
    for m in KEYWORD.finditer(text):
        if m.start() < pos:
            continue
        s, e = m.start(), m.end()
        while s > m.start() - 40 and s > 0 and text[s - 1] in NAME_CHARS:
            s -= 1
        while e < m.end() + 40 and e < n and text[e] in NAME_CHARS:
            e += 1
        flag = text.startswith("--", s)
        j = e + 1 if text[e:e + 1] == "\\" else e
        if text[j:j + 1] in ('"', "'") and j < n:
            j += 1
        while j < n and j < e + 6 and text[j] in "*_`":  # **Name**: value, `NAME`: value
            j += 1
        k = j
        while k < n and k < j + 5 and text[k] in " \t":
            k += 1
        spoken = IS_VALUE.match(text, j)
        if k < n and text[k] in "=:":
            k += 1
            while k < n and text[k] in "*_` \t":
                k += 1
            if text.startswith("\n", k) or text.startswith("\r\n", k):  # value on the next line
                while k < n and text[k] in " \t\r\n":
                    k += 1
        elif spoken:
            k = spoken.end()
        elif not (flag and k > j):
            continue
        while k < n and text[k] in " \t":
            k += 1
        end = _value_end(text, k) if k < n else k
        if end <= k:
            continue
        out.append(text[pos:k])
        out.append(R)
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _catch_all(run):
    if len(run) < 24 or run.startswith(("/", "~", "./", "../")):
        return False
    if "/" in run and FILE_EXT.search(run.rsplit("/", 1)[1]):
        return False
    if (len(run) <= 40 and HEX.fullmatch(run)) or UUID.fullmatch(run):
        return False
    return any(c.isdigit() for c in run) and any(c.isalpha() for c in run)


def _prefix(m):
    run = m.group(1)
    if any(PREFIX.match(p) for p in re.split(r"[/=]", run)):
        return R  # a continuation line that is a bare token goes with it
    return m.group(0)


def _token(m):
    out = _prefix(m)
    return out if out != m.group(0) or not _catch_all(m.group(1)) else R + m.group(2)


def redact(text, name=False):
    """`name` is for branches and folders: long slugs are normal there, so no catch-all."""
    text = (text or "").encode("utf-8", "replace").decode("utf-8")
    text = _pem(text)
    text = WEBHOOK.sub(lambda m: m.group(1) + R, text)
    text = CURL_USER.sub(lambda m: m.group(1) + R, text)
    text = SECRET_SET.sub(lambda m: m.group(1) + R, text)
    text = USERINFO.sub(_userinfo, text)
    text = BEARER.sub(_bearer, text)
    text = _assignments(text)
    return TOKEN.sub(_prefix if name else _token, text)


def bound(text):
    """First BOUND chars, without a trailing partial token (it could be a cut secret)."""
    text = text or ""
    return text[:BOUND].rstrip(RUN_CHARS) if len(text) > BOUND else text


# --- names ---------------------------------------------------------------------------------

def safe_name(text, limit=60):
    """One path component: no separators, no leading dots or dashes, never empty."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    return name[:limit].strip("-._") or "unknown"


def project_of(cwd):
    cwd = WORKTREE_SUFFIX.sub("", cwd or "").rstrip("/")
    return safe_name(redact(bound(os.path.basename(cwd)), name=True))


def slug_of(title, session_id):
    slug = safe_name(redact(bound(title)).lower(), 40) if (title or "").strip() else "chat"
    return "%s-%s" % ("chat" if slug == "unknown" else slug.lower(), session_id[:8].lower())


def one_line(text, limit=160, name=False):
    return re.sub(r"\s+", " ", redact(bound(text), name)).strip()[:limit]


def trim(text):
    """Bound, redact, then cut, so neither the bound nor a cut can expose a secret."""
    lines = [ln.rstrip() for ln in redact(bound(text)).strip().splitlines()]
    out = "\n".join(lines[:BLOCK_LINES])
    cut = len(lines) > BLOCK_LINES or len(out) > BLOCK_CHARS
    return out[:BLOCK_CHARS] + ("\n..." if cut else "")


# --- session records -----------------------------------------------------------------------

def shape_session(d):
    lc.need(isinstance(d["isArchived"], bool))
    text = lambda k: d[k] if isinstance(d.get(k), str) else ""
    ms = d.get("lastActivityAt")
    items = [p for p in d.get("prs") or [] if isinstance(p, dict) and isinstance(p.get("url"), str)
             and not p.get("dismissed") and not p.get("inherited")] if isinstance(
                 d.get("prs"), list) else []
    items.sort(key=lambda p: not p.get("own"))  # stable: own PRs first
    return {"archived": d["isArchived"], "id": text("cliSessionId"), "title": text("title"),
            "cwd": text("cwd"), "origin": text("originCwd"), "pr": text("prUrl"),
            "prs": [p["url"] for p in items], "branch": text("branch") or text("sourceBranch"),
            "ms": ms if isinstance(ms, (int, float)) and not isinstance(ms, bool) else None}


def archived_sessions(stats):
    base = Path.home() / "Library" / "Application Support" / "Claude" / "claude-code-sessions"
    found, seen = [], set()
    for path in lc.find_files(base, lambda n: n.startswith("local_") and n.endswith(".json")):
        try:
            rec = lc.cached(path, shape_session)
        except lc.StateError:
            stats["unreadable_records"] += 1
            continue
        if not rec["archived"]:
            continue
        stats["archived"] += 1
        if not SESSION_ID.match(rec["id"]):
            stats["no_session_id"] += 1
        elif rec["id"] not in seen:
            seen.add(rec["id"])
            found.append(rec)
    return found


def folders(parent):
    """Sub-folders of `parent`; files such as .DS_Store are skipped."""
    return [n for n in lc.entries(parent) if os.path.isdir(os.path.join(str(parent), n))]


def transcript_index():
    """session id -> transcript path, across every profile (first profile wins)."""
    index = {}
    for prof in lc.profiles():
        for proj in folders(prof / "projects"):
            for name in lc.entries(prof / "projects" / proj):
                if name.endswith(".jsonl"):
                    index.setdefault(name[:-6], str(prof / "projects" / proj / name))
    return index


def handoffs_root():
    return Path.home() / ".claude" / "handoffs"


def check_root(root):
    if os.path.islink(str(root)):
        raise RootUnsafe("the handoffs folder is a symlink")


def existing_ids():
    """Session ids that already have a note, read from the first lines of each note."""
    ids = set()
    root = handoffs_root()
    check_root(root)
    for proj in folders(root):
        if os.path.islink(str(root / proj)):
            continue
        for name in lc.entries(root / proj):
            if not name.endswith(".md"):
                continue
            try:
                with open(str(root / proj / name), encoding="utf-8", errors="replace") as f:
                    for _ in range(12):
                        line = f.readline()
                        if line.startswith("session: "):
                            ids.add(line[9:].strip())
                            break
            except OSError:
                continue
    return ids


# --- transcript ----------------------------------------------------------------------------

def blocks(content):
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def texts(content):
    parts = [b.get("text") for b in blocks(content) if b.get("type") == "text"]
    return [t for t in parts if isinstance(t, str)]


def tag(text, name):
    start = text.find("<%s>" % name)
    if start < 0:
        return ""
    start += len(name) + 2
    end = text.find("</%s>" % name, start)
    return text[start:end if end >= 0 else len(text)]


def strip_reminders(text):
    text = text.lstrip()
    while text.startswith("<system-reminder"):
        end = text.find("</system-reminder>")
        if end < 0:
            return ""
        text = text[end + 18:].lstrip()
    return text


def request_text(text):
    """What a user turn asked, or "" when it is not a request from the user."""
    text = strip_reminders(text)
    if text.startswith(("<command-message", "<command-name")):
        name = (tag(text, "command-name") or tag(text, "command-message")).strip().lstrip("/")
        args = tag(text, "command-args").strip()
        return ("/" + name + (" " + args if args else "")) if name else ""
    if text.startswith(SKIP_TEXT) or any(text.startswith("<" + t) for t in SKIP_TAGS):
        return ""
    return text


def user_text(content):
    kept = [request_text(t) for t in texts(content)]
    return "\n".join(t for t in kept if t.strip())


def read_transcript(path):
    """Stream a transcript line by line. Returns the raw pieces and a count of bad lines."""
    got = {"first": None, "last": None, "assistant": None, "recap": None, "prompt": None,
           "branch": "", "cwd": "", "prs": [], "bad": 0}
    with open(path, "rb") as f:
        for raw in f:
            if not raw.strip():
                continue
            try:
                rec = json.loads(raw)
                kind = rec.get("type")
            except (ValueError, AttributeError):
                got["bad"] += 1
                continue
            if kind == "last-prompt" and isinstance(rec.get("lastPrompt"), str):
                got["prompt"] = rec["lastPrompt"]
                continue
            if kind == "pr-link":
                url = rec.get("prUrl")
                if isinstance(url, str) and PR_LINK.fullmatch(url) and url not in got["prs"]:
                    got["prs"].append(url)
                continue
            if kind not in ("user", "assistant") or rec.get("isSidechain") or rec.get("isMeta"):
                continue
            if kind == "user" and rec.get("isCompactSummary"):
                continue
            msg = rec.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(rec.get("gitBranch"), str) and rec["gitBranch"] not in ("", "HEAD"):
                got["branch"] = rec["gitBranch"]
            if isinstance(rec.get("cwd"), str) and rec["cwd"]:
                got["cwd"] = rec["cwd"]
            if kind == "user":
                text = user_text(content)
                if text:
                    got["first"] = got["first"] or text
                    got["last"] = text
                continue
            text = "\n".join(t for t in texts(content) if t.strip())
            if text:
                got["assistant"] = text
            for b in blocks(content):
                recap = (b.get("input") or {}).get("recap") if isinstance(b.get("input"), dict) else None
                if (b.get("type") == "tool_use" and str(b.get("name", "")).endswith("wrap_up")
                        and isinstance(recap, str) and recap.strip()):
                    got["recap"] = recap
    return got


# --- note ----------------------------------------------------------------------------------

def date_of(rec, path):
    secs = rec["ms"] / 1000.0 if rec["ms"] else os.stat(path).st_mtime
    try:
        return datetime.datetime.fromtimestamp(secs).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return datetime.datetime.fromtimestamp(os.stat(path).st_mtime).strftime("%Y-%m-%d")


def render(rec, got, date):
    prs = []
    for url in rec["prs"] + ([rec["pr"]] if rec["pr"] else []) + got["prs"]:
        if PR_LINK.fullmatch(url) and redact(url) not in prs:
            prs.append(redact(url))
    lines = ["# " + (one_line(rec["title"], 120) or "Untitled chat"),
             "session: " + rec["id"], "date: " + date,
             "cwd: " + one_line(rec["cwd"] or rec["origin"] or got["cwd"], 200, name=True),
             "branch: " + one_line(rec["branch"] or got["branch"], 120, name=True)]
    lines += ["PR: " + u for u in prs[:MAX_PRS]] or ["PR: none"]
    fallback = got["prompt"]
    for head, text in (("First request", got["first"] or fallback),
                       ("Last request", got["last"] or fallback),
                       ("Last wrap-up", got["recap"] or got["assistant"])):
        lines += ["", "## " + head, trim(text) if text and text.strip() else "(none)"]
    return "\n".join("\n".join(lines).splitlines()[:MAX_FILE_LINES]) + "\n"


def ensure_dir(path, error):
    """Create or accept a plain folder (never a symlink), mode 700. lstat comes first."""
    try:
        st = os.lstat(str(path))
    except FileNotFoundError:
        os.mkdir(str(path), 0o700)
    else:
        if not stat.S_ISDIR(st.st_mode):
            raise error("%s is not a plain folder" % Path(path).name)
    os.chmod(str(path), 0o700)


def write_note(rec, got, date):
    """Atomic and never overwriting: write a temp file, then link it to its final name."""
    root = handoffs_root()
    root.parent.mkdir(exist_ok=True, mode=0o700)
    ensure_dir(root, RootUnsafe)
    folder = root / project_of(rec["origin"] or rec["cwd"] or got["cwd"])
    ensure_dir(folder, ProjectUnsafe)
    final = folder / ("%s-%s.md" % (date, slug_of(rec["title"], rec["id"])))
    if not lc.inside(str(final), str(root)):
        raise ProjectUnsafe("unsafe handoff path")
    tmp = "%s.%d.tmp" % (final, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
            f.write(render(rec, got, date))
        os.link(tmp, str(final))
    except FileExistsError:
        return None
    finally:
        os.unlink(tmp)
    return str(final)


# --- entry point ---------------------------------------------------------------------------

def run(apply=False, out=None):
    """Fills `out` as it goes, so a report keeps the notes written before any failure."""
    stats = {"archived": 0, "unreadable_records": 0, "no_session_id": 0, "no_transcript": 0,
             "already_done": 0, "pending": 0, "written": 0, "collisions": 0, "bad_lines": 0,
             "failed": 0}
    written = []
    out = {} if out is None else out
    out.update(stats=stats, written=written)
    check_root(handoffs_root())
    sessions = archived_sessions(stats)
    index, done = transcript_index(), existing_ids()
    todo = []
    for rec in sessions:
        if rec["id"] in done:
            stats["already_done"] += 1
        elif rec["id"] not in index:
            stats["no_transcript"] += 1
        else:
            todo.append(rec)
    stats["pending"] = len(todo)
    if apply:
        for rec in todo:
            path = index[rec["id"]]
            try:
                got = read_transcript(path)
                note = write_note(rec, got, date_of(rec, path))
            except RootUnsafe:
                raise
            except Exception:
                stats["failed"] += 1
                continue
            stats["bad_lines"] += got["bad"]
            if note:
                stats["written"] += 1
                written.append(note)
            else:
                stats["collisions"] += 1
    lines = ["Handoffs for archived chats: %d" % stats["archived"],
             "  already have a note: %d" % stats["already_done"],
             "  transcript missing, skipped: %d" % stats["no_transcript"],
             "  no session id, skipped: %d" % stats["no_session_id"]]
    if stats["unreadable_records"]:
        lines.append("  unreadable records, skipped: %d" % stats["unreadable_records"])
    if apply:
        lines.append("  written: %d (%d invalid transcript lines skipped)" % (
            stats["written"], stats["bad_lines"]))
        if stats["failed"] or stats["collisions"]:
            lines.append("  not written: %d failed, %d name collisions" % (
                stats["failed"], stats["collisions"]))
    else:
        lines.append("  would write: %d. Dry-run, nothing written." % stats["pending"])
    return lines
