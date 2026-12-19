import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("ledger", _HERE.parent / "ledger.py")
ledger = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ledger)

FX = _HERE / "fixtures" / "ledger"


def fx(name):
    return str(FX / name)


def cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ledger.main(argv)
    return code, out.getvalue(), err.getvalue()


def commit(sha_char, *units):
    return {"sha": sha_char * 40, "units": list(units)}


def pr(n, state, head):
    return {"number": n, "state": state, "headRefName": head, "baseRefName": "staging",
            "mergedAt": None, "title": "t", "url": "https://github.com/owner/repo/pull/%d" % n}


LANES = {"be": {"branch": "o/abc-1-be", "units": ["ABC-1", "ABC-2"]},
         "fe": {"branch": "o/abc-1-fe", "units": ["ABC-3"]}}


def lane(res, name):
    return next(l for l in res["lanes"] if l["lane"] == name)


class ParseGitLogTests(unittest.TestCase):
    def test_trailer_block_only(self):
        text = ("a1b2c3d\x1fU1: x\n\nbody\n\nUnit: ABC-1\nCo-Authored-By: A <a@example.com>\n\x1e\n"
                "b1b2c3d\x1fU2: y\n\nUnit: ABC-2\n\nmore prose\n\x1e\n"
                "c1b2c3d\x1fUnit: ABC-9\n\x1e\n"
                "d1b2c3d\x1fU4: z\n\nUnit: abc-1\n\x1e\n")
        got = ledger.parse_git_log(text)
        self.assertEqual([c["units"] for c in got], [["ABC-1"], [], [], []])

    def test_empty_and_bad_record(self):
        self.assertEqual(ledger.parse_git_log(""), [])
        with self.assertRaises(ledger.InputError):
            ledger.parse_git_log("not a record\x1e")

    def test_multiple_trailers_deduplicated(self):
        got = ledger.parse_git_log("abcdef1\x1fU1: x\n\nUnit: ABC-1\nUnit: ABC-2\nUnit: ABC-1\n\x1e")
        self.assertEqual(got[0]["units"], ["ABC-1", "ABC-2"])


class ParsePrsTests(unittest.TestCase):
    def test_ok(self):
        prs = ledger.parse_prs(json.dumps([pr(1, "OPEN", "x")]))
        self.assertEqual(prs[0]["number"], 1)

    def test_not_a_list(self):
        with self.assertRaises(ledger.InputError):
            ledger.parse_prs('{"number": 1}')

    def test_invalid_json(self):
        with self.assertRaises(ledger.InputError):
            ledger.parse_prs("nope")

    def test_missing_and_unknown_keys(self):
        p = pr(1, "OPEN", "x")
        del p["mergedAt"]
        with self.assertRaises(ledger.InputError) as cm:
            ledger.parse_prs(json.dumps([p]))
        self.assertIn("mergedAt", str(cm.exception))
        p = pr(1, "OPEN", "x")
        p["extra"] = 1
        with self.assertRaises(ledger.InputError) as cm:
            ledger.parse_prs(json.dumps([p]))
        self.assertIn("extra", str(cm.exception))

    def test_bad_state(self):
        with self.assertRaises(ledger.InputError):
            ledger.parse_prs(json.dumps([pr(1, "DRAFT", "x")]))


class ParseLanesTests(unittest.TestCase):
    def test_errors(self):
        bad = [[], {}, {"a": []}, {"a": {"branch": "", "units": []}},
               {"a": {"branch": "b", "units": "ABC-1"}},
               {"a": {"branch": "b", "units": [], "x": 1}},
               {"a": {"branch": "b", "units": []}, "c": {"branch": "b", "units": []}},
               {"a": {"branch": "b", "units": ["ABC-1"]}, "c": {"branch": "d", "units": ["ABC-1"]}}]
        for data in bad:
            with self.assertRaises(ledger.InputError, msg=repr(data)):
                ledger.parse_lanes(data)


class BuildTests(unittest.TestCase):
    def build(self, logs, prs):
        return ledger.build(ledger.parse_lanes(LANES), logs, prs)

    def test_unit_done_vs_todo(self):
        res = self.build({"be": [commit("a", "ABC-1")], "fe": []}, [])
        self.assertEqual([u["state"] for u in lane(res, "be")["units"]], ["done", "todo"])
        self.assertEqual(lane(res, "fe")["units"][0]["state"], "todo")

    def test_lane_todo(self):
        res = self.build({"be": [], "fe": []}, [])
        self.assertEqual([l["state"] for l in res["lanes"]], ["todo", "todo"])
        self.assertEqual(res["warnings"], [])

    def test_lane_in_progress_without_pr(self):
        res = self.build({"be": [commit("a", "ABC-1")], "fe": []}, [])
        self.assertEqual(lane(res, "be")["state"], "in-progress")
        self.assertIsNone(lane(res, "be")["pr"])

    def test_commit_without_unit_is_not_progress(self):
        res = self.build({"be": [commit("a")], "fe": []}, [])
        self.assertEqual(lane(res, "be")["state"], "todo")

    def test_lane_in_review(self):
        res = self.build({"be": [commit("a", "ABC-1")], "fe": []}, [pr(5, "OPEN", "o/abc-1-be")])
        self.assertEqual(lane(res, "be")["state"], "in-review")
        self.assertEqual(lane(res, "be")["pr"]["number"], 5)

    def test_lane_merged(self):
        res = self.build({"be": [commit("a", "ABC-1", "ABC-2")], "fe": []},
                         [pr(5, "MERGED", "o/abc-1-be")])
        self.assertEqual(lane(res, "be")["state"], "merged")
        self.assertEqual(res["warnings"], [])

    def test_merged_lane_full_log_with_other_units_is_quiet(self):
        # full log (branch or base history) also carries other lanes' trailers
        res = self.build({"be": [commit("a", "ABC-1"), commit("b", "ABC-2"), commit("c", "ABC-3")],
                          "fe": []}, [pr(5, "MERGED", "o/abc-1-be")])
        self.assertEqual([u["state"] for u in lane(res, "be")["units"]], ["done", "done"])
        self.assertEqual(res["warnings"], [])

    def test_merged_lane_without_trailers_warns_and_stays_todo(self):
        res = self.build({"be": [], "fe": []}, [pr(5, "MERGED", "o/abc-1-be")])
        self.assertEqual(lane(res, "be")["state"], "merged")
        self.assertEqual(lane(res, "be")["units"][0]["state"], "todo")
        self.assertEqual(len(res["warnings"]), 2)

    def test_lane_closed_is_not_done(self):
        res = self.build({"be": [commit("a", "ABC-1")], "fe": []}, [pr(5, "CLOSED", "o/abc-1-be")])
        self.assertEqual(lane(res, "be")["state"], "closed")

    def test_open_beats_closed_and_merged_beats_open(self):
        head = "o/abc-1-be"
        res = self.build({"be": [], "fe": []}, [pr(5, "CLOSED", head), pr(6, "OPEN", head)])
        self.assertEqual(lane(res, "be")["state"], "in-review")
        res = self.build({"be": [], "fe": []}, [pr(6, "OPEN", head), pr(7, "MERGED", head)])
        self.assertEqual(lane(res, "be")["state"], "merged")

    def test_pr_of_other_branch_ignored(self):
        res = self.build({"be": [], "fe": []}, [pr(5, "OPEN", "o/something-else")])
        self.assertEqual(lane(res, "be")["state"], "todo")

    def test_wrong_lane_trailer_warns_and_does_not_count(self):
        res = self.build({"be": [], "fe": [commit("c", "ABC-3", "ABC-2")]}, [])
        self.assertEqual(lane(res, "be")["units"][0]["state"], "todo")
        self.assertEqual(lane(res, "be")["units"][1]["state"], "todo")
        self.assertEqual(lane(res, "fe")["units"][0]["state"], "done")
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("ABC-2", res["warnings"][0])
        self.assertIn("belongs to lane be", res["warnings"][0])

    def test_unknown_unit_warns(self):
        res = self.build({"be": [commit("a", "ZZZ-9")], "fe": []}, [])
        self.assertIn("in no lane", res["warnings"][0])
        self.assertEqual(lane(res, "be")["state"], "todo")

    def test_deterministic(self):
        logs = {"be": [commit("a", "ABC-1")], "fe": [commit("c", "ABC-3")]}
        prs = [pr(5, "OPEN", "o/abc-1-be")]
        self.assertEqual(json.dumps(self.build(logs, prs)), json.dumps(self.build(logs, prs)))


class GitModeMergedTests(unittest.TestCase):
    """git mode for a merged lane, with ledger.git_log_text and the gh call stubbed."""

    def run_status(self, refs, logs, pr_commits_data=(), base="origin/main", extra=()):
        calls, cwds = [], []
        self.cwds = cwds

        def fake_run(cmd, what, cwd=None):
            calls.append(cmd)
            cwds.append(cwd)

            class R:
                returncode, stdout = 0, ""
            r = R()
            if cmd[:2] == ["git", "rev-parse"]:
                ref = cmd[-1][:-len("^{commit}")]
                r.returncode = 0 if ref in refs else 1
            elif cmd[:2] == ["git", "log"]:
                r.stdout = logs[cmd[2]]
            elif cmd[:3] == ["gh", "pr", "view"]:
                r.stdout = json.dumps({"commits": pr_commits_data})
            return r

        lanes = {"be": {"branch": "o/abc-1-be", "units": ["ABC-1", "ABC-2"]}}
        with tempfile.TemporaryDirectory() as d:
            lp, pp = os.path.join(d, "l.json"), os.path.join(d, "p.json")
            with open(lp, "w") as f:
                json.dump(lanes, f)
            with open(pp, "w") as f:
                json.dump([pr(5, "MERGED", "o/abc-1-be")], f)
            old = ledger._run
            ledger._run = fake_run
            try:
                code, out, err = cli(["status", "--lanes", lp, "--prs-file", pp, "--base", base, "--json", *extra])
            finally:
                ledger._run = old
        return code, json.loads(out) if out else None, err, calls

    def test_branch_exists_reads_full_branch_log(self):
        full = "aaaaaaa\x1fU1: x\n\nUnit: ABC-1\n\x1e\nbbbbbbb\x1fU2: y\n\nUnit: ABC-2\n\x1e"
        code, res, err, calls = self.run_status({"origin/main", "o/abc-1-be"}, {"o/abc-1-be": full})
        self.assertEqual(code, 0, err)
        self.assertEqual([u["state"] for u in res["lanes"][0]["units"]], ["done", "done"])
        self.assertIn(["git", "log", "o/abc-1-be", ledger.GIT_FORMAT], calls)

    def test_origin_branch_preferred_over_stale_local(self):
        full = "aaaaaaa\x1fU1: x\n\nUnit: ABC-1\n\x1e"
        code, res, err, calls = self.run_status(
            {"origin/main", "o/abc-1-be", "origin/o/abc-1-be"},
            {"origin/o/abc-1-be": full, "o/abc-1-be": ""})
        self.assertEqual(code, 0, err)
        self.assertIn(["git", "log", "origin/o/abc-1-be", ledger.GIT_FORMAT], calls)
        self.assertNotIn(["git", "log", "o/abc-1-be", ledger.GIT_FORMAT], calls)
        self.assertEqual(res["lanes"][0]["units"][0]["state"], "done")

    def test_squash_body_unit_lines_anywhere_count(self):
        squash = ("5555555\x1ffeat: lane (#5)\n\n* U1: x\n\nUnit: ABC-1\n\n* U2: y\n\n"
                  "Unit: ABC-2\nCo-Authored-By: A <a@example.com>\n\x1e")
        code, res, err, _ = self.run_status({"origin/main"}, {"origin/main": squash})
        self.assertEqual(code, 0, err)
        self.assertEqual([u["state"] for u in res["lanes"][0]["units"]], ["done", "done"])
        self.assertEqual(res["warnings"], [])

    def test_unit_line_in_squash_subject_does_not_count(self):
        code, res, err, _ = self.run_status({"origin/main"}, {"origin/main": "5555555\x1fUnit: ABC-1\n\x1e"})
        self.assertEqual(res["lanes"][0]["units"][0]["state"], "todo")

    def test_pr_commits_cover_a_squash_that_lost_the_lines(self):
        commits = [{"oid": "a" * 40, "messageHeadline": "U1: x", "messageBody": "Unit: ABC-1"},
                   {"oid": "b" * 40, "messageHeadline": "U2: y", "messageBody": "Unit: ABC-2"}]
        code, res, err, calls = self.run_status({"origin/main"}, {"origin/main": "ccccccc\x1fsquash\n\x1e"},
                                                pr_commits_data=commits)
        self.assertEqual(code, 0, err)
        self.assertEqual([u["state"] for u in res["lanes"][0]["units"]], ["done", "done"])
        self.assertIn(["gh", "pr", "view", "5", "--json", "commits"], calls)

    def test_repo_dir_defaults_to_current_dir(self):
        args = ledger.make_parser().parse_args(["status", "--lanes", "x"])
        self.assertEqual(args.repo_dir, ".")
        full = "aaaaaaa\x1fU1: x\n\nUnit: ABC-1\n\x1e"
        code, _, err, calls = self.run_status({"origin/main"}, {"origin/main": full})
        self.assertEqual(code, 0, err)
        self.assertEqual(set(self.cwds), {"."})

    def test_repo_dir_runs_every_git_and_gh_call_there(self):
        commits = [{"oid": "a" * 40, "messageHeadline": "U1: x", "messageBody": "Unit: ABC-1"}]
        code, res, err, calls = self.run_status(
            {"origin/main", "o/abc-1-be"}, {"o/abc-1-be": "ccccccc\x1fsquash\n\x1e"},
            pr_commits_data=commits, extra=("--repo-dir", "/work/api"))
        self.assertEqual(code, 0, err)
        self.assertTrue(any(c[0] == "gh" for c in calls) and any(c[0] == "git" for c in calls))
        self.assertEqual(set(self.cwds), {"/work/api"})

    def test_gh_pr_list_runs_in_repo_dir(self):
        seen = []

        def fake_run(cmd, what, cwd=None):
            seen.append((cmd[:3], cwd))

            class R:
                returncode, stdout = 0, "[]"
            return R()
        old = ledger._run
        ledger._run = fake_run
        try:
            self.assertEqual(ledger.gh_prs_text("/work/web"), "[]")
        finally:
            ledger._run = old
        self.assertEqual(seen, [(["gh", "pr", "list"], "/work/web")])

    def test_default_base_is_staging(self):
        args = ledger.make_parser().parse_args(["status", "--lanes", "x"])
        self.assertEqual(args.base, "origin/staging")

    def test_branch_gone_reads_base_log(self):
        full = "aaaaaaa\x1fU1: x\n\nUnit: ABC-1\n\x1e\nbbbbbbb\x1fU2: y\n\nUnit: ABC-2\n\x1e"
        code, res, err, calls = self.run_status({"origin/main"}, {"origin/main": full})
        self.assertEqual(code, 0, err)
        self.assertEqual([u["state"] for u in res["lanes"][0]["units"]], ["done", "done"])
        self.assertIn(["git", "log", "origin/main", ledger.GIT_FORMAT], calls)

    def test_no_trailer_anywhere_stays_todo_with_warning(self):
        code, res, err, _ = self.run_status({"origin/main"}, {"origin/main": "ccccccc\x1fother\n\x1e"})
        self.assertEqual(code, 0, err)
        self.assertEqual(res["lanes"][0]["state"], "merged")
        self.assertEqual([u["state"] for u in res["lanes"][0]["units"]], ["todo", "todo"])
        self.assertEqual(len(res["warnings"]), 2)


class CliTests(unittest.TestCase):
    ARGS = ["status", "--lanes", fx("lanes.json"), "--prs-file", fx("prs.json"),
            "--git-log-file", "be-api=" + fx("be-api.log"),
            "--git-log-file", "fe=" + fx("fe.log"),
            "--git-log-file", "infra=" + fx("empty.log")]

    def test_json_output(self):
        code, out, err = cli(self.ARGS + ["--json"])
        self.assertEqual((code, err), (0, ""))
        res = json.loads(out)
        states = {l["lane"]: l["state"] for l in res["lanes"]}
        self.assertEqual(states, {"be-api": "merged", "fe": "in-review", "infra": "closed"})
        units = {u["id"]: u["state"] for l in res["lanes"] for u in l["units"]}
        self.assertEqual(units, {"ABC-1": "done", "ABC-2": "done", "ABC-3": "done",
                                 "ABC-4": "todo", "ABC-5": "todo"})
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("ABC-2", res["warnings"][0])

    def test_limit_hit_warns(self):
        prs = [pr(n, "OPEN", "x/%d" % n) for n in range(1, ledger.PR_LIMIT + 1)]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "p.json")
            with open(p, "w") as f:
                json.dump(prs, f)
            args = list(self.ARGS)
            args[args.index("--prs-file") + 1] = p
            code, out, err = cli(args + ["--json"])
        self.assertEqual(code, 0, err)
        self.assertTrue(any("limit" in w for w in json.loads(out)["warnings"]))

    def test_text_output(self):
        code, out, err = cli(self.ARGS)
        self.assertEqual(code, 0)
        self.assertIn("be-api [merged] jane/abc-100-be-api (PR #7 merged)", out)
        self.assertIn("  ABC-4 todo", out)
        self.assertIn("warning: unit ABC-2", out)

    def test_bad_gh_shape_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("a.json", '{"x": 1}'),
                               ("b.json", json.dumps([{"number": 1}])),
                               ("c.json", "not json")):
                p = os.path.join(d, name)
                with open(p, "w") as f:
                    f.write(text)
                args = list(self.ARGS)
                args[args.index("--prs-file") + 1] = p
                code, out, err = cli(args)
                self.assertEqual(code, 2, name)
                self.assertTrue(err.startswith("error: "), err)
                self.assertNotIn("Traceback", err)
                self.assertEqual(out, "")

    def test_input_errors(self):
        for argv in (["status", "--lanes", "/nonexistent.json", "--prs-file", fx("prs.json")],
                     ["status", "--lanes", fx("prs.json"), "--prs-file", fx("prs.json")],
                     self.ARGS + ["--git-log-file", "nolane=" + fx("empty.log")],
                     self.ARGS + ["--git-log-file", "garbage"],
                     self.ARGS + ["--git-log-file", "fe=/nonexistent.log"]):
            code, out, err = cli(argv)
            self.assertEqual(code, 2, argv)
            self.assertTrue(err.startswith("error: "), err)

    def test_usage_error_is_2(self):
        code, _, _ = cli([])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
