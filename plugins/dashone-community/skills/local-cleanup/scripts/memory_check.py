"""Read-only check of Claude memory folders, per profile and never across profiles.

Reports exact duplicate files (across the projects of one profile), [[links]] that resolve to no
note in their folder, MEMORY.md entries without a file, notes missing from MEMORY.md, and a
missing MEMORY.md. Nothing is written or merged here; the skill decides what to do next.
"""
import hashlib
import os
import re
from urllib.parse import unquote

import local_cleanup as lc

INDEX = "MEMORY.md"
MAX_READ = 2000000
LINK = re.compile(r"\[\[([^\]\n]+)\]\]")
MD_LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)")
OUTPUT_LINES = 37


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(MAX_READ)
    except OSError as e:
        raise lc.StateError("cannot read %s (%s)" % (os.path.basename(path), type(e).__name__))


def split_frontmatter(text):
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            return text[3:end], text[end + 4:]
    return "", text


def note_name(front, stem):
    m = re.search(r"^name:\s*(.+?)\s*$", front, re.M)
    return m.group(1).strip("'\"") if m else stem


def check_folder(folder):
    """Findings for one memory folder, plus the notes (for the cross-project duplicate pass)."""
    names = [n for n in lc.entries(folder) if n.endswith(".md") and os.path.isfile(
        os.path.join(folder, n))]
    notes = {}
    for n in names:
        front, body = split_frontmatter(read(os.path.join(folder, n)))
        notes[n] = {"front": front, "body": body, "path": os.path.join(folder, n)}
    if not notes:
        return None
    found = {"files": len(notes), "index_missing": INDEX not in notes,
             "unresolved_links": [], "index_dead_entries": [], "not_in_index": []}
    known = {n[:-3] for n in notes} | {note_name(v["front"], k[:-3]) for k, v in notes.items()}
    for n, v in sorted(notes.items()):
        for target in LINK.findall(v["front"] + v["body"]):
            target = re.split(r"[|#]", target)[0].strip()
            if target and target not in known:
                found["unresolved_links"].append({"file": n, "target": target})
    if INDEX in notes:
        linked = set()
        for raw in MD_LINK.findall(notes[INDEX]["body"]):
            if "://" in raw or raw.startswith(("mailto:", "#")):
                continue
            rel = os.path.normpath(unquote(raw.split("#")[0]))
            linked.add(rel)
            if rel and not os.path.exists(os.path.join(folder, rel)):
                found["index_dead_entries"].append(raw)
        found["not_in_index"] = sorted(n for n in notes if n != INDEX and n not in linked)
    return found, notes


def duplicates(profile_notes):
    """Notes with the same body in one profile. A shared folder (symlink) counts once."""
    groups, seen = {}, set()
    for path, body in profile_notes:
        real = os.path.realpath(path)
        if real in seen or not body.strip():
            continue
        seen.add(real)
        groups.setdefault(hashlib.sha256(body.strip().encode("utf-8")).hexdigest(), []).append(path)
    return [sorted(g) for g in groups.values() if len(g) > 1]


def check_profile(profile):
    folders, pool = [], []
    for proj in lc.entries(profile / "projects"):
        folder = os.path.join(str(profile), "projects", proj, "memory")
        if not os.path.isdir(folder):
            continue
        result = check_folder(folder)
        if not result:
            continue
        found, notes = result
        found["folder"] = folder
        folders.append(found)
        pool += [(v["path"], v["body"]) for k, v in notes.items() if k != INDEX]
    return {"profile": str(profile), "folders": folders, "duplicates": duplicates(pool)}


def total(profile, key):
    return sum(len(f[key]) for f in profile["folders"])


def summarize(profiles):
    lines = []
    for p in profiles:
        files = sum(f["files"] for f in p["folders"])
        lines.append("%s: %d memory folders, %d notes" % (lc.short(p["profile"]), len(p["folders"]), files))
        missing = sum(1 for f in p["folders"] if f["index_missing"])
        lines.append("  duplicate groups: %d | unresolved [[links]]: %d | index entries without "
                     "file: %d | notes not in index: %d | index missing: %d" % (
                         len(p["duplicates"]), total(p, "unresolved_links"),
                         total(p, "index_dead_entries"), total(p, "not_in_index"), missing))
        for group in p["duplicates"][:3]:
            lines.append("  same body: " + ", ".join(lc.short(x) for x in group[:3]))
        for f in [f for f in p["folders"] if f["unresolved_links"]][:3]:
            first = f["unresolved_links"][0]
            lines.append("  unresolved (may be intended): [[%s]] in %s" % (
                first["target"], lc.short(os.path.join(f["folder"], first["file"]))))
    if not profiles:
        lines.append("No memory folders found.")
    findings = sum(len(p["duplicates"]) + total(p, "unresolved_links") + total(p, "index_dead_entries")
                   + total(p, "not_in_index") + sum(1 for f in p["folders"] if f["index_missing"])
                   for p in profiles)
    lines.append("Findings: %d. Details in the report." % findings if findings
                 else "No findings. Nothing to merge.")
    if len(lines) > OUTPUT_LINES:
        lines = lines[:OUTPUT_LINES - 1] + ["  ... more in the report"]
    return lines, findings


def run():
    profiles = [check_profile(p) for p in lc.profiles()]
    lines, findings = summarize(profiles)
    return lines, {"findings": findings, "profiles": profiles}
