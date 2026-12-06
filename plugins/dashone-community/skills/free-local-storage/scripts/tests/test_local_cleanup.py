import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_cleanup as lc  # noqa: E402

OLD = time.time() - 40 * lc.DAY


def sh(*cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stdout.decode().strip()


def tree_hash(root):
    h = hashlib.sha256()
    for d, dirs, files in sorted(os.walk(root)):
        dirs.sort()
        for n in sorted(files):
            p = os.path.join(d, n)
            h.update(p.encode())
            h.update(os.readlink(p).encode() if os.path.islink(p) else Path(p).read_bytes())
            h.update(str(os.lstat(p).st_mtime_ns).encode())
    return h.hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = Path(self.tmp, "home")
        self.bin = Path(self.tmp, "bin")
        for d in (self.home / ".claude" / "projects", self.home / ".claude" / "sessions", self.bin):
            d.mkdir(parents=True)
        env = {"HOME": str(self.home), "PATH": "%s:/usr/bin:/bin:/usr/sbin:/sbin" % self.bin,
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
               "GIT_CONFIG_NOSYSTEM": "1"}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("CLAUDE_CODE_REMOTE", "CLAUDE_CONFIG_DIR"):
            os.environ.pop(k, None)
        lc._json_cache.clear()
        self.origin = str(Path(self.tmp, "origin.git"))
        self.repo = str(self.home / "repo")
        sh("git", "init", "-q", "--bare", self.origin)
        sh("git", "init", "-q", "-b", "main", self.repo)
        Path(self.repo, ".gitignore").write_text(
            "node_modules\nbuild/\n.env*\nnotes/\nHandoff.md\n*.pyc\n.claude/\n")
        Path(self.repo, "a.txt").write_text("a")
        sh("git", "add", ".", cwd=self.repo)
        sh("git", "commit", "-qm", "one", cwd=self.repo)
        sh("git", "remote", "add", "origin", self.origin, cwd=self.repo)
        sh("git", "push", "-q", "origin", "main", cwd=self.repo)
        self.wt = self.add("wt")

    def add(self, name, *extra):
        path = str(self.home / "repo" / ".claude" / "worktrees" / name)
        sh("git", "worktree", "add", "-q", "-b", name, path, *extra, cwd=self.repo)
        self.age(path)
        return path

    def gitdir(self, path):
        return sh("git", "rev-parse", "--absolute-git-dir", cwd=path)

    def age(self, path, when=OLD):
        for n in ("HEAD", "logs/HEAD", "index"):
            f = os.path.join(self.gitdir(path), n)
            if os.path.exists(f):
                os.utime(f, (when, when))

    def commit(self, path, name="b.txt"):
        Path(path, name).write_text("b")
        sh("git", "add", name, cwd=path)
        sh("git", "commit", "-qm", name, cwd=path)
        self.age(path)
        return sh("git", "rev-parse", "HEAD", cwd=path)

    def stub(self, name, body):
        f = self.bin / name
        f.write_text("#!/bin/sh\n" + body + "\n")
        f.chmod(0o755)

    def main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = lc.main(list(argv))
        text = out.getvalue()
        self.assertLessEqual(len(text.splitlines()), lc.MAX_LINES)
        path = text.strip().splitlines()[-1].replace("Report: ", "")
        return code, text, json.loads(Path(path).read_text()), path

    def dry(self, *argv):
        return self.main("worktrees", "--root", str(self.home), *argv)

    def apply(self, plan, *argv):
        return self.main("worktrees", "--apply", "--plan", plan, *argv)

    def reason(self, path=None):
        rep = self.dry()[2]["worktrees"]
        for i in rep["skipped"]:
            if i["path"] == (path or self.wt):
                return i["reason"]
        return None if any(i["path"] == (path or self.wt) for i in rep["eligible"]) else "absent"

    def app(self, registry=None, records=()):
        base = self.home / "Library" / "Application Support" / "Claude"
        d = base / "claude-code-sessions" / "x" / "y"
        d.mkdir(parents=True, exist_ok=True)
        if registry is not None:
            (base / "git-worktrees.json").write_text(
                registry if isinstance(registry, str) else json.dumps(registry))
        for n, r in enumerate(records):
            (d / ("local_%d.json" % n)).write_text(r if isinstance(r, str) else json.dumps(r))

    def live(self, data):
        (self.home / ".claude" / "sessions" / "1.json").write_text(
            data if isinstance(data, str) else json.dumps(data))


class Eligibility(Base):
    def test_clean_old_and_pushed_is_eligible(self):
        self.assertIsNone(self.reason())

    def test_main_checkout_is_never_listed(self):
        rep = self.dry()[2]["worktrees"]
        self.assertNotIn(self.repo, [i["path"] for k in rep for i in rep[k]])

    def test_locked(self):
        sh("git", "worktree", "lock", self.wt, cwd=self.repo)
        self.assertEqual(self.reason(), "locked")

    def test_current_folder(self):
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.wt)
        self.assertEqual(self.reason(), "current folder")

    def test_contains_another_worktree(self):
        inner = os.path.join(self.wt, "build", "inner")
        sh("git", "worktree", "add", "-q", "-b", "inner", inner, cwd=self.repo)
        self.assertEqual(self.reason(), "contains another worktree")

    def test_app_worktree(self):
        self.app({"schemaVersion": 2, "worktrees": {"w": {"path": self.wt.upper()}}},
                 [{"cwd": "/x", "isArchived": True}])
        self.assertEqual(self.reason(), "managed by the app")

    def test_session_record_open_or_archived(self):
        for archived in (False, True):
            self.app({"schemaVersion": 2, "worktrees": {}},
                     [{"cwd": self.wt + "/sub", "isArchived": archived}])
            lc._json_cache.clear()
            self.assertIn("linked to a session", self.reason())

    def test_live_pid(self):
        self.live({"pid": os.getpid(), "cwd": self.wt})
        self.assertEqual(self.reason(), "live session")

    def test_dead_pid_does_not_block(self):
        p = subprocess.Popen(["true"])
        p.wait()
        self.live({"pid": p.pid, "cwd": self.wt})
        self.assertIsNone(self.reason())

    def test_process_cwd(self):
        p = subprocess.Popen(["sleep", "60"], cwd=self.wt)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.assertEqual(self.reason(), "a process runs there")

    def test_process_in_a_path_with_accents(self):
        wt = self.add("a\u00f1o-\u00e9")
        self.assertIsNone(self.reason(wt))
        p = subprocess.Popen(["sleep", "60"], cwd=wt)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.assertEqual(self.reason(wt), "a process runs there")

    def test_accents_composed_differently(self):
        import unicodedata
        wt = self.add("a\u00f1o")
        self.live({"pid": os.getpid(), "cwd": unicodedata.normalize("NFD", wt)})
        self.assertEqual(self.reason(wt), "live session")

    def test_repo_inside_dependencies(self):
        p = Path(self.wt, "node_modules", "pkg", ".git")
        p.mkdir(parents=True)
        self.assertEqual(self.reason(), "ignored files to keep")

    def test_recent_by_each_stamp(self):
        for n in ("HEAD", "logs/HEAD", "index"):
            self.age(self.wt)
            os.utime(os.path.join(self.gitdir(self.wt), n))
            self.assertEqual(self.reason(), "recent", n)

    def test_exactly_at_the_limit_is_recent(self):
        self.age(self.wt, time.time() - 14 * lc.DAY + 60)
        self.assertEqual(self.reason(), "recent")

    def test_minimum_days(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            lc.main(["worktrees", "--older-than", "3"])

    def test_untracked_modified_and_staged(self):
        Path(self.wt, "new.txt").write_text("x")
        self.assertEqual(self.reason(), "uncommitted changes")
        sh("git", "add", "new.txt", cwd=self.wt)
        self.age(self.wt)
        self.assertEqual(self.reason(), "uncommitted changes")

    def test_untracked_hidden_by_config(self):
        sh("git", "config", "status.showUntrackedFiles", "no", cwd=self.repo)
        Path(self.wt, "new.txt").write_text("x")
        self.assertEqual(self.reason(), "uncommitted changes")

    def test_edits_hidden_from_status(self):
        for flag in ("--assume-unchanged", "--skip-worktree"):
            sh("git", "update-index", flag, "a.txt", cwd=self.wt)
            self.age(self.wt)
            self.assertEqual(self.reason(), "files hidden from git status")
            sh("git", "update-index", flag.replace("--", "--no-"), "a.txt", cwd=self.wt)

    def test_operation_in_progress(self):
        for n in lc.IN_PROGRESS:
            f = Path(self.gitdir(self.wt), n)
            f.mkdir()
            self.assertEqual(self.reason(), "operation in progress", n)
            f.rmdir()

    def test_commit_not_on_remote(self):
        self.commit(self.wt)
        self.assertEqual(self.reason(), "commits not on the remote")

    def test_commit_on_remote_branch(self):
        self.commit(self.wt)
        sh("git", "push", "-q", "origin", "wt", cwd=self.wt)
        self.assertIsNone(self.reason())

    def test_merged_pr_needs_the_exact_head(self):
        sha = self.commit(self.wt)
        sh("git", "remote", "set-url", "origin", "git@github.com:o/r.git", cwd=self.repo)
        for body, ok in (([{"merged_at": "x", "head": {"sha": sha}}], True),
                         ([{"merged_at": None, "head": {"sha": sha}}], False),
                         ([{"merged_at": "x", "head": {"sha": "0" * 40}}], False),
                         ({"message": "Not Found"}, False), ([1], False)):
            self.stub("gh", "echo '%s'" % json.dumps(body))
            self.assertEqual(self.reason(), None if ok else "commits not on the remote")

    def test_regenerable_ignored_files_are_fine(self):
        for f in ("node_modules/x/.env", "build/app.js", "m.pyc"):
            Path(self.wt, f).parent.mkdir(parents=True, exist_ok=True)
            Path(self.wt, f).write_text("x")
        self.assertIsNone(self.reason())

    def test_precious_ignored_files(self):
        for f in (".env", ".env.local", "Handoff.md", "notes/plan.md", "build/.env",
                  "build/deep/key.pem", "build/repo/.git/HEAD", ".claude/settings.local.json"):
            p = Path(self.wt, f)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x")
            self.assertEqual(self.reason(), "ignored files to keep", f)
            p.unlink()
            if f.startswith("build/repo"):
                shutil.rmtree(os.path.join(self.wt, "build"))

    def test_symlinks(self):
        target = Path(self.tmp, "target")
        target.mkdir()
        os.symlink(target, os.path.join(self.wt, "node_modules"))
        self.assertIsNone(self.reason())
        os.symlink(target, os.path.join(self.wt, "Handoff.md"))
        self.assertEqual(self.reason(), "ignored files to keep")

    def test_submodule(self):
        sha = sh("git", "rev-parse", "HEAD", cwd=self.repo)
        sh("git", "update-index", "--add", "--cacheinfo", "160000,%s,sub" % sha, cwd=self.wt)
        os.mkdir(os.path.join(self.wt, "sub"))
        sh("git", "commit", "-qm", "sub", cwd=self.wt)
        sh("git", "push", "-q", "origin", "wt", cwd=self.wt)
        self.age(self.wt)
        self.assertEqual(self.reason(), "has submodules")


class UnclearState(Base):
    def unclear(self):
        lc._json_cache.clear()
        code, text, rep, _ = self.dry()
        self.assertEqual(code, 2, text)
        self.assertNotIn("worktrees", rep)

    OK = {"schemaVersion": 2, "worktrees": {}}

    def test_registry(self):
        for bad in (None, "{", [], {}, {"schemaVersion": 3, "worktrees": {}},
                    {"schemaVersion": 2, "worktrees": []},
                    {"schemaVersion": 2, "worktrees": {"a": {}}},
                    {"schemaVersion": 2, "worktrees": {"a": {"path": 1}}}):
            self.app(bad, [{"cwd": "/x", "isArchived": True}])
            self.unclear()

    def test_registry_without_records(self):
        self.app({"schemaVersion": 2, "worktrees": {"a": {"path": "/x"}}})
        self.unclear()

    def test_records(self):
        for bad in ("", "[]", {"cwd": 1, "isArchived": True}, {"cwd": "/x"},
                    {"cwd": "/x", "isArchived": "no"}):
            self.app(self.OK, [bad])
            self.unclear()

    def test_live_sessions(self):
        for bad in ("{", [], {"pid": 1}, {"pid": "1", "cwd": "/x"}, {"pid": True, "cwd": "/x"}):
            self.live(bad)
            self.unclear()

    def test_profile_without_sessions(self):
        (self.home / ".claude" / "sessions").rmdir()
        self.unclear()

    def test_second_profile_counts(self):
        (self.home / ".claude-team" / "projects").mkdir(parents=True)
        self.unclear()

    def test_unreadable_folders(self):
        self.live({"pid": os.getpid(), "cwd": "/x"})
        self.app(self.OK, [{"cwd": "/x", "isArchived": True}])
        base = self.home / "Library" / "Application Support" / "Claude"
        for d in (self.home / ".claude" / "sessions", self.home / ".claude", base,
                  base / "claude-code-sessions", base / "claude-code-sessions" / "x" / "y"):
            for mode in (0, 0o444, 0o111):
                if mode == 0o111 and d.name not in ("sessions", "claude-code-sessions", "y"):
                    continue  # still readable by name
                os.chmod(d, mode)
                try:
                    lc._json_cache.clear()
                    with self.assertRaises(lc.StateError, msg="%s %o" % (d, mode)):
                        lc.State()
                finally:
                    os.chmod(d, 0o755)
        lc._json_cache.clear()
        lc.State()

    def test_records_nested_deeper(self):
        self.app(self.OK, [{"cwd": "/x", "isArchived": True}])
        d = self.home / "Library/Application Support/Claude/claude-code-sessions/1/2/3/4/5"
        d.mkdir(parents=True)
        self.unclear()

    def test_lsof_fails(self):
        self.stub("lsof", "exit 1")
        self.unclear()


class Apply(Base):
    def test_dry_run_changes_nothing(self):
        self.age(self.wt)
        before = tree_hash(self.repo), tree_hash(self.origin)
        self.main("scan", "--root", str(self.home))
        self.dry()
        self.assertEqual(before, (tree_hash(self.repo), tree_hash(self.origin)))

    def test_removes_only_eligible_and_keeps_branches(self):
        dirty, ahead = self.add("dirty"), self.add("ahead")
        Path(dirty, "x").write_text("x")
        self.commit(ahead)
        plan = self.dry()[3]
        code, text, rep, path = self.apply(plan)
        self.assertEqual(code, 0, text)
        self.assertEqual([i["path"] for i in rep["worktrees"]["removed"]], [self.wt])
        self.assertTrue(rep["worktrees"]["removed"][0]["sha"])
        self.assertEqual(rep["worktrees"]["removed"][0]["branch"], "wt")
        self.assertFalse(os.path.exists(self.wt))
        self.assertTrue(os.path.exists(dirty) and os.path.exists(ahead))
        self.assertIn("wt", sh("git", "branch", "--list", "wt", cwd=self.repo))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_apply_needs_a_plan(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            lc.main(["worktrees", "--apply"])
        self.assertTrue(os.path.exists(self.wt))

    def test_bad_old_or_applied_plan(self):
        good = json.loads(Path(self.dry()[3]).read_text())
        plan = os.path.join(self.tmp, "plan.json")
        for data in ("{", dict(good, created=time.time() - 2 * lc.DAY), dict(good, apply=True),
                     dict(good, created=time.time() + 999), {"created": time.time()}):
            Path(plan).write_text(data if isinstance(data, str) else json.dumps(data))
            self.assertEqual(self.apply(plan)[0], 2)
            self.assertTrue(os.path.exists(self.wt))

    def test_not_in_plan_is_kept(self):
        plan = self.dry()[3]
        later = self.add("later")
        self.apply(plan)
        self.assertTrue(os.path.exists(later))

    def test_plan_days_are_not_lowered(self):
        plan = self.dry("--older-than", "30")[3]
        self.age(self.wt, time.time() - 20 * lc.DAY)
        self.apply(plan)
        self.assertTrue(os.path.exists(self.wt))

    def test_changes_after_dry_run(self):
        plan = self.dry()[3]
        Path(self.wt, "new").write_text("x")
        self.apply(plan)
        self.assertTrue(os.path.exists(self.wt))

    def test_remote_branch_deleted_after_dry_run(self):
        self.commit(self.wt)
        sh("git", "push", "-q", "origin", "wt", cwd=self.wt)
        self.age(self.wt)
        plan = self.dry()[3]
        sh("git", "branch", "-D", "wt", cwd=self.origin)
        rep = self.apply(plan)[2]
        self.assertEqual(rep["worktrees"]["not_removed"][0]["reason"], "commits not on the remote")
        self.assertTrue(os.path.exists(self.wt))

    def test_offline(self):
        plan = self.dry()[3]
        os.rename(self.origin, self.origin + ".off")
        rep = self.apply(plan)[2]
        self.assertEqual(rep["worktrees"]["not_removed"][0]["reason"], "could not fetch")
        self.assertTrue(os.path.exists(self.wt))

    def test_state_unclear_at_apply(self):
        plan = self.dry()[3]
        self.live("{")
        self.assertEqual(self.apply(plan)[0], 2)
        self.assertTrue(os.path.exists(self.wt))

    def test_partial_run_is_reported(self):
        self.add("wt2")
        plan = self.dry()[3]
        real, calls = lc.State, []

        def flaky():
            calls.append(1)
            if len(calls) == 3:
                raise lc.StateError("boom")
            return real()

        with mock.patch.object(lc, "State", flaky):
            code, _, rep, _ = self.apply(plan)
        self.assertEqual((code, len(rep["worktrees"]["removed"]), rep["error"]), (2, 1, "boom"))

    def test_limit(self):
        self.add("wt2")
        rep = self.apply(self.dry()[3], "--limit", "1")[2]
        self.assertEqual(len(rep["worktrees"]["removed"]), 1)

    def test_never_forces(self):
        seen, real = [], lc.run

        def spy(cmd, **kw):
            seen.append(cmd)
            return real(cmd, **kw)

        plan = self.dry()[3]
        with mock.patch.object(lc, "run", spy):
            self.apply(plan)
        flat = [" ".join(c) for c in seen]
        self.assertTrue(any("worktree remove" in c for c in flat))
        self.assertFalse(any(" -f" in c or "--force" in c or "clean" in c or c.startswith("rm")
                             for c in flat))

    def test_days_come_from_the_plan(self):
        self.age(self.wt, time.time() - 10 * lc.DAY)
        self.apply(self.dry("--older-than", "7")[3])
        self.assertFalse(os.path.exists(self.wt))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            lc.main(["worktrees", "--apply", "--plan", "x", "--older-than", "7"])

    def test_plan_age_under_the_minimum(self):
        path = self.dry()[3]
        Path(path).write_text(json.dumps(dict(json.loads(Path(path).read_text()), older_than=1)))
        self.assertEqual(self.apply(path)[0], 2)
        self.assertTrue(os.path.exists(self.wt))

    def test_root_comes_from_the_plan(self):
        far = os.path.join(self.tmp, "a", "b", "c", "repo")
        os.makedirs(os.path.dirname(far))
        sh("git", "clone", "-q", self.origin, far)
        sh("git", "worktree", "add", "-q", "-b", "far", far + "-wt", "origin/main", cwd=far)
        self.age(far + "-wt")
        plan = self.main("scan", "--root", os.path.dirname(far))[3]
        self.apply(plan)
        self.assertFalse(os.path.exists(far + "-wt"))

    def test_one_broken_repo_does_not_stop_the_rest(self):
        plan = self.dry()[3]
        data = json.loads(Path(plan).read_text())
        data["worktrees"]["eligible"].insert(0, {"repo": self.tmp + "/aaa", "path": "/x"})
        Path(plan).write_text(json.dumps(data))
        code, _, rep, _ = self.apply(plan)
        self.assertEqual((code, len(rep["worktrees"]["removed"])), (0, 1))

    def test_undo_data_is_on_disk_before_removing(self):
        seen, real = [], lc.git

        def spy(where, *a, **kw):
            if a[:2] == ("worktree", "remove"):
                folder = self.home / ".claude" / "local-cleanup"
                last = sorted(folder.glob("*.json"))[-1]
                seen.append(json.loads(last.read_text())["worktrees"]["removing"])
            return real(where, *a, **kw)

        plan = self.dry()[3]
        with mock.patch.object(lc, "git", spy):
            self.apply(plan)
        self.assertEqual((seen[0]["path"], seen[0]["branch"]), (self.wt, "wt"))
        self.assertTrue(seen[0]["sha"])

    def test_fetch_only_touches_origin_branches(self):
        sh("git", "config", "fetch.pruneTags", "true", cwd=self.repo)
        sh("git", "config", "remote.origin.pruneTags", "true", cwd=self.repo)
        sh("git", "config", "--replace-all", "remote.origin.fetch", "+refs/*:refs/*", cwd=self.repo)
        sh("git", "tag", "local-only", cwd=self.repo)
        sh("git", "branch", "local-branch", cwd=self.repo)
        plan = self.dry()[3]
        self.apply(plan)
        self.assertFalse(os.path.exists(self.wt))
        self.assertEqual(sh("git", "tag", cwd=self.repo), "local-only")
        self.assertIn("local-branch", sh("git", "branch", cwd=self.repo))

    def test_moved_or_missing_worktree_stays_registered(self):
        moved = self.wt + "-moved"
        os.rename(self.wt, moved)
        rep = self.dry()
        self.assertIn("gone but still registered", rep[1])
        sh("git", "config", "gc.auto", "1", cwd=self.repo)
        self.apply(rep[3])
        sh("git", "worktree", "repair", moved, cwd=self.repo)
        self.assertEqual(sh("git", "status", "--porcelain", cwd=moved), "")


class Caches(Base):
    def setUp(self):
        super().setUp()
        self.log = Path(self.tmp, "log")
        self.cache = Path(self.tmp, "cache")
        (self.cache / "_cacache").mkdir(parents=True)
        (self.cache / "_cacache" / "x").write_text("x")
        self.stub("npm", 'case "$1" in config) echo %s;; *) echo "npm $@" >> %s;; esac'
                  % (self.cache, self.log))
        uv = Path(self.tmp, "uvcache")
        uv.mkdir()
        self.uv = uv
        self.stub("uv", 'case "$2" in dir) echo %s;; *) echo "uv $@" >> %s;; esac'
                  % (uv, self.log))

    def logged(self):
        return self.log.read_text() if self.log.exists() else ""

    def test_dry_run_runs_no_clean(self):
        self.main("caches")
        self.assertEqual(self.logged(), "")

    def test_apply(self):
        rep = self.main("caches", "--apply")[2]
        self.assertIn("npm cache clean --force", self.logged())
        self.assertIn("uv cache clean", self.logged())
        self.assertEqual({r["tool"] for r in rep["caches"]}, {"npm", "uv"})

    def test_open_file_blocks_uv(self):
        f = self.uv / "lib.so"
        f.write_text("x")
        with open(f):
            rep = self.main("caches", "--apply")[2]
        self.assertTrue([r for r in rep["caches"] if r["tool"] == "uv"][0]["blocked"])
        self.assertNotIn("uv cache clean", self.logged())

    def test_only_known_tools(self):
        self.stub("gem", 'echo "gem $@" >> %s' % self.log)
        (self.cache / "_npx").mkdir()
        self.main("caches", "--apply")
        self.assertNotIn("gem", self.logged())
        self.assertNotIn("npx", self.logged())

    def test_brew_dry_run_size_then_native_cleanup(self):
        brew_cache = Path(self.tmp, "brewcache")
        brew_cache.mkdir()
        self.stub("brew", 'case "$1 $2" in "--cache ") echo %s;; "cleanup -n") '
                  'echo "This operation would free approximately 1.1GB of disk space.";; '
                  '*) echo "brew $@" >> %s;; esac' % (brew_cache, self.log))
        rep = self.main("caches")[2]
        row = [r for r in rep["caches"] if r["tool"] == "brew"][0]
        self.assertEqual(row["bytes"], int(1.1 * (1 << 30)))
        self.assertEqual(row["tier"], "auto")
        self.assertEqual(self.logged(), "")
        self.main("caches", "--apply")
        self.assertIn("brew cleanup --prune=all -s", self.logged())

    def test_missing_npm_cache_is_zero_not_unknown(self):
        shutil.rmtree(self.cache / "_cacache")
        rep = self.main("caches")[2]
        self.assertEqual([r for r in rep["caches"] if r["tool"] == "npm"][0]["bytes"], 0)

    def test_ps_fails(self):
        self.stub("ps", "exit 1")
        self.assertEqual(self.main("caches", "--apply")[0], 2)
        self.assertEqual(self.logged(), "")


class NodeModules(Base):
    def setUp(self):
        super().setUp()
        Path(self.repo, "package-lock.json").write_text("{}")
        sh("git", "add", "package-lock.json", cwd=self.repo)
        sh("git", "commit", "-qm", "lock", cwd=self.repo)
        self.nm = Path(self.repo, "node_modules")
        (self.nm / "left-pad").mkdir(parents=True)
        (self.nm / "left-pad" / "index.js").write_text("x")

    def nm_run(self, *argv):
        return self.main("node-modules", *argv)

    def test_dry_run_keeps_everything(self):
        rep = self.nm_run("--root", str(self.home))[2]
        self.assertEqual([r["path"] for r in rep["node-modules"]["eligible"]], [str(self.nm)])
        self.assertTrue(self.nm.exists())

    def test_apply_removes_only_node_modules(self):
        Path(self.repo, ".env").write_text("SECRET=1")
        rep = self.nm_run("--apply")[2]
        self.assertFalse(self.nm.exists())
        self.assertTrue(Path(self.repo, ".env").exists())
        self.assertTrue(Path(self.repo, "package-lock.json").exists())
        self.assertEqual(len(rep["node-modules"]["removed"]), 1)

    def test_worktree_node_modules_found(self):
        wt_nm = Path(self.wt, "node_modules")
        wt_nm.mkdir()
        Path(self.wt, "package-lock.json").write_text("{}")
        self.nm_run("--apply")
        self.assertFalse(wt_nm.exists())

    def test_no_lockfile_kept(self):
        os.remove(Path(self.repo, "package-lock.json"))
        rep = self.nm_run("--apply")[2]
        self.assertTrue(self.nm.exists())
        self.assertIn("lockfile", rep["node-modules"]["kept"][0]["reason"])
        self.nm_run("--apply", "--without-lockfile")
        self.assertFalse(self.nm.exists())

    def test_tracked_kept(self):
        Path(self.repo, ".gitignore").write_text("")
        sh("git", "add", "-f", "node_modules", cwd=self.repo)
        sh("git", "commit", "-qm", "vendor", cwd=self.repo)
        rep = self.nm_run("--apply")[2]
        self.assertTrue(self.nm.exists())
        self.assertEqual(rep["node-modules"]["kept"][0]["reason"], "tracked by git")

    def test_symlink_not_followed(self):
        target = Path(self.tmp, "shared")
        (target / "pkg").mkdir(parents=True)
        shutil.rmtree(self.nm)
        os.symlink(target, self.nm)
        self.nm_run("--apply")
        self.assertTrue((target / "pkg").exists())

    def test_open_file_blocks(self):
        f = self.nm / "left-pad" / "index.js"
        with open(f):
            rep = self.nm_run("--apply")[2]
        self.assertTrue(self.nm.exists())
        self.assertTrue(rep["node-modules"]["kept"])

    def test_outside_repo_untouched(self):
        loose = self.home / "scratch" / "node_modules"
        loose.mkdir(parents=True)
        Path(self.home, "scratch", "package-lock.json").write_text("{}")
        self.nm_run("--apply")
        self.assertTrue(loose.exists())


class Guards(unittest.TestCase):
    def test_platform_and_cloud(self):
        self.assertIsNone(lc.supported("darwin", {}))
        self.assertIn("macOS", lc.supported("linux", {}))
        self.assertIn("cloud", lc.supported("darwin", {"CLAUDE_CODE_REMOTE": "true"}))

    def test_source_never_deletes_by_itself(self):
        src = Path(lc.__file__).read_text()
        for bad in ("rmtree", "os.remove", "unlink", "os.rmdir", '["rm"', "reset --hard"):
            self.assertNotIn(bad, src)

    def test_deps_cleanup_deletes_only_node_modules(self):
        import deps_cleanup
        src = Path(deps_cleanup.__file__).read_text()
        self.assertEqual(src.count("rmtree("), 1)
        for bad in ("os.remove", "unlink", "os.rmdir", '["rm"', "reset --hard"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
