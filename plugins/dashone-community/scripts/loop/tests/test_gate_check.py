import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("gate_check", _HERE.parent / "gate_check.py")
gc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gc)

FX = _HERE / "fixtures" / "gate_check"
LANE = "feature/abc-1-be"
BASE_SHA = "a" * 40
LANE_SHA = "b" * 40


def fx(name):
    return str(FX / name)


def cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gc.main(argv)
    return code, out.getvalue(), err.getvalue()


def args(prs="prs_clean.json", diff="diff_clean.txt", behind="0", owned=("apps/web/**",), extra=()):
    a = ["--lane", LANE, "--prs-file", fx(prs), "--diff-file", fx(diff), "--behind-count", behind,
         "--owned"] + list(owned)
    return a + list(extra)


def statuses(out):
    return {c["check"]: c["status"] for c in json.loads(out)["checks"]}


class CheckTests(unittest.TestCase):
    def test_all_pass(self):
        code, out, err = cli(args(extra=["--json"]))
        self.assertEqual(code, 0, err)
        self.assertEqual(statuses(out), {"freshness": "PASS", "overlap": "PASS", "graphify-out": "PASS"})
        self.assertEqual(json.loads(out)["status"], "PASS")

    def test_text_output(self):
        code, out, _ = cli(args())
        self.assertEqual(code, 0)
        self.assertIn("PASS freshness", out)
        self.assertTrue(out.rstrip().endswith("gate checks: PASS"))

    def test_freshness_fail_only(self):
        code, out, _ = cli(args(behind="3", extra=["--json"]))
        self.assertEqual(code, 1)
        self.assertEqual(statuses(out), {"freshness": "FAIL", "overlap": "PASS", "graphify-out": "PASS"})
        self.assertIn("behind origin/staging by 3", json.loads(out)["checks"][0]["evidence"])

    def test_overlap_fail_only_names_pr_and_files(self):
        code, out, _ = cli(args(prs="prs_overlap.json", extra=["--json"]))
        self.assertEqual(code, 1)
        s = statuses(out)
        self.assertEqual((s["freshness"], s["overlap"], s["graphify-out"]), ("PASS", "FAIL", "PASS"))
        ev = [c for c in json.loads(out)["checks"] if c["check"] == "overlap"][0]["evidence"]
        self.assertIn("PR 12", ev)
        self.assertIn("apps/web/src/a.tsx", ev)
        self.assertNotIn("docs/readme.md", ev)

    def test_own_lane_pr_excluded_from_overlap(self):
        # PR 11 is the lane's own PR and touches an owned file; only the glob match could fail it
        code, out, _ = cli(args(prs="prs_overlap.json", owned=("services/api/**",), extra=["--json"]))
        self.assertEqual(code, 0)
        self.assertEqual(statuses(out)["overlap"], "PASS")

    def test_own_lane_with_origin_prefix(self):
        a = ["--lane", "origin/" + LANE, "--prs-file", fx("prs_overlap.json"), "--diff-file",
             fx("diff_clean.txt"), "--behind-count", "0", "--owned", "services/api/**"]
        self.assertEqual(cli(a)[0], 0)

    def test_graphify_fail_only(self):
        code, out, _ = cli(args(diff="diff_graphify.txt", extra=["--json"]))
        self.assertEqual(code, 1)
        s = statuses(out)
        self.assertEqual((s["freshness"], s["overlap"], s["graphify-out"]), ("PASS", "PASS", "FAIL"))

    def test_multiple_fails_reported_together(self):
        code, out, _ = cli(args(prs="prs_overlap.json", diff="diff_graphify.txt", behind="1", extra=["--json"]))
        self.assertEqual(code, 1)
        self.assertEqual(set(statuses(out).values()), {"FAIL"})

    def test_glob_owned_matching(self):
        self.assertEqual(gc.check_overlap(["apps/**/a.tsx"], [{"number": 1, "head": "x", "files": ["apps/web/src/a.tsx"]}], LANE)["status"], "FAIL")
        self.assertEqual(gc.check_overlap(["apps/*"], [{"number": 1, "head": "x", "files": ["apps/web/src/a.tsx"]}], LANE)["status"], "PASS")
        self.assertEqual(gc.check_overlap(["README.md"], [{"number": 1, "head": "x", "files": ["README.md"]}], LANE)["status"], "FAIL")

    def test_owned_file_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(["apps/web/**"], f)
        self.addCleanup(os.unlink, f.name)
        a = ["--lane", LANE, "--prs-file", fx("prs_overlap.json"), "--diff-file", fx("diff_clean.txt"),
             "--behind-count", "0", "--owned-file", f.name]
        self.assertEqual(cli(a)[0], 1)

    def test_graphify_prefix_variants(self):
        self.assertEqual(gc.check_graphify(["./graphify-out/x"])["status"], "FAIL")
        self.assertEqual(gc.check_graphify(["docs/graphify-out/x", "graphify-outside.md"])["status"], "PASS")

    def test_graphify_lstrip_bug(self):
        # lstrip("./") used to eat leading dots and slashes of any name
        self.assertEqual(gc.check_graphify([".graphify-out/x", "..graphify-out/x"])["status"], "PASS")
        self.assertEqual(gc.check_graphify(["../graphify-out/x"])["status"], "PASS")
        self.assertEqual(gc.check_graphify(["././graphify-out/x"])["status"], "FAIL")


class InputErrorTests(unittest.TestCase):
    def err(self, argv):
        code, _, err = cli(argv)
        self.assertEqual(code, 2, err)
        self.assertTrue(err.startswith("error:"), err)
        self.assertNotIn("Traceback", err)
        return err

    def write(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        f.write(text)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def with_prs(self, text):
        return ["--lane", LANE, "--prs-file", self.write(text), "--diff-file", fx("diff_clean.txt"),
                "--behind-count", "0", "--owned", "a"]

    def test_bad_json(self):
        self.err(self.with_prs("{not json"))

    def test_not_a_list(self):
        self.err(self.with_prs('{"number": 1}'))

    def test_extra_or_missing_key(self):
        self.err(self.with_prs('[{"number": 1, "headRefName": "x"}]'))
        self.err(self.with_prs('[{"number": 1, "headRefName": "x", "files": [], "title": "t"}]'))

    def test_bad_field_types(self):
        self.err(self.with_prs('[{"number": "1", "headRefName": "x", "files": []}]'))
        self.err(self.with_prs('[{"number": 1, "headRefName": 5, "files": []}]'))
        self.err(self.with_prs('[{"number": 1, "headRefName": "x", "files": ["a"]}]'))
        self.err(self.with_prs('[{"number": 1, "headRefName": "x", "files": [{"name": "a"}]}]'))
        self.err(self.with_prs('["x"]'))

    def test_owned_required(self):
        self.err(["--lane", LANE, "--prs-file", fx("prs_clean.json"), "--diff-file", fx("diff_clean.txt"),
                  "--behind-count", "0"])

    def test_bad_owned_file(self):
        self.err(["--lane", LANE, "--owned-file", self.write('{"a": 1}')])

    def test_missing_file(self):
        self.err(["--lane", LANE, "--prs-file", "/nonexistent.json", "--owned", "a"])

    def test_missing_lane_is_usage_error(self):
        code, _, _ = cli(["--owned", "a"])
        self.assertEqual(code, 2)

    def test_negative_behind(self):
        self.err(args(behind="-1"))

    def test_parse_count_strict(self):
        self.assertEqual(gc.parse_count("12\n"), 12)
        for bad in ("", "x", "1 2", "-1", "1.5"):
            with self.assertRaises(gc.InputError):
                gc.parse_count(bad)

    def test_refs_starting_with_dash_rejected(self):
        for flag, extra in (("--lane", ["--base", "origin/staging"]), ("--base", ["--lane", LANE])):
            argv = ["--owned", "a", "--prs-file", fx("prs_clean.json"), "--diff-file", fx("diff_clean.txt"),
                    "--behind-count", "0", flag + "=--upload-pack=evil"] + extra
            err = self.err(argv)
            self.assertIn(flag, err)

    def test_bad_sha(self):
        self.err(args(extra=["--cache-file", "/tmp/never-written.json", "--base-sha", "nothex", "--lane-sha", LANE_SHA]))


class GitStubTests(unittest.TestCase):
    """The git and gh calls, with gc._run stubbed."""

    def run_gate(self, outputs, extra=()):
        calls = []

        def fake(cmd, what, cwd=None):
            calls.append(cmd)

            class P:
                returncode = 0
                stdout = ""
            p = P()
            key = tuple(cmd[:3]) if cmd[0] == "git" else ("gh",)
            if key in outputs:
                v = outputs[key]
                if isinstance(v, int):
                    p.returncode = v
                else:
                    p.stdout = v
            return p

        old, gc._run = gc._run, fake
        self.addCleanup(setattr, gc, "_run", old)
        code, out, err = cli(["--lane", LANE, "--owned", "apps/web/**", "--json"] + list(extra))
        return code, out, err, calls

    def test_all_through_git_and_gh(self):
        outs = {("git", "rev-list", "--count"): "0\n", ("git", "diff", "--name-only"): "a.txt\n",
                ("gh",): Path(fx("prs_clean.json")).read_text()}
        code, out, err, calls = self.run_gate(outs)
        self.assertEqual(code, 0, err)
        self.assertIn(["git", "rev-list", "--count", LANE + "..origin/staging"], calls)
        self.assertIn(["git", "diff", "--name-only", "origin/staging..." + LANE], calls)
        self.assertIn(["gh", "pr", "list"], [c[:3] for c in calls])

    def test_git_failure_exit_2(self):
        code, _, err, _ = self.run_gate({("git", "rev-list", "--count"): 128})
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_gh_failure_exit_2(self):
        outs = {("git", "rev-list", "--count"): "0\n", ("gh",): 1}
        code, _, err, _ = self.run_gate(outs)
        self.assertEqual(code, 2)
        self.assertIn("gh pr list failed", err)

    def test_rev_parse_used_for_cache_key(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        cache = os.path.join(d, "c.json")
        outs = {("git", "rev-parse", "--verify"): BASE_SHA + "\n", ("git", "rev-list", "--count"): "0\n",
                ("git", "diff", "--name-only"): "", ("gh",): "[]"}
        code, out, err, calls = self.run_gate(outs, ["--cache-file", cache])
        self.assertEqual(code, 0, err)
        self.assertEqual([c for c in calls if c[1] == "rev-parse"][0][-1], "origin/staging^{commit}")


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.cache = os.path.join(self.d, "cache.json")
        self.shas = ["--cache-file", self.cache, "--base-sha", BASE_SHA, "--lane-sha", LANE_SHA, "--json"]

    def load(self):
        with open(self.cache) as f:
            return json.load(f)

    def test_key_is_sha256_of_base_colon_lane(self):
        import hashlib
        self.assertEqual(gc.cache_key(BASE_SHA, LANE_SHA),
                         hashlib.sha256((BASE_SHA + ":" + LANE_SHA).encode()).hexdigest())
        self.assertNotEqual(gc.cache_key(BASE_SHA, LANE_SHA), gc.cache_key(LANE_SHA, BASE_SHA))

    def test_pass_writes_cache_then_skip(self):
        code, out, _ = cli(args(extra=self.shas))
        self.assertEqual(code, 0)
        data = self.load()
        self.assertIn(gc.cache_key(BASE_SHA, LANE_SHA), data["passed"])
        # second run: freshness and graphify-out are cached (no behind count, no diff needed)
        code, out, _ = cli(["--lane", LANE, "--owned", "apps/web/**", "--prs-file", fx("prs_clean.json")]
                           + self.shas)
        self.assertEqual(code, 0)
        res = json.loads(out)
        self.assertEqual(res["status"], "SKIP")
        self.assertEqual(statuses(out), {"freshness": "SKIP", "overlap": "PASS", "graphify-out": "SKIP"})

    def test_cache_hit_still_fails_on_overlap(self):
        cli(args(extra=self.shas))
        code, out, _ = cli(["--lane", LANE, "--owned", "apps/web/**", "--prs-file", fx("prs_overlap.json")]
                           + self.shas)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["status"], "FAIL")
        self.assertEqual(statuses(out)["overlap"], "FAIL")
        self.assertIn(gc.cache_key(BASE_SHA, LANE_SHA), self.load()["passed"])  # not erased

    def test_cache_hit_needs_prs(self):
        cli(args(extra=self.shas))
        code, _, err = cli(["--lane", LANE, "--owned", "a", "--prs-file", "/nonexistent"] + self.shas)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_skip_text(self):
        cli(args(extra=self.shas))
        code, out, _ = cli(["--lane", LANE, "--owned", "a", "--cache-file", self.cache,
                            "--prs-file", fx("prs_clean.json"),
                            "--base-sha", BASE_SHA, "--lane-sha", LANE_SHA])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("SKIP"))

    def test_fail_is_not_cached(self):
        code, _, _ = cli(args(behind="2", extra=self.shas))
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.cache))
        code, _, _ = cli(args(behind="2", extra=self.shas))
        self.assertEqual(code, 1)

    def test_fail_does_not_erase_other_entries(self):
        cli(args(extra=self.shas))
        other = ["--cache-file", self.cache, "--base-sha", "c" * 40, "--lane-sha", LANE_SHA]
        self.assertEqual(cli(args(behind="1", extra=other))[0], 1)
        passed = self.load()["passed"]
        self.assertEqual(list(passed), [gc.cache_key(BASE_SHA, LANE_SHA)])

    def test_new_base_sha_misses_cache(self):
        cli(args(extra=self.shas))
        other = ["--cache-file", self.cache, "--base-sha", "c" * 40, "--lane-sha", LANE_SHA, "--json"]
        code, out, _ = cli(args(behind="1", extra=other))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["status"], "FAIL")

    def test_no_cache_file_means_no_cache_and_no_sha_needed(self):
        self.assertEqual(cli(args())[0], 0)
        self.assertEqual(os.listdir(self.d), [])

    def test_corrupt_cache_exit_2(self):
        with open(self.cache, "w") as f:
            f.write("{oops")
        code, _, err = cli(args(extra=self.shas))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_cache_wrong_shape_exit_2(self):
        with open(self.cache, "w") as f:
            f.write('{"passed": []}')
        self.assertEqual(cli(args(extra=self.shas))[0], 2)


if __name__ == "__main__":
    unittest.main()
