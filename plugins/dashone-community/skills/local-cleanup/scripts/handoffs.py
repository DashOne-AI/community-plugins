"""Handoff notes for archived desktop-app chats. No LLM, no network, transcripts are read-only.

Dry-run prints counts. --apply writes ~/.claude/handoffs/<project>/<date>-<slug>.md, one per
archived session, never overwriting, and skipping sessions that already have one (the note's
header carries `session: <id>`). Every field is redacted before it is trimmed.
"""
import datetime
import json
import os
import re
from pathlib import Path

import local_cleanup as lc

MAX_FILE_LINES = 60
BLOCK_LINES = 12
BLOCK_CHARS = 1200
MAX_PRS = 5
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
SKIP_PREFIXES = ("<task-notification", "<system-reminder", "<command-message",
                 "[SYSTEM NOTIFICATION")
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
WORKTREE_SUFFIX = re.compile(r"/\.claude/worktrees(/.*)?$")
R = "[redacted]"

# --- redaction -----------------------------------------------------------------------------

_SECRET_NAME = r"[A-Za-z0-9_.-]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Za-z0-9_.-]*"
REDACTIONS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"), R),
    (re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), R),
    (re.compile(r"(?<=://)[^\s/@:]+:[^\s/@]+@"), R + "@"),
    (re.compile(r"sb_(?:secret|publishable)_[A-Za-z0-9_-]+"), R),
    (re.compile(r"github_pat_[A-Za-z0-9_]{8,}"), R),
    (re.compile(r"gh[pousr]_[A-Za-z0-9_]{8,}"), R),
    (re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}"), R),
    (re.compile(r"(?<![A-Za-z0-9])(?:A3T[A-Z0-9]|AKIA|ASIA)[A-Z0-9]{12,}"), R),
    (re.compile(r"xox[abprs]-[A-Za-z0-9-]{8,}"), R),
    (re.compile(r"dp\.(?:pt|st|sa|ct|scim|audit)\.[A-Za-z0-9._-]{8,}"), R),
    (re.compile(r"AIza[A-Za-z0-9_-]{16,}"), R),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"), R),
    (re.compile(r"\bBasic\s+(?=[A-Za-z0-9+/]*[0-9=+/])[A-Za-z0-9+/]{8,}={0,2}"), R),
    (re.compile(r"(?i)(\"[^\"\n]*(?:key|token|secret|password)[^\"\n]*\"\s*:\s*)\"[^\"\n]*\""),
     r'\1"' + R + '"'),
    (re.compile(r"(?i)\b(" + _SECRET_NAME + r")(\s*=\s*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"']+)"),
     r"\1\2" + R),
]


def redact(text):
    for pattern, repl in REDACTIONS:
        text = pattern.sub(repl, text)
    return text


# --- names ---------------------------------------------------------------------------------

def safe_name(text, limit=60):
    """One path component: no separators, no leading dots or dashes, never empty."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    return name[:limit].strip("-._") or "unknown"


def project_of(cwd):
    cwd = WORKTREE_SUFFIX.sub("", cwd or "").rstrip("/")
    return safe_name(redact(os.path.basename(cwd)))


def slug_of(title, session_id):
    slug = safe_name(redact(title or "").lower(), 40) if (title or "").strip() else "chat"
    return "%s-%s" % (slug.lower() if slug != "unknown" else "chat", session_id[:8].lower())


def one_line(text, limit=160):
    return re.sub(r"\s+", " ", redact(text or "")).strip()[:limit]


def trim(text):
    """Redact first, then cut, so a cut secret cannot survive."""
    lines = [ln.rstrip() for ln in redact(text or "").strip().splitlines()]
    out = "\n".join(lines[:BLOCK_LINES])
    cut = len(lines) > BLOCK_LINES or len(out) > BLOCK_CHARS
    return out[:BLOCK_CHARS] + ("\n..." if cut else "")


# --- session records -----------------------------------------------------------------------

def shape_session(d):
    lc.need(isinstance(d["isArchived"], bool))
    text = lambda k: d[k] if isinstance(d.get(k), str) else ""
    ms = d.get("lastActivityAt")
    return {"archived": d["isArchived"], "id": text("cliSessionId"), "title": text("title"),
            "cwd": text("cwd"), "origin": text("originCwd"), "pr": text("prUrl"),
            "branch": text("branch") or text("worktreeBranch"),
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


def transcript_index():
    """session id -> transcript path, across every profile (first profile wins)."""
    index = {}
    for prof in lc.profiles():
        for proj in lc.entries(prof / "projects"):
            for name in lc.entries(prof / "projects" / proj):
                if name.endswith(".jsonl"):
                    index.setdefault(name[:-6], str(prof / "projects" / proj / name))
    return index


def handoffs_root():
    return Path.home() / ".claude" / "handoffs"


def existing_ids():
    """Session ids that already have a note, read from the first lines of each note."""
    ids = set()
    root = handoffs_root()
    for proj in lc.entries(root):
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


def user_text(content):
    kept = [t for t in texts(content) if t.strip() and not t.lstrip().startswith(SKIP_PREFIXES)]
    return "\n".join(kept)


def read_transcript(path):
    """Stream a transcript line by line. Returns the raw pieces and a count of bad lines."""
    got = {"first": None, "last": None, "assistant": None, "recap": None, "prompt": None,
           "branch": "", "cwd": "", "prs": [], "bad": 0}

    def add_prs(text):
        for url in PR_URL.findall(text):
            if url not in got["prs"]:
                got["prs"].append(url)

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
            if kind not in ("user", "assistant") or rec.get("isSidechain") or rec.get("isMeta"):
                continue
            msg = rec.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(rec.get("gitBranch"), str) and rec["gitBranch"]:
                got["branch"] = rec["gitBranch"]
            if isinstance(rec.get("cwd"), str) and rec["cwd"]:
                got["cwd"] = rec["cwd"]
            if kind == "user":
                text = user_text(content)
                if text:
                    got["first"] = got["first"] or text
                    got["last"] = text
                    add_prs(text)
                continue
            text = "\n".join(t for t in texts(content) if t.strip())
            if text:
                got["assistant"] = text
                add_prs(text)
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
    for url in ([rec["pr"]] if rec["pr"] else []) + got["prs"]:
        url = redact(url)
        if url not in prs:
            prs.append(url)
    lines = ["# " + (one_line(rec["title"], 120) or "Untitled chat"),
             "session: " + rec["id"], "date: " + date,
             "cwd: " + one_line(rec["cwd"] or rec["origin"] or got["cwd"], 200),
             "branch: " + one_line(rec["branch"] or got["branch"], 120)]
    lines += ["PR: " + u for u in prs[:MAX_PRS]] or ["PR: none"]
    last = got["last"] or got["prompt"]
    for head, text in (("First request", got["first"]), ("Last request", last),
                       ("Last wrap-up", got["recap"] or got["assistant"])):
        lines += ["", "## " + head, trim(text) if text else "(none)"]
    return "\n".join("\n".join(lines).splitlines()[:MAX_FILE_LINES]) + "\n"


def write_note(rec, got, date):
    """Atomic and never overwriting: write a temp file, then link it to its final name."""
    root = handoffs_root()
    folder = root / project_of(rec["origin"] or rec["cwd"] or got["cwd"])
    for d in (root.parent, root, folder):
        d.mkdir(exist_ok=True, mode=0o700)
    os.chmod(str(root), 0o700)
    os.chmod(str(folder), 0o700)
    final = folder / ("%s-%s.md" % (date, slug_of(rec["title"], rec["id"])))
    if not lc.inside(str(final), str(root)):
        raise lc.StateError("unsafe handoff path")
    tmp = "%s.%d.tmp" % (final, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(render(rec, got, date))
        os.link(tmp, str(final))
    except FileExistsError:
        return None
    finally:
        os.unlink(tmp)
    return str(final)


# --- entry point ---------------------------------------------------------------------------

def run(apply=False):
    stats = {"archived": 0, "unreadable_records": 0, "no_session_id": 0, "no_transcript": 0,
             "already_done": 0, "pending": 0, "written": 0, "collisions": 0, "bad_lines": 0,
             "failed": 0}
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
    written = []
    if apply:
        for rec in todo:
            path = index[rec["id"]]
            try:
                got = read_transcript(path)
                note = write_note(rec, got, date_of(rec, path))
            except OSError:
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
    return lines, {"stats": stats, "written": written}
