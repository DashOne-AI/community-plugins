import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inventory as inv  # noqa: E402

GB = 1 << 30


class Tiers(unittest.TestCase):
    def setUp(self):
        self.home = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.home, True)

    def h(self, *parts):
        return str(self.home.joinpath(*parts))

    def test_claude_vm_bundles_is_never(self):
        p = self.h("Library", "Application Support", "Claude", "vm_bundles")
        self.assertEqual(inv.tier_for("app", p, self.home), inv.NEVER)
        self.assertEqual(inv.tier_for("tool", p, self.home), inv.NEVER)
        self.assertIsNone(inv.row("vm_bundles", p, 11 * GB, "app", "rm -rf x", "",
                                  self.home)["command"])

    def test_user_folders_and_keychains_are_never(self):
        for parts in (("Downloads", "x.zip"), ("Documents",), ("Desktop", "a"),
                      ("Library", "Keychains", "login.keychain-db")):
            self.assertEqual(inv.tier_for("app", self.h(*parts), self.home), inv.NEVER, parts)

    def test_browser_profile_never_but_its_cache_is_user(self):
        prof = self.h("Library", "Application Support", "BraveSoftware", "Brave-Browser",
                      "Default")
        self.assertEqual(inv.tier_for("app", prof, self.home), inv.NEVER)
        cache = self.h("Library", "Caches", "BraveSoftware")
        self.assertEqual(inv.tier_for("app", cache, self.home), inv.USER)

    def test_tool_cache_is_auto_app_cache_and_vm_are_user(self):
        self.assertEqual(inv.tier_for("tool", self.h("Library", "Caches", "Homebrew"),
                                      self.home), inv.AUTO)
        self.assertEqual(inv.tier_for("app", self.h("Library", "Caches", "com.spotify.client"),
                                      self.home), inv.USER)
        self.assertEqual(inv.tier_for("vm", self.h(".colima"), self.home), inv.USER)


class Colima(unittest.TestCase):
    def setUp(self):
        self.home = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.home, True)
        (self.home / ".colima" / "_lima").mkdir(parents=True)

    def rows(self, listing, which=("colima",)):
        def run(cmd, timeout=None):
            return (0, listing, "") if cmd[0] == "colima" else (1, "", "")
        return inv.vm_rows(self.home, which=lambda n: n in which and "/bin/" + n,
                           run=run, size=lambda p: 18 * GB)

    def test_stopped_colima_18gb_is_user_with_delete_command(self):
        out = json.dumps({"name": "default", "status": "Stopped"}) + "\n"
        [r] = self.rows(out)
        self.assertEqual(r["tier"], inv.USER)
        self.assertEqual(r["bytes"], 18 * GB)
        self.assertEqual(r["state"], "stopped")
        self.assertEqual(r["command"], "colima delete -p default")

    def test_running_colima_stops_first(self):
        out = json.dumps({"name": "dev", "status": "Running"}) + "\n"
        [r] = self.rows(out)
        self.assertEqual(r["state"], "running")
        self.assertTrue(r["command"].startswith("colima stop -p dev && "))

    def test_leftover_disk_without_instance(self):
        [r] = self.rows("")
        self.assertIn("leftover", r["label"])
        self.assertIn("_lima", r["command"])
        self.assertEqual(r["tier"], inv.USER)

    def test_nothing_installed(self):
        shutil.rmtree(self.home / ".colima")
        self.assertEqual(self.rows("", which=()), [])

    def test_parse_ignores_noise(self):
        self.assertEqual(inv.parse_colima('level=warning msg="x"\n{bad\n'), [])


class AppCaches(unittest.TestCase):
    def setUp(self):
        self.home = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.home, True)
        sizes = {"com.spotify.client": 4 * GB, "BraveSoftware": 3 * GB, "Homebrew": 9 * GB,
                 "com.apple.Safari": 9 * GB, "tiny": 1024, "mystery": 1 * GB}
        for n in sizes:
            (self.home / "Library" / "Caches" / n).mkdir(parents=True)
        self.sizes = sizes

    def rows(self, procs=()):
        return inv.app_cache_rows(self.home, size=lambda p: self.sizes[p.name],
                                  procs=list(procs))

    def test_top_sorted_skips_tool_owned_apple_and_tiny(self):
        names = [r["label"] for r in self.rows()]
        self.assertEqual(names, ["com.spotify.client", "BraveSoftware", "mystery"])

    def test_regenerable_flag(self):
        flags = {r["label"]: r["regenerable"] for r in self.rows()}
        self.assertTrue(flags["com.spotify.client"])
        self.assertFalse(flags["mystery"])

    def test_open_app_is_flagged(self):
        r = self.rows([(1, "/Applications/Spotify.app/Contents/MacOS/Spotify")])[0]
        self.assertIn("quit it first", r["state"])
        self.assertTrue(all(x["tier"] == inv.USER for x in self.rows()))


class Target(unittest.TestCase):
    def test_parse_size(self):
        self.assertEqual(inv.parse_size("40G"), 40 * GB)
        self.assertEqual(inv.parse_size("512MB"), 512 << 20)
        with self.assertRaises(ValueError):
            inv.parse_size("lots")

    def test_auto_enough(self):
        p = inv.target_plan(13 * GB, 15 * GB, [{"bytes": 5 * GB}], [{"bytes": 18 * GB}])
        self.assertTrue(p["auto_enough"])
        self.assertEqual(p["user_needed"], [])

    def test_user_actions_needed_biggest_first(self):
        colima = {"label": "Colima", "bytes": 18 * GB}
        spotify = {"label": "Spotify", "bytes": 4 * GB}
        p = inv.target_plan(13 * GB, 40 * GB, [{"bytes": 5 * GB}], [spotify, colima])
        self.assertFalse(p["auto_enough"])
        self.assertEqual(p["user_needed"], [colima, spotify])
        self.assertTrue(p["reachable"])

    def test_still_short(self):
        p = inv.target_plan(1 * GB, 100 * GB, [], [{"label": "x", "bytes": GB}])
        self.assertFalse(p["reachable"])


class NeverRuns(unittest.TestCase):
    def test_inventory_runs_no_destructive_command(self):
        src = Path(inv.__file__).read_text()
        for bad in ("rmtree", "os.remove", "unlink", "subprocess"):
            self.assertNotIn(bad, src)
        self.assertNotIn('run(["rm"', src)
        self.assertNotIn('run(["colima", "delete"', src)


if __name__ == "__main__":
    unittest.main()
