import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "lanes", Path(__file__).resolve().parents[1] / "lanes.py")
lanes = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(lanes)

PATH_MAP = {"fe": ["apps/web/**"], "be-api": ["services/api/**"], "infra": ["infra/**"]}


def unit(uid, owned, deps=None, isolate=None):
    u = {"id": uid, "owned": owned}
    if deps is not None:
        u["depends_on"] = deps
    if isolate is not None:
        u["isolate"] = isolate
    return u


def build(units, path_map=None, default=None):
    return lanes.build(lanes.parse_units(units), lanes.parse_path_map(path_map or PATH_MAP), default)


class GlobTests(unittest.TestCase):
    def test_double_star(self):
        m = lanes.glob_match
        self.assertTrue(m("apps/web/**", "apps/web/src/a/b.ts"))
        self.assertTrue(m("apps/web/**", "apps/web/x.ts"))
        self.assertFalse(m("apps/web/**", "apps/webx/x.ts"))
        self.assertTrue(m("**/*.md", "docs/a/b.md"))
        self.assertTrue(m("**/*.md", "a.md"))
        self.assertTrue(m("a/**/c", "a/c"))
        self.assertTrue(m("a/**/c", "a/b/b/c"))
        self.assertFalse(m("a/**/c", "a/b/d"))

    def test_single_star_stays_in_segment(self):
        m = lanes.glob_match
        self.assertTrue(m("apps/*/src", "apps/web/src"))
        self.assertFalse(m("apps/*/src", "apps/web/x/src"))
        self.assertTrue(m("infra/*.tf", "infra/main.tf"))
        self.assertFalse(m("infra/*.tf", "infra/mod/main.tf"))

    def test_normalisation(self):
        self.assertTrue(lanes.glob_match("apps/web/**", "./apps/web/a.ts"))


class ProposeTests(unittest.TestCase):
    def test_assignment_and_order(self):
        res = build([
            unit("ABC-1", ["apps/web/a.ts"], ["ABC-2"]),
            unit("ABC-2", ["services/api/h.py"]),
            unit("ABC-3", ["services/api/s.py", "services/api/t.py"]),
        ])
        self.assertEqual([l["lane"] for l in res["lanes"]], ["be-api", "fe"])
        self.assertEqual(res["lanes"][0]["units"], ["ABC-2", "ABC-3"])
        self.assertEqual(res["lanes"][1]["after"], ["be-api"])

    def test_multi_lane_unit_error(self):
        with self.assertRaises(lanes.InputError) as cm:
            build([unit("ABC-1", ["apps/web/a.ts", "infra/x.tf"])])
        msg = str(cm.exception)
        self.assertIn("ABC-1", msg)
        self.assertIn("fe", msg)
        self.assertIn("infra", msg)

    def test_unmatched_file_error_and_default_lane(self):
        with self.assertRaises(lanes.InputError) as cm:
            build([unit("ABC-1", ["README.md"])])
        self.assertIn("README.md", str(cm.exception))
        res = build([unit("ABC-1", ["README.md"])], default="misc")
        self.assertEqual(res["lanes"][0]["lane"], "misc")

    def test_default_lane_mixed_with_matched_is_multi_lane(self):
        with self.assertRaises(lanes.InputError):
            build([unit("ABC-1", ["apps/web/a.ts", "README.md"])], default="misc")

    def test_isolated_lane(self):
        res = build([
            unit("ABC-1", ["apps/web/a.ts"]),
            unit("ABC-9", ["db/migrations/001.sql"], ["ABC-1"], isolate=1),
        ])
        iso = [l for l in res["lanes"] if l["lane"] == "abc-9"][0]
        self.assertEqual(iso["isolated_rule_number"], 1)
        self.assertEqual(iso["isolated_rule"], "migration-or-backfill")
        self.assertEqual(iso["after"], ["fe"])

    def test_isolate_by_name(self):
        res = build([unit("ABC-9", [], isolate="other-repo")])
        self.assertEqual(res["lanes"][0]["isolated_rule_number"], 5)

    def test_unit_without_files_needs_default(self):
        with self.assertRaises(lanes.InputError):
            build([unit("ABC-1", [])])


class EdgeTests(unittest.TestCase):
    def test_edges_derived(self):
        res = build([
            unit("ABC-1", ["apps/web/a.ts"], ["ABC-2", "ABC-3"]),
            unit("ABC-2", ["services/api/h.py"]),
            unit("ABC-3", ["infra/q.tf"]),
        ])
        self.assertEqual(res["edges"], [{"lane": "fe", "after": ["be-api", "infra"]}])

    def test_intra_lane_deps_ignored(self):
        res = build([
            unit("ABC-1", ["services/api/a.py"], ["ABC-2"]),
            unit("ABC-2", ["services/api/b.py"]),
        ])
        self.assertEqual(res["edges"], [])

    def test_intra_lane_cycle_still_rejected(self):
        with self.assertRaises(lanes.CycleError) as cm:
            build([
                unit("ABC-1", ["services/api/a.py"], ["ABC-2"]),
                unit("ABC-2", ["services/api/b.py"], ["ABC-1"]),
            ])
        self.assertEqual(cm.exception.kind, "unit")


class CycleTests(unittest.TestCase):
    def test_unit_cycle_named_in_order(self):
        with self.assertRaises(lanes.CycleError) as cm:
            build([
                unit("ABC-1", ["apps/web/a.ts"], ["ABC-2"]),
                unit("ABC-2", ["services/api/a.py"], ["ABC-3"]),
                unit("ABC-3", ["infra/a.tf"], ["ABC-1"]),
            ])
        self.assertEqual(cm.exception.path, ["ABC-1", "ABC-2", "ABC-3", "ABC-1"])

    def test_self_dependency(self):
        with self.assertRaises(lanes.CycleError) as cm:
            build([unit("ABC-1", ["apps/web/a.ts"], ["ABC-1"])])
        self.assertEqual(cm.exception.path, ["ABC-1", "ABC-1"])

    def test_lane_cycle_with_acyclic_units(self):
        with self.assertRaises(lanes.CycleError) as cm:
            build([
                unit("ABC-1", ["apps/web/a.ts"], ["ABC-3"]),
                unit("ABC-2", ["apps/web/b.ts"]),
                unit("ABC-3", ["services/api/a.py"], ["ABC-2"]),
            ])
        self.assertEqual(cm.exception.kind, "lane")
        self.assertEqual(cm.exception.path, ["fe", "be-api", "fe"])


class ShapeTests(unittest.TestCase):
    def test_unknown_dependency(self):
        with self.assertRaises(lanes.InputError) as cm:
            lanes.parse_units([unit("ABC-1", ["a"], ["ABC-404"])])
        self.assertIn("ABC-404", str(cm.exception))

    def test_bad_shapes(self):
        bad_units = [
            "x", [], [1], [{"owned": []}], [{"id": "A", "owned": "a"}],
            [{"id": "A", "owned": [], "depends_on": "B"}],
            [{"id": "A", "owned": [], "bogus": 1}],
            [{"id": "A", "owned": []}, {"id": "A", "owned": []}],
            [{"id": "A", "owned": [], "isolate": 9}],
            [{"id": "A", "owned": [], "isolate": True}],
            [{"id": "A", "owned": [], "isolate": "nope"}],
        ]
        for b in bad_units:
            with self.assertRaises(lanes.InputError, msg=repr(b)):
                lanes.parse_units(b)
        for b in ([], {}, {"fe": "apps/**"}, {"fe": []}, {"fe": [1]}, "x"):
            with self.assertRaises(lanes.InputError, msg=repr(b)):
                lanes.parse_path_map(b)

    def test_isolated_name_collision(self):
        with self.assertRaises(lanes.InputError):
            build([unit("FE", [], isolate=1)])


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, data, raw=False):
        p = os.path.join(self.tmp.name, name)
        with open(p, "w") as f:
            f.write(data if raw else json.dumps(data))
        return p

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = lanes.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def files(self, units):
        return self.write("map.json", PATH_MAP), self.write("units.json", units)

    def test_propose_text(self):
        m, u = self.files([unit("ABC-1", ["apps/web/a.ts"], ["ABC-2"]),
                           unit("ABC-2", ["services/api/a.py"])])
        code, out, _ = self.run_cli("propose", "--path-map", m, "--units", u)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["be-api: ABC-2", "fe: ABC-1"])

    def test_propose_json(self):
        m, u = self.files([unit("ABC-1", ["apps/web/a.ts"])])
        code, out, _ = self.run_cli("propose", "--path-map", m, "--units", u, "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["lanes"][0]["lane"], "fe")

    def test_edges_text_and_json(self):
        m, u = self.files([unit("ABC-1", ["apps/web/a.ts"], ["ABC-2"]),
                           unit("ABC-2", ["services/api/a.py"])])
        code, out, _ = self.run_cli("edges", "--path-map", m, "--units", u)
        self.assertEqual((code, out.strip()), (0, "fe after be-api"))
        code, out, _ = self.run_cli("edges", "--path-map", m, "--units", u, "--json")
        self.assertEqual(json.loads(out), {"edges": [{"lane": "fe", "after": ["be-api"]}]})

    def test_cycle_exit_1_names_cycle(self):
        m, u = self.files([unit("ABC-1", ["apps/web/a.ts"], ["ABC-3"]),
                           unit("ABC-2", ["apps/web/b.ts"]),
                           unit("ABC-3", ["services/api/a.py"], ["ABC-2"])])
        code, out, err = self.run_cli("propose", "--path-map", m, "--units", u)
        self.assertEqual(code, 1)
        self.assertIn("cycle: fe -> be-api -> fe", err)

    def test_input_errors_exit_2_without_traceback(self):
        m = self.write("map.json", PATH_MAP)
        cases = [
            self.write("a.json", "{not json", raw=True),
            self.write("b.json", {"id": "x"}),
            self.write("c.json", [unit("ABC-1", ["apps/web/a.ts"], ["NOPE"])]),
            self.write("d.json", [unit("ABC-1", ["apps/web/a.ts", "infra/x.tf"])]),
            self.write("e.json", [unit("ABC-1", ["README.md"])]),
            os.path.join(self.tmp.name, "missing.json"),
        ]
        for u in cases:
            code, out, err = self.run_cli("propose", "--path-map", m, "--units", u)
            self.assertEqual(code, 2, u)
            self.assertTrue(err.startswith("error:"), err)
            self.assertNotIn("Traceback", err)

    def test_default_lane_flag(self):
        m, u = self.files([unit("ABC-1", ["README.md"])])
        code, out, _ = self.run_cli("propose", "--path-map", m, "--units", u,
                                    "--default-lane", "misc")
        self.assertEqual((code, out.strip()), (0, "misc: ABC-1"))

    def test_usage_errors_exit_2(self):
        self.assertEqual(self.run_cli()[0], 2)
        self.assertEqual(self.run_cli("propose")[0], 2)
        self.assertEqual(self.run_cli("--help")[0], 0)

    def test_help_mentions_json_only(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            lanes.main(["propose", "--help"])
        self.assertIn("JSON", out.getvalue())


if __name__ == "__main__":
    unittest.main()
