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
_SPEC = importlib.util.spec_from_file_location("repo_check", _HERE.parent / "repo_check.py")
rc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rc)

FX = _HERE / "fixtures" / "repo_check"
STAGING = str(FX / "ls_remote_with_staging.txt")
NO_STAGING = str(FX / "ls_remote_without_staging.txt")


def cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = rc.main(argv)
    return code, out.getvalue(), err.getvalue()


def parse(name):
    return rc.parse_yaml_subset((FX / "workflows" / name).read_text())


class Repo(object):
    """A temp repo built from workflow fixtures plus optional extra files."""

    def __init__(self, workflows=(), files=()):
        self.dir = tempfile.mkdtemp()
        wf = os.path.join(self.dir, ".github", "workflows")
        os.makedirs(wf)
        for w in workflows:
            shutil.copy(str(FX / "workflows" / w), wf)
        for f in files:
            p = os.path.join(self.dir, f)
            os.makedirs(os.path.dirname(p) or self.dir, exist_ok=True)
            with open(p, "w") as fh:
                fh.write("{}")

    def report(self, ls=STAGING, rulesets=None):
        return rc.check_repo(self.dir, ls, rulesets)

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class ScannerTests(unittest.TestCase):
    def test_block_on_events_and_paths(self):
        ev = rc.workflow_events(parse("ci-block.yml"))
        self.assertEqual(set(ev), {"push", "pull_request"})
        self.assertEqual(ev["push"]["paths"], ["apps/web/**", "packages/**"])
        self.assertEqual(ev["push"]["branches"], ["main", "staging"])
        self.assertEqual(ev["pull_request"]["paths-ignore"], ["docs/**"])

    def test_flow_list_on(self):
        self.assertEqual(set(rc.workflow_events(parse("flow-style.yml"))), {"push", "pull_request"})

    def test_scalar_on(self):
        self.assertEqual(rc.workflow_events(parse("plain.yml")), {"workflow_dispatch": {}})

    def test_quoted_on_key(self):
        self.assertIn("merge_group", rc.workflow_events(parse("merge-queue.yml")))

    def test_block_scalar_content_is_not_parsed(self):
        doc = parse("ci-block.yml")
        self.assertEqual(doc["concurrency"]["group"], "ci-${{ github.ref }}")
        self.assertNotIn("echo", json.dumps(doc["jobs"]["test"]).replace("steps", ""))

    def test_comment_stripped_but_hash_in_value_kept(self):
        doc = rc.parse_yaml_subset("a: b # c\nd: 'x # y'\ne: z#w\n")
        self.assertEqual(doc, {"a": "b", "d": "x # y", "e": "z#w"})

    def test_sequence_at_key_indent(self):
        doc = rc.parse_yaml_subset("on:\n  push:\n    paths:\n    - a/**\n    - b/**\nx: 1\n")
        self.assertEqual(doc["on"]["push"]["paths"], ["a/**", "b/**"])
        self.assertEqual(doc["x"], "1")

    def test_flow_map_and_list_parsing(self):
        self.assertEqual(rc._parse_flow("{a: [x, 'y z'], b: {c: d}, e: }".replace(", e: }", "}")),
                         {"a": ["x", "y z"], "b": {"c": "d"}})
        self.assertEqual(rc._parse_flow("[]"), [])
        with self.assertRaises(ValueError):
            rc._parse_flow("[a, b")

    def test_malformed_flow_falls_back_to_raw_string(self):
        doc = rc.parse_yaml_subset("on: [push, pull_request\n")
        self.assertEqual(doc["on"], "[push, pull_request")
        self.assertEqual(rc.workflow_events(doc), {"[push, pull_request": {}})

    def test_empty_and_garbage_input(self):
        self.assertEqual(rc.parse_yaml_subset(""), {})
        self.assertEqual(rc.parse_yaml_subset("just text\n- a\n"), {})
        self.assertEqual(rc.workflow_events({}), {})

    def test_tabs_and_crlf(self):
        doc = rc.parse_yaml_subset("on:\r\n  push:\r\n    paths: [a]\r\n")
        self.assertEqual(rc.workflow_events(doc)["push"]["paths"], ["a"])

    def test_job_level_flow_concurrency(self):
        found = rc.workflow_concurrency("f.yml", parse("flow-style.yml"))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["scope"], "job:lint")
        self.assertEqual(found[0]["group"], "lint-${{ github.head_ref }}")
        self.assertEqual(found[0]["cancel_in_progress"], "true")


class StagingTests(unittest.TestCase):
    def test_present(self):
        r = Repo()
        self.addCleanup(r.close)
        self.assertTrue(r.report(STAGING)["staging"]["exists"])

    def test_absent_even_with_similar_name(self):
        r = Repo()
        self.addCleanup(r.close)
        rep = r.report(NO_STAGING)
        self.assertFalse(rep["staging"]["exists"])
        self.assertTrue(any("no staging" in g for g in rep["gaps"]))

    def test_bad_ls_remote_is_input_error(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("not a ref line\n")
        self.addCleanup(os.unlink, f.name)
        r = Repo()
        self.addCleanup(r.close)
        code, _, err = cli(["--repo-dir", r.dir, "--ls-remote-file", f.name])
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))
        self.assertNotIn("Traceback", err)

    def test_git_failure_means_unknown(self):
        calls = []

        def fake(cmd, what, cwd=None):
            calls.append(cmd)

            class P:
                returncode, stdout = 128, ""
            return P()

        old, rc._run = rc._run, fake
        self.addCleanup(setattr, rc, "_run", old)
        r = Repo()
        self.addCleanup(r.close)
        rep = rc.check_repo(r.dir)
        self.assertIsNone(rep["staging"]["exists"])
        self.assertEqual(calls, [["git", "ls-remote", "--heads", "origin"]])

    def test_git_output_parsed(self):
        def fake(cmd, what, cwd=None):
            class P:
                returncode = 0
                stdout = (FX / "ls_remote_with_staging.txt").read_text()
            return P()

        old, rc._run = rc._run, fake
        self.addCleanup(setattr, rc, "_run", old)
        r = Repo()
        self.addCleanup(r.close)
        self.assertTrue(rc.check_repo(r.dir)["staging"]["exists"])


class PreviewTests(unittest.TestCase):
    def rep(self, workflows, files=()):
        r = Repo(workflows, files)
        self.addCleanup(r.close)
        return r.report()["previews"]

    def test_pull_request_workflow_with_vercel(self):
        p = self.rep(["deploy-preview.yml"])
        self.assertTrue(p["likely"])
        self.assertEqual(p["evidence"][0]["file"], ".github/workflows/deploy-preview.yml")
        self.assertIn("vercel", p["evidence"][0]["matched"])

    def test_deploy_on_main_push_only_is_not_a_preview(self):
        self.assertFalse(self.rep(["release-main.yml"])["likely"])

    def test_push_with_wildcard_branches_counts(self):
        r = Repo()
        self.addCleanup(r.close)
        with open(os.path.join(r.dir, ".github", "workflows", "w.yml"), "w") as f:
            f.write("on:\n  push:\n    branches: ['**']\njobs:\n  j:\n    steps:\n      - run: netlify deploy\n")
        self.assertTrue(r.report()["previews"]["likely"])

    def test_config_files_are_evidence(self):
        p = self.rep([], files=["vercel.json"])
        self.assertTrue(p["likely"])
        self.assertEqual(p["evidence"][0], {"file": "vercel.json", "kind": "config", "matched": []})
        self.assertTrue(self.rep([], files=["netlify.toml"])["likely"])

    def test_nothing(self):
        self.assertFalse(self.rep(["plain.yml"])["likely"])

    def test_keyword_only_in_comment_is_ignored(self):
        r = Repo()
        self.addCleanup(r.close)
        with open(os.path.join(r.dir, ".github", "workflows", "w.yml"), "w") as f:
            f.write("# deploy preview vercel\non: pull_request\njobs:\n  j:\n    steps:\n      - run: make\n")
        self.assertFalse(r.report()["previews"]["likely"])


class MergeQueueTests(unittest.TestCase):
    def test_merge_group_workflow(self):
        r = Repo(["merge-queue.yml"])
        self.addCleanup(r.close)
        q = r.report()["merge_queue"]
        self.assertTrue(q["detected"])
        self.assertEqual(q["evidence"][0]["trigger"], "merge_group")

    def test_none(self):
        r = Repo(["ci-block.yml"])
        self.addCleanup(r.close)
        self.assertFalse(r.report()["merge_queue"]["detected"])

    def test_rulesets_active_queue(self):
        r = Repo()
        self.addCleanup(r.close)
        q = r.report(rulesets=str(FX / "rulesets_queue.json"))["merge_queue"]
        self.assertTrue(q["detected"])
        self.assertEqual([e["trigger"] for e in q["evidence"]], ["merge_queue: main protection"])

    def test_rulesets_without_queue(self):
        r = Repo()
        self.addCleanup(r.close)
        self.assertFalse(r.report(rulesets=str(FX / "rulesets_none.json"))["merge_queue"]["detected"])

    def test_rulesets_bad_shape_exit_2(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write('"nope"')
        self.addCleanup(os.unlink, f.name)
        r = Repo()
        self.addCleanup(r.close)
        code, _, err = cli(["--repo-dir", r.dir, "--ls-remote-file", STAGING, "--rulesets-file", f.name])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)


    def test_rulesets_list_endpoint_without_rules_exit_2(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write('[{"id": 1, "name": "main protection", "enforcement": "active", "target": "branch"}]')
        self.addCleanup(os.unlink, f.name)
        r = Repo()
        self.addCleanup(r.close)
        code, _, err = cli(["--repo-dir", r.dir, "--ls-remote-file", STAGING, "--rulesets-file", f.name])
        self.assertEqual(code, 2)
        self.assertIn("has no 'rules'", err)
        self.assertIn("rules/branches", err)

    def test_rules_for_branch_shape(self):
        r = Repo()
        self.addCleanup(r.close)
        self.assertEqual(rc.parse_rulesets('[{"type": "merge_queue", "ruleset_id": 9}, '
                                           '{"type": "deletion", "ruleset_id": 9}]'), ["ruleset 9"])
        self.assertEqual(rc.parse_rulesets('[{"type": "deletion", "ruleset_id": 9}]'), [])

    def test_single_ruleset_object_by_id(self):
        self.assertEqual(rc.parse_rulesets(
            '{"id": 1, "name": "q", "enforcement": "active", "rules": [{"type": "merge_queue"}]}'), ["q"])


class ConcurrencyAndFiltersTests(unittest.TestCase):
    def setUp(self):
        self.r = Repo(["ci-block.yml", "flow-style.yml", "plain.yml", "shorthand-concurrency.yml"])
        self.addCleanup(self.r.close)
        self.rep = self.r.report()

    def test_concurrency_groups(self):
        got = {(c["file"].split("/")[-1], c["scope"]): c["group"] for c in self.rep["concurrency"]}
        self.assertEqual(got[("ci-block.yml", "workflow")], "ci-${{ github.ref }}")
        self.assertEqual(got[("flow-style.yml", "job:lint")], "lint-${{ github.head_ref }}")
        self.assertEqual(got[("shorthand-concurrency.yml", "workflow")], "shared-group")
        self.assertEqual(len(got), 3)

    def test_gap_for_workflow_without_concurrency(self):
        # plain.yml is manual-only so it is not listed; every CI workflow here has concurrency
        self.assertFalse(any("without concurrency" in g for g in self.rep["gaps"]))
        r = Repo(["release-main.yml"])
        self.addCleanup(r.close)
        self.assertTrue(any("release-main.yml" in g for g in r.report()["gaps"]))

    def test_path_filters(self):
        self.assertEqual(len(self.rep["path_filters"]), 1)
        f = self.rep["path_filters"][0]
        self.assertTrue(f["file"].endswith("ci-block.yml"))
        self.assertEqual(sorted(f["filters"]), ["pull_request.paths-ignore", "push.paths"])

    def test_no_path_filters_gap(self):
        r = Repo(["flow-style.yml"])
        self.addCleanup(r.close)
        rep = r.report()
        self.assertEqual(rep["path_filters"], [])
        self.assertIn("no workflow filters by paths", rep["gaps"])


class GraphifyTests(unittest.TestCase):
    def test_graph_and_refresh_workflow(self):
        r = Repo(["graphify-refresh.yml"], files=["graphify-out/graph.json"])
        self.addCleanup(r.close)
        g = r.report()["graphify"]
        self.assertTrue(g["present"] and g["refresh_workflow"])

    def test_graph_without_workflow_is_a_gap(self):
        r = Repo(["plain.yml"], files=["graphify-out/graph.json"])
        self.addCleanup(r.close)
        rep = r.report()
        self.assertTrue(rep["graphify"]["present"])
        self.assertFalse(rep["graphify"]["refresh_workflow"])
        self.assertIn("graphify repo without the refresh workflow", rep["gaps"])

    def test_not_a_graphify_repo(self):
        r = Repo(["graphify-refresh.yml"])
        self.addCleanup(r.close)
        g = r.report()["graphify"]
        self.assertFalse(g["present"])
        self.assertTrue(g["refresh_workflow"])
        self.assertFalse(any("graphify repo" in x for x in r.report()["gaps"]))

    def test_refresh_detected_by_command_in_other_file(self):
        r = Repo()
        self.addCleanup(r.close)
        with open(os.path.join(r.dir, ".github", "workflows", "wave.yml"), "w") as f:
            f.write("on: push\njobs:\n  j:\n    steps:\n      - run: graphify update .\n")
        self.assertTrue(r.report()["graphify"]["refresh_workflow"])


class CliTests(unittest.TestCase):
    def test_json_output_and_exit_zero_with_gaps(self):
        r = Repo(["release-main.yml"])
        self.addCleanup(r.close)
        code, out, err = cli(["--repo-dir", r.dir, "--ls-remote-file", NO_STAGING, "--json"])
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertFalse(res["staging"]["exists"])
        self.assertTrue(res["gaps"])

    def test_text_output(self):
        r = Repo(["ci-block.yml"])
        self.addCleanup(r.close)
        code, out, _ = cli(["--repo-dir", r.dir, "--ls-remote-file", STAGING])
        self.assertEqual(code, 0)
        self.assertIn("staging: yes", out)
        self.assertIn("merge queue: not detected", out)

    def test_missing_repo_dir_exit_2(self):
        code, _, err = cli(["--repo-dir", "/nonexistent/dir", "--ls-remote-file", STAGING])
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_bad_flag_exit_2(self):
        code, _, _ = cli(["--bogus"])
        self.assertEqual(code, 2)

    def test_repo_without_workflows_dir(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        code, out, _ = cli(["--repo-dir", d, "--ls-remote-file", STAGING, "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["workflows"], [])


if __name__ == "__main__":
    unittest.main()
