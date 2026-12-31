#!/usr/bin/env python3
"""Render a reel from a JSON spec: a film (studio.html) or a longer cut in scenes (reel.html). Needs ffmpeg and playwright (pip install playwright; playwright install chromium).

  render_reel.py spec.json --preview sheet.png             contact sheet plus checks, no video
  render_reel.py spec.json --out reel.mp4 --audio song.wav  1080x1920 H.264 at 30 fps

  add --history reel-history.json to refuse a reel that looks, sounds or reads like the last ones, and to record it once rendered

CHECK lines stop the render: something is cut off or repeats a recent reel. NOTE lines are advice, you decide. --force renders anyway.
"""
import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

import variety

TEMPLATES = pathlib.Path(__file__).resolve().parent.parent / "templates"
FPS = 30


def load(path):
    spec = json.loads(path.read_text(encoding="utf-8"))
    base = path.resolve().parent
    for item in [spec] + spec.get("scenes", []):
        if item.get("photo"):
            photo = (base / item["photo"]).resolve()
            if not photo.is_file():
                sys.exit("photo not found: %s" % photo)
            item["photo"] = photo.as_uri()
    if spec.get("scene"):
        scene = (base / spec["scene"]).resolve()
        if not scene.is_file():
            sys.exit("scene not found: %s" % scene)
        spec["scene_code"] = scene.read_text(encoding="utf-8")
    if "film" in spec:
        if not spec.get("duration"):
            sys.exit("a spec with film needs duration")
        return spec
    end = 0
    for number, scene in enumerate(spec["scenes"], 1):
        if abs(scene["start"] - end) > 0.001 or scene["end"] <= scene["start"]:
            sys.exit("scene %d must start at %s and end later" % (number, end))
        end = scene["end"]
    spec["duration"] = end
    return spec


def encode(page, spec, audio, out):
    command = ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-"]
    if audio:
        command += ["-i", str(audio), "-af", "loudnorm=I=-15:TP=-2:LRA=11", "-ar", "48000", "-c:a", "aac", "-b:a", "192k"]
    # Through RGB first: a direct JPEG to bt709 conversion turns whites green and dulls the blues.
    grain = "noise=alls=5:allf=t," if spec.get("grain") else ""
    command += ["-vf", "format=gbrp,%sscale=1080:1920:out_color_matrix=bt709:out_range=tv,format=yuv420p" % grain, "-c:v", "libx264",
                "-crf", "20" if grain else "15", "-maxrate", "16M", "-bufsize", "24M",
                "-preset", "veryfast", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                "-t", str(spec["duration"]), "-movflags", "+faststart", str(out)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE)
    for frame in range(round(spec["duration"] * FPS)):
        page.evaluate("t => draw(t)", frame / FPS)
        process.stdin.write(page.screenshot(type="jpeg", quality=95))
    process.stdin.close()
    return process.wait()


def preview(page, spec, out):
    with tempfile.TemporaryDirectory() as folder:
        times = spec.get("previewAt") or [scene["end"] - 0.05 for scene in spec.get("scenes", [])]
        times = times or [spec["duration"] * part / 6 for part in range(6)]
        for number, moment in enumerate(times):
            page.evaluate("t => draw(t)", moment)
            page.screenshot(path="%s/%03d.png" % (folder, number))
        columns = min(6, len(times))
        rows = -(-len(times) // columns)
        return subprocess.call(["ffmpeg", "-y", "-loglevel", "error", "-i", folder + "/%03d.png", "-vf",
                                "scale=270:-1,tile=%dx%d:padding=8" % (columns, rows), "-frames:v", "1", str(out)])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=pathlib.Path)
    parser.add_argument("--audio", type=pathlib.Path)
    parser.add_argument("--out", type=pathlib.Path)
    parser.add_argument("--preview", type=pathlib.Path)
    parser.add_argument("--history", type=pathlib.Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if not (args.out or args.preview):
        parser.error("give --out, --preview or both")
    spec = load(args.spec)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1920})
        page.on("pageerror", lambda error: sys.stderr.write("page error: %s\n" % error))
        page.add_init_script("window.SPEC = %s" % json.dumps(spec))
        page.goto((TEMPLATES / ("studio.html" if "film" in spec else "reel.html")).as_uri())
        if spec.get("scene_code"):
            page.add_script_tag(content=spec["scene_code"])
        page.evaluate("window.start ? start() : ready")
        found = page.evaluate("window.review ? review() : {check: problems(), note: []}")
        problems, notes = found["check"], found["note"]
        if args.history:
            mark = variety.fingerprint(page, spec, args.audio)
            repeated, similar = variety.check(mark, args.history)
            problems += repeated
            notes += similar
        for problem in problems:
            print("CHECK", problem)
        for item in notes:
            print("NOTE", item)
        status = preview(page, spec, args.preview) if args.preview else 0
        if args.out and (args.force or not problems):
            status = encode(page, spec, args.audio, args.out) or status
            if args.history and not status:
                variety.record(mark, args.history)
        browser.close()
    return status or (1 if problems and not args.force else 0)


if __name__ == "__main__":
    sys.exit(main())
