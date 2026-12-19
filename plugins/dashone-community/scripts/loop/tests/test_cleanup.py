import contextlib
import importlib.util
import io
import json
import os
import shutil
import signal
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("cleanup", _HERE.parent / "cleanup.py")
cl = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cl)

FX = _HERE / "fixtures" / "cleanup"


class P:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.returncode = stdout, returncode


class Env(unittest.TestCase):
    """A temp repo root plus a stubbed _run (git, ps) and os.kill."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.calls = []
        self.ps = {}          # pid -> args line
        self.worktrees = [self.root]
        self.dirty = set()    # worktree paths with changes
        self.merged = ""      # `git branch --merged`
        self.merged_r = ""    # `git branch -r --merged`
        self.fail = set()     # command prefixes that return 1
        old, cl._run = cl._run, self.fake_run
        self.addCleanup(setattr, cl, "_run", old)
        patcher = mock.patch.object(cl.os, "kill")
        self.kill = patcher.start()
        self.addCleanup(patcher.stop)

    def fake_run(self, cmd, what, cwd=None):
        self.calls.append(list(cmd))
        key = " ".join(cmd[:3])
        if any(key.startswith(f) for f in self.fail):
            return P("", 1)
        if cmd[:3] == ["git", "rev-parse", "--show-toplevel"]:
            return P(self.root + "\n")
        if cmd[:3] == ["git", "worktree", "list"]:
            return P("".join("worktree %s\nHEAD abc\n\n" % w for w in self.worktrees))
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return P(" M file\n" if cwd in self.dirty else "")
        if cmd[:2] == ["git", "worktree"]:
            return P("")
        if cmd[:3] == ["git", "branch", "--merged"]:
            return P(self.merged)
        if cmd[:3] == ["git", "branch", "-r"]:
            return P(self.merged_r)
        if cmd[0] == "ps":
            pid = int(cmd[-1])
            return P(self.ps[pid] + "\n") if pid in self.ps else P("", 1)
        raise AssertionError("unexpected command %r" % (cmd,))

    def write(self, rel, text="x"):
        p = Path(self.root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def resources(self, **kw):
        path = Path(self.root, "res.json")
        path.write_text(json.dumps(kw))
        return ["--resources-file", str(path), "--repo-dir", self.root]

    def cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cl.main(argv)
        return code, out.getvalue(), err.getvalue()

    def status_of(self, out, kind):
        return [(x["target"], x["status"]) for x in json.loads(out)["results"] if x["kind"] == kind]


class ParseTests(unittest.TestCase):
    def test_checkpoint_section(self):
        data = cl.parse_resources(cl.extract_resources_json((FX / "checkpoint.md").read_text()))
        self.assertEqual(data["agents"], [{"id": "agent-be-api", "note": "lane be-api implementer"}])
        self.assertEqual(data["processes"], [{"pid": 4242, "cmd": "npm run dev"}])
        self.assertEqual(len(data["wakeups"]), 2)
        self.assertEqual(data["branches"], ["owner/abc-1-be-api", "owner/abc-2-fe"])

    def test_missing_section(self):
        with self.assertRaises(cl.InputError):
            cl.extract_resources_json("# Checkpoint\n\nnothing\n")

    def test_two_blocks(self):
        with self.assertRaises(cl.InputError):
            cl.extract_resources_json("## Resources\n```json\n{}\n```\n```json\n{}\n```\n")

    def test_unclosed_block(self):
        with self.assertRaises(cl.InputError):
            cl.extract_resources_json("## Resources\n```json\n{}\n")

    def test_unknown_top_key(self):
        with self.assertRaises(cl.InputError) as c:
            cl.parse_resources('{"servers": []}')
        self.assertIn("servers", str(c.exception))

    def test_unknown_item_key(self):
        with self.assertRaises(cl.InputError):
            cl.parse_resources('{"agents": [{"id": "a", "extra": 1}]}')

    def test_bad_shapes(self):
        for bad in ('[]', '{"processes": [{"pid": true, "cmd": "x"}]}', '{"processes": [{"pid": 1, "cmd": "x"}]}',
                    '{"wakeups": [{"id": "a", "kind": "nope"}]}', '{"worktrees": [1]}', 'not json',
                    '{"agents": [{"note": "n"}]}'):
            with self.assertRaises(cl.InputError, msg=bad):
                cl.parse_resources(bad)

    def test_empty_ok(self):
        self.assertEqual(sum(len(v) for v in cl.parse_resources("{}").values()), 0)


class CliTests(Env):
    def test_unknown_key_exit_2(self):
        code, _, err = self.cli(self.resources(bogus=[]))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_checkpoint_default_flag(self):
        cp = self.write("cp.md", (FX / "checkpoint.md").read_text())
        self.ps[4242] = "node npm run dev"
        code, out, err = self.cli(["--checkpoint", str(cp), "--repo-dir", self.root, "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["mode"], "dry-run")

    def test_resources_file_fixture(self):
        self.ps[4242] = "npm run dev"
        code, out, err = self.cli(["--resources-file", str(FX / "resources.json"), "--repo-dir", self.root, "--json"])
        self.assertEqual(code, 0, err)

    def test_apply_dry_run_exclusive(self):
        code, _, err = self.cli(self.resources() + ["--apply", "--dry-run"])
        self.assertEqual(code, 2)

    def test_dry_run_changes_nothing(self):
        f = self.write("scratch.txt")
        wt = os.path.join(self.root, "wt")
        self.worktrees.append(wt)
        self.ps[4242] = "npm run dev"
        code, out, err = self.cli(self.resources(
            processes=[{"pid": 4242, "cmd": "npm run dev"}], working_files=["scratch.txt"], worktrees=["wt"],
            ) + ["--json"])
        self.assertEqual(code, 0, err)
        self.assertTrue(f.exists())
        self.kill.assert_not_called()
        self.assertFalse(any(c[:3] == ["git", "worktree", "remove"] for c in self.calls))
        self.assertTrue(all(s == "planned" for _, s in self.status_of(out, "process") + self.status_of(out, "working_file")
                            + self.status_of(out, "worktree")))
        code, out, _ = self.cli(self.resources(working_files=["scratch.txt"]))
        self.assertIn("dry run", out)


class FileTests(Env):
    def test_apply_removes_only_listed(self):
        a, b = self.write("a.txt"), self.write("b.txt")
        code, out, err = self.cli(self.resources(working_files=["a.txt"]) + ["--apply", "--json"])
        self.assertEqual(code, 0, err)
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())
        self.assertEqual(self.status_of(out, "working_file"), [("a.txt", "done")])

    def test_refuses_outside_repo(self):
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, True)
        f = Path(outside, "o.txt")
        f.write_text("x")
        link = Path(self.root, "link.txt")
        os.symlink(str(f), str(link))
        code, out, _ = self.cli(self.resources(working_files=[str(f), "../escape.txt", "link.txt"]) + ["--apply", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(f.exists())
        self.assertEqual([s for _, s in self.status_of(out, "working_file")], ["skipped"] * 3)

    def test_refuses_root_and_git(self):
        self.write(".git/config")
        code, out, _ = self.cli(self.resources(working_files=[".", ".git", ".git/config", self.root]) + ["--apply", "--json"])
        self.assertEqual([s for _, s in self.status_of(out, "working_file")], ["skipped"] * 4)
        self.assertTrue(Path(self.root, ".git", "config").exists())

    def test_directories(self):
        self.write("full/x.txt")
        Path(self.root, "empty").mkdir()
        self.write(".loop/cache/k.json")
        code, out, _ = self.cli(self.resources(working_files=["full", "empty", ".loop/cache"]) + ["--apply", "--json"])
        self.assertEqual(dict(self.status_of(out, "working_file")),
                         {"full": "skipped", "empty": "done", ".loop/cache": "done"})
        self.assertTrue(Path(self.root, "full", "x.txt").exists())
        self.assertFalse(Path(self.root, ".loop", "cache").exists())

    def test_symlink_removes_link_only(self):
        target = self.write("t.txt")
        os.symlink(str(target), os.path.join(self.root, "ln"))
        self.cli(self.resources(working_files=["ln"]) + ["--apply"])
        self.assertTrue(target.exists())
        self.assertFalse(os.path.lexists(os.path.join(self.root, "ln")))

    def test_missing_file_skipped(self):
        _, out, _ = self.cli(self.resources(working_files=["gone.txt"]) + ["--apply", "--json"])
        self.assertEqual(self.status_of(out, "working_file"), [("gone.txt", "skipped")])


class ProcessTests(Env):
    def test_kill_only_listed_and_matching(self):
        self.ps = {100: "node /x/vite --port 1", 200: "python other.py", 300: "node server.js"}
        code, out, err = self.cli(self.resources(processes=[
            {"pid": 100, "cmd": "vite"}, {"pid": 200, "cmd": "vite"}, {"pid": 999, "cmd": "vite"}]) + ["--apply", "--json"])
        self.assertEqual(code, 0, err)
        self.kill.assert_called_once_with(100, signal.SIGTERM)
        self.assertEqual(dict(self.status_of(out, "process")),
                         {"pid 100": "done", "pid 200": "skipped", "pid 999": "skipped"})
        self.assertIn("pid reused", json.loads(out)["results"][1]["detail"])

    def test_kill_failure_exit_1(self):
        self.ps = {100: "vite"}
        self.kill.side_effect = PermissionError()
        code, out, _ = self.cli(self.resources(processes=[{"pid": 100, "cmd": "vite"}]) + ["--apply", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(self.status_of(out, "process"), [("pid 100", "failed")])

    def test_gone_between_check_and_kill(self):
        self.ps = {100: "vite"}
        self.kill.side_effect = ProcessLookupError()
        code, out, _ = self.cli(self.resources(processes=[{"pid": 100, "cmd": "vite"}]) + ["--apply", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(self.status_of(out, "process"), [("pid 100", "skipped")])


class WorktreeTests(Env):
    def setUp(self):
        super().setUp()
        self.wt = os.path.join(self.root, "wt-a")
        self.other = os.path.join(self.root, "wt-b")
        self.worktrees += [self.wt, self.other]

    def test_removes_only_listed_worktree(self):
        code, out, err = self.cli(self.resources(worktrees=["wt-a"]) + ["--apply", "--json"])
        self.assertEqual(code, 0, err)
        removes = [c for c in self.calls if c[:3] == ["git", "worktree", "remove"]]
        self.assertEqual(removes, [["git", "worktree", "remove", self.wt]])
        self.assertIn(["git", "worktree", "prune"], self.calls)

    def test_dirty_refused_without_force(self):
        self.dirty.add(self.wt)
        code, out, _ = self.cli(self.resources(worktrees=["wt-a"]) + ["--apply", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(self.status_of(out, "worktree"), [("wt-a", "skipped")])
        self.assertIn("uncommitted", json.loads(out)["results"][0]["detail"])
        self.assertFalse(any(c[:3] == ["git", "worktree", "remove"] for c in self.calls))

    def test_dirty_with_force(self):
        self.dirty.add(self.wt)
        self.cli(self.resources(worktrees=["wt-a"]) + ["--apply", "--force-worktrees"])
        self.assertIn(["git", "worktree", "remove", "--force", self.wt], self.calls)

    def test_unlisted_path_and_main_skipped(self):
        code, out, _ = self.cli(self.resources(worktrees=["not-a-worktree", "."]) + ["--apply", "--json"])
        self.assertEqual([s for _, s in self.status_of(out, "worktree")], ["skipped", "skipped"])
        self.assertFalse(any(c[:3] == ["git", "worktree", "remove"] for c in self.calls))

    def test_remove_failure_exit_1(self):
        self.fail.add("git worktree remove")
        code, out, _ = self.cli(self.resources(worktrees=["wt-a"]) + ["--apply", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(self.status_of(out, "worktree"), [("wt-a", "failed")])


class BranchTests(Env):
    def test_merged_vs_unmerged_grouped(self):
        self.merged = "  owner/abc-1-be-api\n* current\n  main\n"
        self.merged_r = "  origin/HEAD -> origin/main\n  origin/owner/abc-3-data\n  origin/main\n"
        code, out, err = self.cli(self.resources(branches=["owner/abc-1-be-api", "owner/abc-2-fe", "owner/abc-3-data", "main"]))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("merged branches, confirm to delete:"), 1)
        self.assertIn("merged branches, confirm to delete: owner/abc-1-be-api, owner/abc-3-data", out)
        self.assertIn("git branch -d owner/abc-1-be-api", out)
        self.assertIn("git push origin --delete owner/abc-3-data", out)
        self.assertNotIn("git branch -d owner/abc-2-fe", out)
        self.assertIn("kept: not merged", out)
        self.assertFalse(any(c[:2] == ["git", "branch"] and c[2] in ("-d", "-D") for c in self.calls))
        self.assertFalse(any("push" in c for c in self.calls))

    def test_json_group(self):
        self.merged = "  owner/a\n"
        code, out, _ = self.cli(self.resources(branches=["owner/a", "owner/b"]) + ["--json", "--base", "origin/staging"])
        data = json.loads(out)
        self.assertEqual(data["merged_branches"]["branches"], ["owner/a"])
        self.assertEqual(data["merged_branches"]["base"], "origin/staging")
        self.assertIn(["git", "branch", "--merged", "origin/staging"], self.calls)
        self.assertEqual(dict(self.status_of(out, "branch")), {"owner/a": "confirm", "owner/b": "skipped"})

    def test_no_merged_no_group(self):
        code, out, _ = self.cli(self.resources(branches=["owner/b"]))
        self.assertNotIn("confirm to delete", out)

    def test_git_failure_exit_2(self):
        self.fail.add("git branch --merged")
        code, _, err = self.cli(self.resources(branches=["owner/a"]))
        self.assertEqual(code, 2)


class SupervisorTests(Env):
    def test_agents_wakeups_test_data_listed(self):
        code, out, err = self.cli(self.resources(
            agents=[{"id": "ag-1", "note": "lane be"}],
            wakeups=[{"id": "w1", "kind": "wakeup"}, {"id": "c1", "kind": "cron"}, {"id": "t1", "kind": "trigger"}],
            test_data=[{"description": "seed rows", "command": "make down"}]))
        self.assertEqual(code, 0, err)
        self.assertIn("supervisor must do", out)
        for needle in ("ag-1", "TaskStop", "ScheduleWakeup stop", "CronDelete", "delete_trigger", "make down"):
            self.assertIn(needle, out)
        self.kill.assert_not_called()

    def test_nothing_listed_touches_nothing(self):
        code, out, _ = self.cli(self.resources() + ["--apply"])
        self.assertEqual(code, 0)
        self.assertEqual([c for c in self.calls if c[0] != "git" or c[1] != "rev-parse"], [])
        self.kill.assert_not_called()


class JsonTests(Env):
    def test_json_shape(self):
        self.write("a.txt")
        code, out, _ = self.cli(self.resources(
            working_files=["a.txt"], agents=[{"id": "x"}]) + ["--json"])
        data = json.loads(out)
        self.assertEqual(set(data), {"mode", "root", "results", "merged_branches", "ok"})
        self.assertEqual({x["status"] for x in data["results"]}, {"planned", "supervisor"})
        for x in data["results"]:
            self.assertEqual(set(x), {"kind", "target", "status", "detail"})

    def test_missing_checkpoint_exit_2(self):
        code, _, err = self.cli(["--checkpoint", os.path.join(self.root, "none.md"), "--repo-dir", self.root])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
