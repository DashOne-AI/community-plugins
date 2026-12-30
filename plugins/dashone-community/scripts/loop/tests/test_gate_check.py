import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import time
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


LINK = ["--parent", "ABC-10", "--body-file", str(FX / "body_good.md")]


def args(prs="prs_clean.json", diff="diff_clean.txt", behind="0", owned=("apps/web/**",), extra=()):
    a = ["--lane", LANE, "--prs-file", fx(prs), "--diff-file", fx(diff), "--behind-count", behind,
         "--owned"] + list(owned) + LINK
    return a + list(extra)


def statuses(out):
    return {c["check"]: c["status"] for c in json.loads(out)["checks"]}


class CheckTests(unittest.TestCase):
    def test_all_pass(self):
        code, out, err = cli(args(extra=["--json"]))
        self.assertEqual(code, 0, err)
        self.assertEqual(statuses(out), {"freshness": "PASS", "overlap": "PASS", "parent-link": "PASS",
                                         "graphify-out": "PASS"})
        self.assertEqual(json.loads(out)["status"], "PASS")

    def test_text_output(self):
        code, out, _ = cli(args())
        self.assertEqual(code, 0)
        self.assertIn("PASS freshness", out)
        self.assertTrue(out.rstrip().endswith("gate checks: PASS"))

    def test_freshness_fail_only(self):
        code, out, _ = cli(args(behind="3", extra=["--json"]))
        self.assertEqual(code, 1)
        self.assertEqual(statuses(out), {"freshness": "FAIL", "overlap": "PASS", "parent-link": "PASS",
                                         "graphify-out": "PASS"})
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
             fx("diff_clean.txt"), "--behind-count", "0", "--owned", "services/api/**"] + LINK
        self.assertEqual(cli(a)[0], 0)

    def test_graphify_fail_only(self):
        code, out, _ = cli(args(diff="diff_graphify.txt", extra=["--json"]))
        self.assertEqual(code, 1)
        s = statuses(out)
        self.assertEqual((s["freshness"], s["overlap"], s["graphify-out"]), ("PASS", "PASS", "FAIL"))

    def test_multiple_fails_reported_together(self):
        code, out, _ = cli(args(prs="prs_overlap.json", diff="diff_graphify.txt", behind="1", extra=["--json"]))
        self.assertEqual(code, 1)
        self.assertEqual(statuses(out), {"freshness": "FAIL", "overlap": "FAIL", "parent-link": "PASS",
                                         "graphify-out": "FAIL"})

    def test_glob_owned_matching(self):
        self.assertEqual(gc.check_overlap(["apps/**/a.tsx"], [{"number": 1, "head": "x", "files": ["apps/web/src/a.tsx"]}], LANE)["status"], "FAIL")
        self.assertEqual(gc.check_overlap(["apps/*"], [{"number": 1, "head": "x", "files": ["apps/web/src/a.tsx"]}], LANE)["status"], "PASS")
        self.assertEqual(gc.check_overlap(["README.md"], [{"number": 1, "head": "x", "files": ["README.md"]}], LANE)["status"], "FAIL")

    def test_owned_file_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(["apps/web/**"], f)
        self.addCleanup(os.unlink, f.name)
        a = ["--lane", LANE, "--prs-file", fx("prs_overlap.json"), "--diff-file", fx("diff_clean.txt"),
             "--behind-count", "0", "--owned-file", f.name] + LINK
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
                "--behind-count", "0", "--owned", "a"] + LINK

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
        err = self.err(["--lane", LANE, "--prs-file", fx("prs_clean.json"), "--diff-file",
                        fx("diff_clean.txt"), "--behind-count", "0"] + LINK)
        self.assertIn("owned files", err)

    def test_bad_owned_file(self):
        self.err(["--lane", LANE, "--owned-file", self.write('{"a": 1}')] + LINK)

    def test_missing_file(self):
        self.err(["--lane", LANE, "--prs-file", "/nonexistent.json", "--behind-count", "0", "--diff-file",
                  fx("diff_clean.txt"), "--owned", "a"] + LINK)

    def test_missing_lane_is_usage_error(self):
        code, _, _ = cli(["--owned", "a"] + LINK)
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
                    "--behind-count", "0", flag + "=--upload-pack=evil"] + extra + LINK
            err = self.err(argv)
            self.assertIn(flag, err)

    def test_bad_sha(self):
        self.err(args(extra=["--cache-file", "/tmp/never-written.json", "--base-sha", "nothex", "--lane-sha", LANE_SHA]))


GOOD_VIEW = json.dumps({"body": "Part of ABC-10\r\n\r\nPart of ABC-11\r\n"})


class GitStubTests(unittest.TestCase):
    """The git and gh calls, with gc._run stubbed."""

    def run_gate(self, outputs, extra=(), lane=LANE):
        calls = []

        def fake(cmd, what, cwd=None):
            calls.append(cmd)

            class P:
                returncode = 0
                stdout = ""
            p = P()
            key = tuple(cmd[:3])
            if key in outputs:
                v = outputs[key]
                if isinstance(v, int):
                    p.returncode = v
                else:
                    p.stdout = v
            return p

        old, gc._run = gc._run, fake
        self.addCleanup(setattr, gc, "_run", old)
        code, out, err = cli(["--lane", lane, "--owned", "apps/web/**", "--json", "--parent", "ABC-10"]
                             + list(extra))
        return code, out, err, calls

    def test_all_through_git_and_gh(self):
        outs = {("git", "rev-list", "--count"): "0\n", ("git", "diff", "--name-only"): "a.txt\n",
                ("gh", "pr", "list"): Path(fx("prs_clean.json")).read_text(),
                ("gh", "pr", "view"): GOOD_VIEW}
        code, out, err, calls = self.run_gate(outs)
        self.assertEqual(code, 0, err)
        self.assertIn(["git", "rev-list", "--count", LANE + "..origin/staging"], calls)
        self.assertIn(["git", "diff", "--name-only", "origin/staging..." + LANE], calls)
        self.assertIn(["gh", "pr", "list"], [c[:3] for c in calls])
        self.assertIn(["gh", "pr", "view", LANE, "--json", "body"], calls)

    def test_pr_view_strips_origin_from_lane(self):
        outs = {("git", "rev-list", "--count"): "0\n", ("gh", "pr", "list"): "[]",
                ("gh", "pr", "view"): GOOD_VIEW}
        code, _, err, calls = self.run_gate(outs, lane="origin/" + LANE)
        self.assertEqual(code, 0, err)
        self.assertIn(["gh", "pr", "view", LANE, "--json", "body"], calls)

    def test_pr_view_failure_exit_2(self):
        outs = {("git", "rev-list", "--count"): "0\n", ("gh", "pr", "list"): "[]", ("gh", "pr", "view"): 1}
        code, _, err, _ = self.run_gate(outs)
        self.assertEqual(code, 2)
        self.assertIn("gh pr view failed", err)

    def test_pr_view_is_parsed_strictly(self):
        for bad in ("{oops", "[]", "{}", '{"body": null}', '{"body": 1}', '{"body": "x", "title": "t"}'):
            outs = {("git", "rev-list", "--count"): "0\n", ("gh", "pr", "list"): "[]",
                    ("gh", "pr", "view"): bad}
            code, _, err, _ = self.run_gate(outs)
            self.assertEqual(code, 2, bad)
            self.assertTrue(err.startswith("error:"), err)

    def test_git_failure_exit_2(self):
        code, _, err, _ = self.run_gate({("git", "rev-list", "--count"): 128})
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_gh_failure_exit_2(self):
        outs = {("git", "rev-list", "--count"): "0\n", ("gh", "pr", "list"): 1}
        code, _, err, _ = self.run_gate(outs)
        self.assertEqual(code, 2)
        self.assertIn("gh pr list failed", err)

    def test_rev_parse_used_for_cache_key(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        cache = os.path.join(d, "c.json")
        outs = {("git", "rev-parse", "--verify"): BASE_SHA + "\n", ("git", "rev-list", "--count"): "0\n",
                ("git", "diff", "--name-only"): "", ("gh", "pr", "list"): "[]",
                ("gh", "pr", "view"): GOOD_VIEW}
        code, out, err, calls = self.run_gate(outs, ["--cache-file", cache])
        self.assertEqual(code, 0, err)
        self.assertEqual([c for c in calls if c[1] == "rev-parse"][0][-1], "origin/staging^{commit}")


class ParentLinkTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def body(self, text):
        path = os.path.join(self.d, "body.md")
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return path

    def argv(self, text, parent="ABC-10", extra=()):
        flags = ["--no-parent"] if parent is None else ["--parent", parent]
        return ["--lane", LANE, "--prs-file", fx("prs_clean.json"), "--diff-file", fx("diff_clean.txt"),
                "--behind-count", "0", "--owned", "apps/web/**", "--body-file", self.body(text),
                "--json"] + flags + list(extra)

    def link(self, text, parent="ABC-10"):
        code, out, err = cli(self.argv(text, parent))
        self.assertIn(code, (0, 1), err)
        check = [c for c in json.loads(out)["checks"] if c["check"] == "parent-link"][0]
        self.assertEqual(code, 0 if check["status"] == "PASS" else 1)
        return check["status"], check["evidence"]

    def assertLink(self, status, bodies, parent="ABC-10"):
        for text in bodies:
            with self.subTest(parent=parent, body=text):
                self.assertEqual(self.link(text, parent)[0], status)

    def test_parent_linked_only_in_prose_fails(self):
        status, evidence = self.link("Plan: [ABC-10](https://linear.app/example/issue/ABC-10)\n\n"
                                     "Part of ABC-11\n")
        self.assertEqual(status, "FAIL")
        self.assertIn("no `Part of ABC-10`", evidence)
        self.assertLink("FAIL", ["Part of ABC-11 (plan: ABC-10)\n"])

    def test_good_bodies_pass(self):
        self.assertLink("PASS", [
            "Part of ABC-10\nPart of ABC-11\n",
            "- Part of ABC-10\n", "* [x] Part of ABC-10\n", "- [ ] Part of: ABC-10.\n", "1. Part of ABC-10\n",
            "**Part of** ABC-10\n", "part of abc-10\n",
            "Part of [ABC-10](https://linear.app/example/issue/ABC-10)\n",
            "Part of ABC-11, ABC-10\n",
            "Closes ABC-11\nPart of ABC-10\n",
            "Part of ABC-10\r\n\r\nCloses ABC-11 and ABC-12\r\n",
            "Part of ABC-10\nWe fixed the header. Closes [ABC-11](https://linear.app/example/issue/ABC-11)\n",
        ])

    def test_closing_the_parent_fails(self):
        words = ("close closes closed closing fix fixes fixed fixing resolve resolves resolved resolving "
                 "complete completes completed completing").split()
        for word in words:
            for form in (word, word.upper(), word.capitalize() + ":"):
                self.assertLink("FAIL", ["Part of ABC-10\n%s ABC-10\n" % form])

    def test_closing_the_parent_in_a_list_or_link_fails(self):
        status, evidence = self.link("Part of ABC-10\nCloses ABC-11, ABC-10\n")
        self.assertEqual(status, "FAIL")
        self.assertIn("closes the parent", evidence)
        self.assertIn("Closes ABC-11, ABC-10", evidence)
        self.assertNotIn("no `Part of", evidence)
        self.assertLink("FAIL", ["Part of ABC-10\n" + t for t in (
            "Fixes ABC-11 and ABC-10\n", "Resolves ABC-11, ABC-12, and ABC-10\n", "Closes ABC-11 & ABC-10\n",
            "Closes [ABC-10](https://linear.app/example/issue/ABC-10)\n",
            "Closes [ABC-11](https://linear.app/example/issue/ABC-11), [ABC-10](https://example.com/x)\n",
            "Fixes https://linear.app/example/issue/ABC-10/some-title\n",
            "- [x] Resolves: **ABC-10**\n", "**Closes:** abc-10\n")])

    def test_closing_with_no_part_of_reports_both(self):
        status, evidence = self.link("Closes ABC-10\n")
        self.assertEqual(status, "FAIL")
        self.assertIn("no `Part of ABC-10`", evidence)
        self.assertIn("closes the parent", evidence)

    def test_empty_body_fails(self):
        self.assertLink("FAIL", ["", "\n\n"])

    def test_ids_match_whole(self):
        self.assertLink("FAIL", ["Part of ABC-10\n", "Part of XABC-1\n"], parent="ABC-1")
        self.assertLink("FAIL", ["Part of ABC-1\n"], parent="ABC-10")
        self.assertLink("PASS", ["Part of ABC-1\nCloses ABC-10\n",
                                 "Part of ABC-1\nCloses https://linear.app/example/issue/ABC-10\n"],
                        parent="ABC-1")
        self.assertLink("PASS", ["Part of ABC-10\nCloses ABC-1\n"], parent="ABC-10")

    def test_code_and_comments_are_ignored(self):
        self.assertLink("FAIL", [
            "```\nPart of ABC-10\n```\n", "~~~md\nPart of ABC-10\n~~~\n", "```\nPart of ABC-10\n",
            "- item\n\n  ```sh\n  Part of ABC-10\n  ```\n", "````\n```\nPart of ABC-10\n````\n",
            "<!-- Part of ABC-10 -->\n", "<!--\nPart of ABC-10\n-->\n", "`Part of ABC-10`\n",
            "Part of `ABC-10`\n", "``\nPart of ABC-10\n``\n",
        ])
        self.assertLink("PASS", [
            "Part of ABC-10\n```\nCloses ABC-10\n```\n", "Part of ABC-10\n<!-- Closes ABC-10 -->\n",
            "Part of ABC-10\nNever write `Closes ABC-10` here.\n",
            "```\ncode\n```\nPart of ABC-10\n", "<!-- ``` -->\nPart of ABC-10\n",
            "```\n<!--\n```\nPart of ABC-10\n", "A lone ` tick.\n\nPart of ABC-10\n\nAnother ` tick.\n",
        ])

    def test_github_parent(self):
        self.assertLink("PASS", ["Part of #12\nCloses #13\n", "Part of #12\nCloses #120\n"], parent="#12")
        self.assertLink("FAIL", ["Part of #120\n", "Part of other/repo#12\n", "Part of #12\nFixes #12\n",
                                 "Part of #12\nCloses acme/app#12\n",
                                 "Part of #12\nCloses https://github.com/acme/app/issues/12\n"],
                        parent="#12")
        self.assertLink("PASS", ["Part of acme/app#12\n", "Part of https://github.com/acme/app/issues/12\n",
                                 "Part of acme/app#12\nCloses other/repo#12\n"], parent="acme/app#12")
        self.assertLink("FAIL", ["Part of #12\n", "Part of other/repo#12\n",
                                 "Part of acme/app#12\nCloses #12\n",
                                 "Part of acme/app#12\nCloses acme/app#12\n"], parent="acme/app#12")

    # ---------------- links and URLs reduce to one reference

    URL = "https://linear.app/e/issue/"

    def closes(self, *tails, parent="ABC-10"):
        return ["Part of %s\n%s\n" % (parent, t) for t in tails]

    def test_links_reduce_to_the_issue_in_the_path(self):
        u = self.URL
        self.assertLink("FAIL", self.closes(
            'Closes [ABC-10](%sABC-10 "Plan")' % u, "Closes [ABC-10](%sABC-10 'Plan')" % u,
            "Closes [[ABC-10]](%sABC-10)" % u, "Closes [[P] title](%sABC-10/x)" % u,
            r"Closes [\[P\] Plan](%sABC-10/p-plan)" % u, "Closes [ABC-10 [P] Plan](%sABC-10)" % u,
            'Closes [ABC-11](%sABC-11 "U1"), ABC-10' % u, "Closes [`ABC-10`](%sABC-10)" % u,
            'Closes <a href="%sABC-10">x</a>' % u, "Closes %sABC-10?x=1" % u,
            "Closes linear.app/e/issue/ABC-10", "Closes https://Linear.App/e/issue/ABC-10",
            "Closes [p](LINEAR.APP/e/issue/abc-10)", "Fixes: %sABC-10." % u,
            "Closes [the plan][p]\n\n[p]: %sABC-10" % u))
        self.assertLink("PASS", self.closes(
            "Closes [ABC-11](%sABC-11/abc-10-follow-up)" % u,
            "Closes [ABC-11: follow-up to ABC-10](%sABC-11)" % u,
            "Closes [ABC-10](%sABC-11)" % u, "Closes [ABC-10 follow-up](https://example.com/x)"))
        self.assertLink("FAIL", [
            "Part of [ABC-11](%sABC-11/abc-10-follow-up)\n" % u, "Part of [the plan](%sABC-10x)\n" % u,
            "Part of [x](https://example.com/?q=ABC-10)\n", "Part of https://example.com/issue/ABC-10\n",
            "Part of [ABC-10](%sABC-11)\n" % u])
        self.assertLink("PASS", [
            'Part of [ABC-10](%sABC-10 "Plan")\n' % u, "Part of <%sABC-10>\n" % u,
            "Part of [[P] title](%sABC-10/x)\n" % u, "Part of [ABC-10](https://example.com/x)\n",
            "Part of: [ABC-10]\n", "Part of (ABC-10)\n", "Part of linear.app/e/issue/ABC-10\n"])

    def test_right_boundary(self):
        self.assertLink("FAIL", ["Part of ABC-10x\n", "Part of ABC-10-4\n", "Part of ABC-10_b\n",
                                 "Part of ABC-10-x\n"])
        self.assertLink("PASS", self.closes("Closes ABC-10x", "Closes ABC-10-4", "Closes ABC-10_b"))
        self.assertLink("FAIL", self.closes("Closes ABC-10-x", "Closes __ABC-10__"))
        self.assertLink("FAIL", ["Part of #12x\n", "Part of #12_b\n"], parent="#12")

    def test_indented_code_and_pre(self):
        self.assertLink("FAIL", [
            "Example:\n\n    Part of ABC-10\n", "\tPart of ABC-10\n", "<pre>\nPart of ABC-10\n</pre>\n",
            '<PRE lang="x">\nPart of ABC-10\n</PRE>\n', "a <pre>Part of ABC-10</pre> b\n",
            "- [x] U1\n\n      Part of ABC-10\n", "# Title\n    Part of ABC-10\n"])
        self.assertLink("PASS", [
            "- item\n\n    Part of ABC-10\n", "- item\n  - sub\n\n  more\n\n    Part of ABC-10\n",
            "text\n    Part of ABC-10\n", "<pre>x</pre>\nPart of ABC-10\n"])
        self.assertLink("PASS", self.closes("\n    Closes ABC-10"))
        # no blank line before: a paragraph continuation, not code
        self.assertLink("FAIL", self.closes("    Closes ABC-10", "x\n    ```\nCloses ABC-10"))

    def test_code_span_and_blocks_end_at_block_boundaries(self):
        self.assertLink("FAIL", self.closes(
            "- it has a ` tick\n- Closes ABC-10\n- another ` tick", "# a ` b\nCloses ABC-10\n# c ` d",
            "a ` b\n> Closes ABC-10\n> ` c", "an \\` escaped\nCloses ABC-10\nand \\` again",
            "> ```\n> code\n\nCloses ABC-10", "- ```\n  code\n\nCloses ABC-10",
            "text <!-- a\n\nCloses ABC-10\n\nb -->", "<!-->\nCloses ABC-10\n<!-- x -->"))
        self.assertLink("PASS", ["Uses a ` tick\n- Part of ABC-10\n- x ` y\n",
                                 "<details>\n<summary>x</summary>\n\nPart of ABC-10\n</details>\n",
                                 "```js title=`x`\n\nPart of ABC-10\n", "~~~\n```\n~~~\nPart of ABC-10\n"])

    def test_part_of_anywhere_in_a_sentence(self):
        self.assertLink("PASS", [
            "Some description of the change. Part of ABC-10.\n",
            "- [x] U11, name of unit. Part of ABC-10\n", "Part of ABC-10. **Do not deploy yet.**\n",
            "Refs ABC-11, part of ABC-10\n", "## Part of ABC-10\n", "Part of the ABC-10 plan\n",
            "Part of parent ABC-10\n", "_Part of ABC-10_\n", "| Part of ABC-10 |\n",
            "\ufeffPart of ABC-10\n", "Part of\u00a0ABC-10\n", "Part of ABC-10 (parent)\n",
            "Part of ABC-11 and part of ABC-10\n"])
        self.assertLink("FAIL", ["Counterpart of ABC-10\n", "Part of the plan in ABC-10\n"])

    def test_more_closing_forms(self):
        self.assertLink("FAIL", self.closes(
            "_Closes_ ABC-10", "__Closes__ ABC-10", "**Closes** ABC-10",
            "Closes:\n- ABC-11\n- ABC-10", "Closes:\n\n* ABC-11 the thing\n* ABC-10", "Closes:\nABC-10",
            "Closes ABC-11,\nABC-10", "Closes ABC-11 ABC-10", "Closes ABC-11; ABC-10",
            "Closes ABC-11/ABC-10", "Closes ABC-11 + ABC-10", "Closes ABC-11 y ABC-10",
            "Closes ABC-11 or ABC-10", "Closes ABC-11 (U1), ABC-10 (parent)", "Closes ABC-11,ABC-10",
            "Closes ABC-11 , ABC-10", "Closes issue ABC-10", "Closes issues ABC-11, ABC-10",
            "Closes parent ABC-10", "Closes (ABC-10)", 'Closes "ABC-10"', "Closes [ABC-10]",
            "Closes [ABC-10][p]", "Closes\u00a0ABC-10", "Closes  -  ABC-10", "Closes \u2014 ABC-10",
            "Closes #ABC-10", "Closes ~~ABC-11~~, ABC-10", "Closes <b>ABC-10</b>", "fix(ABC-10): x",
            "Closes <!-- x --> ABC-10", "Closes ABC-11, <!-- x -->ABC-10", "| Closes ABC-10 |",
            "Closes ABC-11, and\u00a0ABC-10", "This does not close ABC-10."))
        self.assertLink("PASS", self.closes(
            "Fixes the leak described in ABC-10", "Closes ABC-11 (part of ABC-10)",
            "- [x] U1 Closes ABC-11, part of ABC-10", "Closes ABC-11 and Part of ABC-10",
            "Fixed. ABC-10 stays open", "Closes ABC-11, ABC-100", "Completed\n\n- ABC-10",
            "Closes ABC-11\nABC-10 stays open", "Closes:\n- ABC-11\n\nNotes on ABC-10"))

    def test_a_neighbouring_id_is_not_a_list_member(self):
        u = "https://linear.app/e/issue/"
        for text in ("- [ ] U1: Part of ABC-11 (parent ABC-10). Missing: live test\n",
                     "Part of ABC-11 (ABC-10)\n", "Part of ABC-11 [ABC-10]\n", "Part of ABC-11, parent ABC-10\n",
                     "| U1 | Part of ABC-11 | ABC-10 |\n",
                     "Part of [ABC-11](%sABC-11/u1) ([ABC-10](%sABC-10/plan))\n" % (u, u),
                     "Part of ABC-11 ABC-10\n", "Part of ABC-11; ABC-10\n", "Part of ABC-11/ABC-10\n",
                     "Part of ABC-11 + ABC-10\n", "Part of ABC-11 or ABC-10\n",
                     "Part of ABC-11 and the parent ABC-10\n"):
            with self.subTest(body=text):
                status, evidence = self.link(text)
                self.assertEqual(status, "FAIL")
                self.assertIn("no `Part of ABC-10`", evidence)
        self.assertLink("PASS", ["Part of ABC-11, ABC-10\n", "Part of ABC-11 and ABC-10\n",
                                 "Part of ABC-11 & ABC-10\n", "Part of ABC-11, and ABC-10\n",
                                 "Part of ABC-11 (U1), ABC-10\n"])
        self.assertLink("PASS", self.closes(
            "- [x] U1: Closes ABC-11 (parent ABC-10)", "- [x] U1: Closes ABC-11 (ABC-10)",
            "Closes ABC-11 [ABC-10]", "Closes ABC-11, parent ABC-10 stays open", "| U1 | Closes ABC-11 | ABC-10 |"))
        self.assertLink("FAIL", self.closes("Closes ABC-11 (U1), ABC-10 (parent)", "Closes ABC-11 (U1) ABC-10"))

    def test_filler_words_before_an_id(self):
        self.assertLink("FAIL", self.closes(
            "Closes parent issue ABC-10", "Closes the epic ABC-10", "Closes our parent ticket ABC-10",
            "Closes ABC-11, ABC-12 and the parent ABC-10", "Closes ABC-11 and parent issue ABC-10",
            "Closes:\n- ABC-11\n- the epic ABC-10"))
        self.assertLink("PASS", ["Part of epic ABC-10\n", "Part of parent issue ABC-10\n",
                                 "Part of our parent epic ABC-10\n"])

    def test_emphasised_keyword_with_a_colon_and_a_list(self):
        self.assertLink("FAIL", self.closes("**Closes:**\n- ABC-10", "_Closes:_\n- ABC-11\n- ABC-10",
                                            "**Closes**:\n- ABC-10"))
        self.assertLink("PASS", ["**Part of:**\n- ABC-10\n"])

    def test_github_forms(self):
        url = "https://github.com/a/b/issues/"
        self.assertLink("FAIL", ["Part of #12\nCloses GH-12\n", "Part of #12\nCloses #13 #12\n",
                                 "Part of #12\nCloses github.com/a/b/issues/12\n"], parent="#12")
        self.assertLink("PASS", ["Part of GH-12\n", "Part of #12\nCloses %s13#12\n" % url], parent="#12")
        self.assertLink("FAIL", ["Part of [x](%s7#12)\n" % url], parent="#12")
        self.assertLink("FAIL", ["Part of a/b#12\nCloses GH-12\n",
                                 "Part of a/b#12\nCloses https://GitHub.com/a/b/issues/12\n"], parent="a/b#12")
        self.assertLink("PASS", ["Part of [#12](%s12)\n" % url, "Part of GitHub.com/a/b/issues/12\n"],
                        parent="a/b#12")
        status, evidence = self.link("Part of %s12\n" % url, parent="#12")
        self.assertEqual(status, "FAIL")
        self.assertIn("--parent a/b#12", evidence)

    def test_no_slow_backtracking(self):
        n = 20000
        cases = ["Closes " + "_" * n, "Closes " + "*" * n + "x", "part of " + "_" * n, "` `` " * n,
                 "<!--" * n, "x <!--\n" * n, "Closes " + "ABC-11, " * n, "Closes " + "[" * n,
                 " " * (3 * n) + "x", "~~~\n" * n, " \n" * n, "a ` b `` c\n" * n, "Closes " + "a" * (3 * n),
                 ">" * (3 * n), "<a " * n, "[a](" * n, "](" * n, "fix-1, " * n, "Closes (" * n,
                 "<pre>" * n, "[x]" * n + "(" * n, "Closes ABC-1 " + "(a) " * n, "Closes ABC-1 " + "[a] " * n,
                 "Closes " + "the " * n, "Closes ABC-1 " + "and the " * n, "Closes ABC-1 (" + "a" * (3 * n), "https://" * n, "Closes:\n" * n, "- a\n" + "  " * n + "- b"]
        for body in cases:
            with self.subTest(body=body[:20]):
                start = time.perf_counter()
                gc.check_parent_link(body, "ABC-10")
                self.assertLess(time.perf_counter() - start, 0.8)

    def test_help_names_the_github_forms(self):
        code, out, _ = cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("GH-12", out)

    def test_no_parent(self):
        for text in ("", "Closes ABC-10\n"):
            status, evidence = self.link(text, parent=None)
            self.assertEqual(status, "PASS")
            self.assertIn("no parent", evidence)

    def test_runs_on_cache_hit(self):
        shas = ["--cache-file", os.path.join(self.d, "c.json"), "--base-sha", BASE_SHA, "--lane-sha", LANE_SHA]
        self.assertEqual(cli(self.argv("Part of ABC-10\n", extra=shas))[0], 0)
        code, out, _ = cli(self.argv("Closes ABC-10\n", extra=shas))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["status"], "FAIL")
        self.assertEqual(statuses(out), {"freshness": "SKIP", "overlap": "PASS", "parent-link": "FAIL",
                                         "graphify-out": "SKIP"})

    def test_fail_is_not_cached(self):
        cache = os.path.join(self.d, "c.json")
        shas = ["--cache-file", cache, "--base-sha", BASE_SHA, "--lane-sha", LANE_SHA]
        self.assertEqual(cli(self.argv("nothing\n", extra=shas))[0], 1)
        self.assertFalse(os.path.exists(cache))

    def test_flags(self):
        base = ["--lane", LANE, "--prs-file", fx("prs_clean.json"), "--diff-file", fx("diff_clean.txt"),
                "--behind-count", "0", "--owned", "a", "--body-file", fx("body_good.md")]
        self.assertEqual(cli(base + ["--parent", "ABC-10"])[0], 0)
        self.assertEqual(cli(base)[0], 2)
        self.assertEqual(cli(base + ["--parent", "ABC-10", "--no-parent"])[0], 2)
        for bad in ("", "ABC", "10", "ABC-", "ABC-10 ", "ABC-10,ABC-11", "12", "#", "repo#12",
                    "https://linear.app/example/issue/ABC-10"):
            with self.subTest(parent=bad):
                code, _, err = cli(base + ["--parent", bad])
                self.assertEqual(code, 2)
                self.assertIn("--parent", err)

    def test_missing_body_file_exit_2(self):
        code, _, err = cli(["--lane", LANE, "--prs-file", fx("prs_clean.json"), "--diff-file",
                            fx("diff_clean.txt"), "--behind-count", "0", "--owned", "a", "--parent", "ABC-10",
                            "--body-file", "/nonexistent.md"])
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"), err)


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
                           + LINK + self.shas)
        self.assertEqual(code, 0)
        res = json.loads(out)
        self.assertEqual(res["status"], "SKIP")
        self.assertEqual(statuses(out), {"freshness": "SKIP", "overlap": "PASS", "parent-link": "PASS",
                                         "graphify-out": "SKIP"})

    def test_cache_hit_still_fails_on_overlap(self):
        cli(args(extra=self.shas))
        code, out, _ = cli(["--lane", LANE, "--owned", "apps/web/**", "--prs-file", fx("prs_overlap.json")]
                           + LINK + self.shas)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["status"], "FAIL")
        self.assertEqual(statuses(out)["overlap"], "FAIL")
        self.assertIn(gc.cache_key(BASE_SHA, LANE_SHA), self.load()["passed"])  # not erased

    def test_cache_hit_needs_prs(self):
        cli(args(extra=self.shas))
        code, _, err = cli(["--lane", LANE, "--owned", "a", "--prs-file", "/nonexistent"]
                           + LINK + self.shas)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_skip_text(self):
        cli(args(extra=self.shas))
        code, out, _ = cli(["--lane", LANE, "--owned", "a", "--cache-file", self.cache,
                            "--prs-file", fx("prs_clean.json"),
                            "--base-sha", BASE_SHA, "--lane-sha", LANE_SHA] + LINK)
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
