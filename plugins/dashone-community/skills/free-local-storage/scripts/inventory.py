"""What else takes disk beyond worktrees and tool caches: VMs and app caches. Measures only.

Every row carries a tier:
  auto  - a tool's own clean command; `caches --apply` runs it after the user's yes.
  user  - irreversible or the user's data; the script prints the exact command, never runs it.
  never - the Claude app's data, Downloads/Documents/Desktop, keychains, browser profiles.
"""
import json
import os
import re
import shlex
from pathlib import Path

import local_cleanup as lc

AUTO, USER, NEVER = "auto", "user", "never"
TOP_APP_CACHES = 10
MIN_APP_CACHE = 50 * 1024 * 1024

# Caches already cleaned by a tool's own command (cache_plan); not listed twice as app caches.
TOOL_OWNED = {"Homebrew", "ms-playwright", "uv", "pnpm", "node", "colima"}
# Browser and Electron caches that come back on their own once the app runs again.
REGENERABLE_HINTS = re.compile(
    r"(spotify|brave|google|chrome|chromium|firefox|mozilla|microsoft|edge|slack|discord|zoom|"
    r"codex|cursor|vscode|electron|puppeteer|playwright|swiftlint|prisma|jetpack|"
    r"claude-cli-nodejs|checkpoint-nodejs|gh|pkg|bluwy-giget|typescript|yarn|pip|go-build)",
    re.I)
# Words in a cache folder name -> process names that mean the app is open.
APP_PROCESSES = {"spotify": "Spotify", "brave": "Brave Browser", "google": "Google Chrome",
                 "codex": "Codex", "slack": "Slack", "discord": "Discord", "zoom": "zoom.us",
                 "cursor": "Cursor", "firefox": "firefox"}


def never_reason(path, home=None):
    """Why a path must never be touched, or None."""
    home = str(home or Path.home())
    p = lc.canon(path)
    rel = lambda *parts: lc.canon(os.path.join(home, *parts))  # noqa: E731
    rules = [
        (rel("Library", "Application Support", "Claude"), "Claude app data"),
        (rel("Downloads"), "user files"),
        (rel("Documents"), "user files"),
        (rel("Desktop"), "user files"),
        (rel("Library", "Keychains"), "keychain"),
    ]
    for root, why in rules:
        if p == root or p.startswith(root + "/"):
            return why
    if p.startswith(rel("Library", "Application Support") + "/"):
        parts = p[len(rel("Library", "Application Support")) + 1:].split("/")
        browsers = {"google", "bravesoftware", "firefox", "microsoft edge", "arc", "chromium"}
        if parts[0] in browsers and not any("cache" in x for x in parts[1:]):
            return "browser profile"
    return None


def tier_for(kind, path, home=None):
    """auto/user/never for a row of the given kind."""
    if never_reason(path, home):
        return NEVER
    return AUTO if kind == "tool" else USER


# --- VMs -----------------------------------------------------------------------------------

def parse_colima(out):
    """`colima list --json` prints one JSON object per line."""
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        rows.append({"name": d.get("name") or "default",
                     "running": str(d.get("status", "")).lower() == "running"})
    return rows


def vm_rows(home=None, which=None, run=None, size=None):
    home = Path(home or Path.home())
    which = which or lc.shutil.which
    run = run or lc.run
    size = size or lc.du
    rows = []
    colima_dir = home / ".colima"
    if which("colima") or colima_dir.exists():
        profiles = parse_colima(run(["colima", "list", "--json"], timeout=30)[1]) \
            if which("colima") else []
        disk = size(colima_dir) if colima_dir.exists() else 0
        if profiles:
            for pr in profiles:
                n = shlex.quote(pr["name"])
                cmd = ("colima stop -p %s && colima delete -p %s" % (n, n)) if pr["running"] \
                    else "colima delete -p %s" % n
                rows.append(row("Colima (%s)" % pr["name"], colima_dir, disk if len(profiles) == 1
                                else None, "vm", cmd,
                                "running" if pr["running"] else "stopped", home))
        elif disk and disk > 1024 * 1024:
            rows.append(row("Colima (no instance, leftover disk)", colima_dir, disk, "vm",
                            "rm -rf %s" % shlex.quote(str(colima_dir / "_lima")), "stopped", home))
    orb = home / "Library" / "Group Containers" / "HUAQ24HBR6.dev.orbstack"
    if which("orbctl") or orb.exists():
        running = run(["orbctl", "status"], timeout=15)[1].strip().lower() == "running" \
            if which("orbctl") else False
        rows.append(row("OrbStack", orb, size(orb) if orb.exists() else None, "vm",
                        "docker system prune -a --volumes", "running" if running else "stopped",
                        home))
    dd = home / "Library" / "Containers" / "com.docker.docker"
    if dd.exists():
        running = run(["docker", "info"], timeout=15)[0] == 0 if which("docker") else False
        rows.append(row("Docker Desktop", dd, size(dd), "vm",
                        "docker system prune -a --volumes", "running" if running else "stopped",
                        home))
    return rows


def row(label, path, nbytes, kind, command, state, home=None):
    t = tier_for("tool" if kind == "tool" else kind, path, home)
    return {"label": label, "path": str(path), "bytes": nbytes, "kind": kind, "tier": t,
            "command": command if t != NEVER else None, "state": state}


# --- app caches ----------------------------------------------------------------------------

def app_cache_rows(home=None, size=None, procs=None, top=TOP_APP_CACHES):
    home = Path(home or Path.home())
    size = size or lc.du
    names = [os.path.basename(c.split()[0]) if c else "" for _, c in (procs or [])]
    cands = []
    for base in (home / "Library" / "Caches", home / ".cache"):
        for n in lc.entries(base):
            p = base / n
            if n in TOOL_OWNED or n.startswith(".") or not p.is_dir() or p.is_symlink():
                continue
            if n.startswith("com.apple.") or n.startswith("com.anthropic."):
                continue  # macOS and the Claude app manage their own
            cands.append(p)
    rows = []
    for p in cands:
        b = size(p)
        if not b or b < MIN_APP_CACHE:
            continue
        hint = next((v for k, v in APP_PROCESSES.items() if k in p.name.lower()), None)
        open_now = bool(hint and any(hint.lower() in x.lower() for x in names))
        r = row(p.name, p, b, "app", "rm -rf %s" % shlex.quote(str(p)),
                "app open, quit it first" if open_now else "", home)
        r["regenerable"] = bool(REGENERABLE_HINTS.search(p.name))
        rows.append(r)
    rows.sort(key=lambda r: -(r["bytes"] or 0))
    return rows[:top]


# --- target --------------------------------------------------------------------------------

def parse_size(text):
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([KMGT]?)B?\s*", text or "", re.I)
    if not m:
        raise ValueError("size like 40G expected")
    mult = {"": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}[m.group(2).upper()]
    return int(float(m.group(1)) * mult)


def target_plan(free, target, auto_rows, user_rows):
    """Whether auto actions reach the target, and which user actions would be needed."""
    auto = sum(r.get("bytes") or 0 for r in auto_rows)
    need = []
    have = free + auto
    for r in sorted(user_rows, key=lambda r: -(r.get("bytes") or 0)):
        if have >= target:
            break
        if r.get("bytes"):
            need.append(r)
            have += r["bytes"]
    return {"target": target, "free": free, "auto": auto, "auto_enough": free + auto >= target,
            "user_needed": need, "reachable": have >= target}


# --- output --------------------------------------------------------------------------------

def show(vms, apps, plan=None):
    lines = []
    if vms:
        lines.append("VMs (%s):" % USER)
        for r in vms:
            lines.append("  %9s  %-34s %s" % (lc.human(r["bytes"]), r["label"], r["state"]))
            lines.append("             run yourself: %s" % r["command"])
    if apps:
        lines.append("App caches (%s, top %d):" % (USER, len(apps)))
        for r in apps:
            tag = "regenerable" if r["regenerable"] else "check first"
            extra = ", " + r["state"] if r["state"] else ""
            lines.append("  %9s  %-34s %s%s" % (lc.human(r["bytes"]), lc.short(r["path"]),
                                                 tag, extra))
        lines.append("  run yourself, with the app closed: rm -rf <path>")
    lines.append("Never touched: Claude app data, Downloads, Documents, Desktop, keychains, "
                 "browser profiles.")
    if plan:
        t = lc.human(plan["target"])
        if plan["auto_enough"]:
            lines.append("Target %s free: auto actions are enough (+%s)." % (
                t, lc.human(plan["auto"])))
        else:
            need = plan["user_needed"]
            parts = ", ".join("%s +%s" % (r["label"], lc.human(r["bytes"])) for r in need[:3])
            if len(need) > 3:
                parts += " and %d more (+%s)" % (len(need) - 3, lc.human(
                    sum(r["bytes"] for r in need[3:])))
            lines.append("Target %s free: auto gives +%s; also needs %s%s" % (
                t, lc.human(plan["auto"]), parts or "nothing listed",
                "" if plan["reachable"] else " (still short)"))
    return lines
