#!/usr/bin/env python3
"""Keep reels from repeating. Compares a reel with the last ones in a history file, by what is seen and heard.

  variety.py reel-history.json          list the films that are rested and what the last reels used

render_reel.py --history uses check() and record(). Needs ffmpeg. The history holds small fingerprints, no video.
"""
import base64
import json
import math
import pathlib
import re
import subprocess
import sys

LOOKBACK = 6
LIMITS = {"look": 0.6, "music": 0.6, "words": 0.5}
W, H = 18, 32
TEMPLATES = pathlib.Path(__file__).resolve().parent.parent / "templates"


def pack(values):
    return base64.b64encode(bytes(max(0, min(255, round(v))) for v in values)).decode()


def unpack(text):
    return list(base64.b64decode(text))


def alike(a, b):
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    ma, mb = sum(a) / n, sum(b) / n
    top = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    low = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return top / low if low else float(a == b)


def picture(png):
    """Edges of a tiny grey frame, so a new colour on the same layout still counts as the same look."""
    grey = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "-", "-vf", "scale=%d:%d:flags=area,format=gray" % (W, H),
                           "-f", "rawvideo", "-"], input=png, capture_output=True, check=True).stdout
    edge = []
    for y in range(H):
        for x in range(W):
            here = grey[y * W + x]
            edge.append(abs(here - grey[y * W + min(x + 1, W - 1)]) + abs(here - grey[min(y + 1, H - 1) * W + x]))
    return pack(edge)


def rhythm(audio):
    """Where the sound gets louder, 20 times a second. A change of key or instrument does not hide a reused track."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(audio), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    sound = memoryview(raw[:len(raw) // 2 * 2]).cast("h")
    loud = [math.log1p(sum(abs(v) for v in sound[i:i + 400]) / 400) for i in range(0, len(sound) - 399, 400)]
    return pack([max(0, b - a) * 60 for a, b in zip(loud, loud[1:])])


def words(spec):
    found = []

    def walk(node, key=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str) and key in ("text", "title", "lines", "hook", "end", "final", "sum", "steps"):
            found.extend(re.findall(r"\w{4,}", node.lower()))
    walk(spec)
    return sorted(set(found))


def fingerprint(page, spec, audio):
    look = []
    for part in (0.02, 0.25, 0.5, 0.75, 0.97):
        page.evaluate("t => draw(t)", spec["duration"] * part)
        look.append(picture(page.screenshot(type="png")))
    hook = " ".join(spec.get("hook") or ([spec["title"]] if spec.get("title") else spec.get("end")) or ["longer cut"]).replace("*", "")
    return {"name": spec.get("name") or hook,
            "scene": spec.get("film", "longer cut"), "idea": spec.get("idea"), "series": spec.get("series"),
            "look": look, "music": rhythm(audio) if audio else None, "words": words(spec),
            "ending": " ".join(re.findall(r"\w+", spec.get("ask", "").lower())[:2])}


def compare(new, old):
    a, b = set(new["words"]), set(old["words"])
    pairs = [alike(unpack(x), unpack(y)) for x, y in zip(new["look"], old["look"])]
    return {"look": sum(pairs) / len(pairs),
            "music": alike(unpack(new["music"]), unpack(old["music"])) if new["music"] and old["music"] else 0,
            "words": len(a & b) / max(1, min(len(a), len(b)))}


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def check(new, path):
    """Two lists: what repeats (stops the render) and what is close (advice)."""
    problems, notes = [], []
    for old in read(path)[-LOOKBACK:]:
        if new["series"] and new["series"] == old.get("series"):
            continue
        name, score = old["name"], compare(new, old)
        if new["scene"] == old["scene"]:
            problems.append("repeats the film '%s' of \"%s\"" % (new["scene"], name))
        elif score["look"] > LIMITS["look"]:
            problems.append("looks like \"%s\" (%d%%)" % (name, score["look"] * 100))
        if score["music"] > LIMITS["music"]:
            problems.append("music has the rhythm of \"%s\" (%d%%)" % (name, score["music"] * 100))
        if score["words"] > LIMITS["words"]:
            notes.append("says the same as \"%s\" (%d%% of the words)" % (name, score["words"] * 100))
        if new["ending"] and new["ending"] == old["ending"]:
            notes.append("ends like \"%s\": %s..." % (name, new["ending"]))
    return problems, notes


def record(new, path):
    path.write_text(json.dumps((read(path) + [new])[-30:], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def scenes():
    text = "".join((TEMPLATES / name).read_text(encoding="utf-8") for name in ("studio.html",))
    return re.findall(r"^([a-z]+)\(\)\{", text, re.M)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    last = read(pathlib.Path(sys.argv[1]))[-LOOKBACK:]
    used = [item["scene"] for item in last]
    print("Rested films:", ", ".join(s for s in scenes() if s not in used) or "none, make a new one")
    for item in reversed(last):
        print("Used: %s | %s | ends with: %s" % (item["scene"], item["name"], item["ending"]))
