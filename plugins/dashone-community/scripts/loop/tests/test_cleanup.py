import contextlib
import importlib.util
import io
import json
import os
import shutil
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("cleanup", _HERE.parent / "cleanup.py")
cl = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cl)

FX = _HERE / "fixtures" / "cleanup"
STARTED = "Mon Dec 14 10:00:00 2026"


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
        self.started = {}     # pid -> lstart text (default STARTED)
        self.tracked = set()  # repo-relative tracked paths
        self.refs = {}        # ref -> sha for rev-parse --verify
        self.gh_prs = []      # gh pr list --state merged output
        self.gh_fail = False
        self.common_dir = ".git"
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
        if cmd[:3] == ["git", "rev-parse", "--git-common-dir"]:
            return P(self.common_dir + "\n")
        if cmd[:3] == ["git", "rev-parse", "--verify"]:
            ref = cmd[-1][:-len("^{commit}")]
            return P(self.refs[ref] + "\n") if ref in self.refs else P("", 1)
        if cmd[:2] == ["git", "ls-files"]:
            rel = cmd[-1]
            hit = [t for t in self.tracked if t == rel or t.startswith(rel.rstrip("/") + "/")]
            return P("\0".join(hit) + ("\0" if hit else ""))
        if cmd[0] == "gh":
            return P("", 1) if self.gh_fail else P(json.dumps(self.gh_prs))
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
        if cmd[:3] == ["env", "LC_ALL=C", "ps"]:
            pid = int(cmd[-1])
            if pid not in self.ps:
                return P("", 1)
            return P((self.started.get(pid, STARTED) if "lstart=" in cmd else self.ps[pid]) + "\n")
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
        self.assertEqual(data["processes"], [{"pid": 4242, "cmd": "npm run dev", "started": STARTED}])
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
        for bad in ('[]', '{"processes": [{"pid": true, "cmd": "x", "started": "s"}]}', '{"processes": [{"pid": 1, "cmd": "x", "started": "s"}]}',
                    '{"wakeups": [{"id": "a", "kind": "nope"}]}', '{"worktrees": [1]}', 'not json',
                    '{"agents": [{"note": "n"}]}', '{"processes": [{"pid": 5, "cmd": "x"}]}',
                    '{"branches": ["-D"]}'):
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
        self.ps[4242] = "npm run dev"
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
            processes=[{"pid": 4242, "cmd": "npm run dev", "started": STARTED}], working_files=["scratch.txt"], worktrees=["wt"],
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

    def test_tracked_paths_refused(self):
        self.write("src/app.js")
        self.write("src/new.txt")
        self.write(".loop/tracked.md")
        self.tracked = {"src/app.js", ".loop/tracked.md"}
        code, out, _ = self.cli(self.resources(working_files=["src/app.js", "src", ".loop/tracked.md", "src/new.txt"])
                                + ["--apply", "--json"])
        self.assertEqual(dict(self.status_of(out, "working_file")),
                         {"src/app.js": "skipped", "src": "skipped", ".loop/tracked.md": "skipped",
                          "src/new.txt": "done"})
        self.assertTrue(Path(self.root, "src", "app.js").exists())
        self.assertTrue(Path(self.root, ".loop", "tracked.md").exists())
        self.assertIn("tracked by git", json.loads(out)["results"][0]["detail"])

    def test_loop_dir_resolves_against_main_worktree(self):
        main = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, main, True)
        Path(main, ".git").mkdir()
        Path(main, ".loop", "cache").mkdir(parents=True)
        Path(main, ".loop", "cache", "k.json").write_text("x")
        self.write(".loop/cache/local.json")  # the linked worktree's own .loop: not what is listed
        self.common_dir = os.path.join(main, ".git")
        code, out, err = self.cli(self.resources(working_files=[".loop/cache"]) + ["--apply", "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.status_of(out, "working_file"), [(".loop/cache", "done")])
        self.assertFalse(Path(main, ".loop", "cache").exists())
        self.assertTrue(Path(self.root, ".loop", "cache", "local.json").exists())

    def test_default_checkpoint_is_the_main_worktrees(self):
        main = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, main, True)
        Path(main, ".git").mkdir()
        Path(main, ".loop").mkdir()
        Path(main, ".loop", "checkpoint.md").write_text((FX / "checkpoint.md").read_text())
        self.common_dir = os.path.join(main, ".git")
        self.ps[4242] = "npm run dev"
        code, out, err = self.cli(["--repo-dir", self.root, "--json"])
        self.assertEqual(code, 0, err)

    def test_symlink_removes_link_only(self):
        target = self.write("t.txt")
        os.symlink(str(target), os.path.join(self.root, "ln"))
        self.cli(self.resources(working_files=["ln"]) + ["--apply"])
        self.assertTrue(target.exists())
        self.assertFalse(os.path.lexists(os.path.join(self.root, "ln")))

    def test_missing_file_skipped(self):
        _, out, _ = self.cli(self.resources(working_files=["gone.txt"]) + ["--apply", "--json"])
        self.assertEqual(self.status_of(out, "working_file"), [("gone.txt", "skipped")])


def proc(pid, cmd, started=STARTED):
    return {"pid": pid, "cmd": cmd, "started": started}


class ProcessTests(Env):
    def test_kill_only_listed_and_matching(self):
        self.ps = {100: "node /x/vite --port 1", 200: "python other.py", 300: "node server.js"}
        code, out, err = self.cli(self.resources(processes=[
            proc(100, "node /x/vite --port 1"), proc(200, "node /x/vite --port 1"),
            proc(999, "node /x/vite --port 1")]) + ["--apply", "--json"])
        self.assertEqual(code, 0, err)
        self.kill.assert_called_once_with(100, signal.SIGTERM)
        self.assertEqual(dict(self.status_of(out, "process")),
                         {"pid 100": "done", "pid 200": "skipped", "pid 999": "skipped"})
        self.assertIn("pid reused", json.loads(out)["results"][1]["detail"])

    def test_substring_of_the_command_line_is_not_a_match(self):
        self.ps = {100: "node /x/vite --port 1"}
        code, out, _ = self.cli(self.resources(processes=[proc(100, "vite")]) + ["--apply", "--json"])
        self.assertEqual(self.status_of(out, "process"), [("pid 100", "skipped")])
        self.kill.assert_not_called()

    def test_different_start_time_is_pid_reuse(self):
        self.ps = {100: "vite"}
        self.started = {100: "Tue Dec 15 09:00:00 2026"}
        code, out, _ = self.cli(self.resources(processes=[proc(100, "vite")]) + ["--apply", "--json"])
        self.assertEqual(self.status_of(out, "process"), [("pid 100", "skipped")])
        self.assertIn("start time", json.loads(out)["results"][0]["detail"])
        self.kill.assert_not_called()

    def test_whitespace_differences_ignored(self):
        self.ps = {100: "node   vite"}
        self.started = {100: "Mon Dec  14 10:00:00 2026"}
        self.cli(self.resources(processes=[proc(100, "node vite")]) + ["--apply"])
        self.kill.assert_called_once_with(100, signal.SIGTERM)

    def test_ps_runs_in_c_locale(self):
        self.ps = {100: "vite"}
        self.cli(self.resources(processes=[proc(100, "vite")]))
        self.assertIn(["env", "LC_ALL=C", "ps", "-o", "lstart=", "-p", "100"], self.calls)

    def test_kill_failure_exit_1(self):
        self.ps = {100: "vite"}
        self.kill.side_effect = PermissionError()
        code, out, _ = self.cli(self.resources(processes=[proc(100, "vite")]) + ["--apply", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(self.status_of(out, "process"), [("pid 100", "failed")])

    def test_gone_between_check_and_kill(self):
        self.ps = {100: "vite"}
        self.kill.side_effect = ProcessLookupError()
        code, out, _ = self.cli(self.resources(processes=[proc(100, "vite")]) + ["--apply", "--json"])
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


class HookTests(Env):
    def setUp(self):
        super().setUp()
        self.tpl = self.write("tpl/commit-msg", "#!/bin/sh\necho gate\n")
        self.hook = self.write(".git/hooks/commit-msg", "#!/bin/sh\necho gate\n")

    def run_hooks(self, path=None, apply=True):
        item = {"path": path or str(self.hook), "template": str(self.tpl)}
        argv = self.resources(hooks=[item]) + ["--json"] + (["--apply"] if apply else [])
        code, out, err = self.cli(argv)
        return code, self.status_of(out, "hook"), err

    def test_identical_hook_deleted(self):
        code, st, err = self.run_hooks()
        self.assertEqual((code, st[0][1]), (0, "done"), err)
        self.assertFalse(self.hook.exists())

    def test_dry_run_keeps_it(self):
        _, st, _ = self.run_hooks(apply=False)
        self.assertEqual(st[0][1], "planned")
        self.assertTrue(self.hook.exists())

    def test_different_hook_kept(self):
        self.hook.write_text("#!/bin/sh\necho mine\n")
        _, st, _ = self.run_hooks()
        self.assertEqual(st[0][1], "skipped")
        self.assertTrue(self.hook.exists())

    def test_missing_hook_skipped(self):
        self.hook.unlink()
        _, st, _ = self.run_hooks()
        self.assertEqual(st[0][1], "skipped")

    def test_outside_hooks_dir_refused(self):
        other = self.write("src/commit-msg", "#!/bin/sh\necho gate\n")
        _, st, _ = self.run_hooks(path=str(other))
        self.assertEqual(st[0][1], "skipped")
        self.assertTrue(other.exists())

    def test_relative_path_resolves_against_repo_root(self):
        _, st, _ = self.run_hooks(path=".git/hooks/commit-msg")
        self.assertEqual(st[0][1], "done")

    def test_symlink_refused(self):
        self.hook.unlink()
        os.symlink(str(self.tpl), str(self.hook))
        _, st, _ = self.run_hooks()
        self.assertEqual(st[0][1], "skipped")
        self.assertTrue(self.tpl.exists())

    def test_unreadable_template_keeps_hook(self):
        self.tpl.unlink()
        _, st, _ = self.run_hooks()
        self.assertEqual(st[0][1], "skipped")
        self.assertTrue(self.hook.exists())

    def test_item_shape_validated(self):
        code, _, err = self.cli(self.resources(hooks=[{"path": "x"}]))
        self.assertEqual(code, 2)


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

    def test_squash_merge_detected_by_pr_head(self):
        self.refs = {"origin/owner/sq": "a" * 40, "origin/owner/moved": "c" * 40}
        self.gh_prs = [{"headRefName": "owner/sq", "headRefOid": "a" * 40},
                       {"headRefName": "owner/moved", "headRefOid": "b" * 40}]
        code, out, err = self.cli(self.resources(branches=["owner/sq", "owner/moved", "owner/none"]) + ["--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(dict(self.status_of(out, "branch")),
                         {"owner/sq": "confirm", "owner/moved": "skipped", "owner/none": "skipped"})
        self.assertEqual(json.loads(out)["merged_branches"]["branches"], ["owner/sq"])
        gh = [c for c in self.calls if c[0] == "gh"][0]
        self.assertEqual(gh[:6], ["gh", "pr", "list", "--state", "merged", "--base"])
        self.assertEqual(gh[6], "staging")

    def test_gh_failure_is_reported_not_fatal(self):
        self.gh_fail = True
        code, out, _ = self.cli(self.resources(branches=["owner/sq"]) + ["--json"])
        self.assertEqual(code, 0)
        self.assertIn("gh unavailable", json.loads(out)["results"][0]["detail"])

    def test_printed_commands_are_shell_quoted(self):
        self.merged = "  owner/a b;rm\n"
        code, out, _ = self.cli(self.resources(branches=["owner/a b;rm"]))
        self.assertIn("git branch -d 'owner/a b;rm'", out)
        self.assertIn("git push origin --delete 'owner/a b;rm'", out)

    def test_default_base_is_staging(self):
        self.merged = "  owner/a\n"
        self.cli(self.resources(branches=["owner/a"]))
        self.assertIn(["git", "branch", "--merged", "origin/staging"], self.calls)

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


class RealGitTests(unittest.TestCase):
    """Real git, no stubs: a repo with a linked worktree at .loop/worktrees/be."""

    def setUp(self):
        self.main = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.main, True)
        self.env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        self.git("init", "-q", "-b", "main")
        Path(self.main, "a.txt").write_text("a\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "init")
        self.git("worktree", "add", "-q", ".loop/worktrees/be", "-b", "feat-be")
        self.wt = os.path.join(self.main, ".loop", "worktrees", "be")
        os.makedirs(os.path.join(self.main, ".loop", "cache"))
        Path(self.main, ".loop", "cache", "x").write_text("x")

    def git(self, *a, cwd=None):
        subprocess.run(("git",) + a, cwd=cwd or self.main, env=self.env, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def cli(self, resources, *extra):
        f = os.path.join(self.main, "res.json")
        Path(f).write_text(json.dumps(resources))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cl.main(["--resources-file", f, "--repo-dir", self.wt, "--json"] + list(extra))
        return code, out.getvalue(), err.getvalue()

    def test_loop_working_file_from_linked_worktree(self):
        code, out, err = self.cli({"working_files": [".loop/cache"]}, "--apply")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["results"][0]["status"], "done")
        self.assertFalse(os.path.exists(os.path.join(self.main, ".loop", "cache")))

    def test_loop_worktree_entry_from_linked_worktree(self):
        code, out, err = self.cli({"worktrees": [".loop/worktrees/be"]}, "--apply")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["results"][0]["status"], "done")
        self.assertFalse(os.path.exists(self.wt))

    def test_working_file_holding_a_worktree_is_refused(self):
        Path(self.wt, "dirty.txt").write_text("unsaved")
        for entry in (".loop", ".loop/worktrees", ".loop/worktrees/be"):
            code, out, err = self.cli({"working_files": [entry]}, "--apply")
            self.assertEqual(code, 0, err)
            r = json.loads(out)["results"][0]
            self.assertEqual(r["status"], "skipped", entry)
            self.assertRegex(r["detail"], "worktree|repo root")
        self.assertTrue(os.path.exists(os.path.join(self.wt, "dirty.txt")))


if __name__ == "__main__":
    unittest.main()
