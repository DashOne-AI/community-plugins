import contextlib
import importlib.machinery
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[3] / "templates" / "commit-msg"
_LOADER = importlib.machinery.SourceFileLoader("commit_msg", str(HOOK))
_SPEC = importlib.util.spec_from_loader("commit_msg", _LOADER)
hook = importlib.util.module_from_spec(_SPEC)
_LOADER.exec_module(hook)


class CheckTests(unittest.TestCase):
    def ok(self, msg):
        ok, reason = hook.check(msg)
        self.assertTrue(ok, reason)

    def bad(self, msg):
        ok, reason = hook.check(msg)
        self.assertFalse(ok)
        self.assertIn("Unit:", reason)

    def test_trailer_present(self):
        self.ok("U1: thing\n\nBody text.\n\nUnit: ABC-123\n")

    def test_trailer_with_other_trailers(self):
        self.ok("U1: thing\n\nUnit: ABC-1\nCo-Authored-By: A <a@example.com>\nClaude-Session: x\n")

    def test_absent(self):
        self.bad("U1: thing\n\nBody text only.\n")

    def test_subject_only(self):
        self.bad("U1: thing\n")

    def test_trailer_in_body_not_in_last_paragraph(self):
        self.bad("U1: thing\n\nUnit: ABC-1\n\nMore prose after it.\n")

    def test_trailer_as_subject(self):
        self.bad("Unit: ABC-1\n")

    def test_comment_lines_ignored(self):
        self.ok("U1: thing\n\nUnit: ABC-1\n# Please enter the commit message\n# Unit: ZZZ-9\n")
        self.bad("U1: thing\n\nbody\n# Unit: ABC-1\n")

    def test_merge_commit_allowed_only_when_merging(self):
        ok, _ = hook.check("Merge branch 'staging' into jane/abc-100-fe\n", merge=True)
        self.assertTrue(ok)
        ok, _ = hook.check("Merge remote-tracking branch 'origin/staging'\n\n# Conflicts:\n", merge=True)
        self.assertTrue(ok)

    def test_merge_subject_without_merge_in_progress_is_checked(self):
        self.bad("Merge branch 'staging' into jane/abc-100-fe\n")
        self.bad("Merge the thing\n\nbody only\n")
        self.ok("Merge the thing\n\nUnit: ABC-1\n")

    def test_scissors_line_drops_the_rest(self):
        self.bad("U1: x\n\nbody\n# ------------------------ >8 ------------------------\n"
                 "# Do not modify or remove the line above.\ndiff --git a/f b/f\n\nUnit: ABC-1\n")
        self.ok("U1: x\n\nUnit: ABC-1\n# ------------------------ >8 ------------------------\n"
                "diff --git a/f b/f\n\nmore\n")

    def test_custom_comment_char(self):
        ok, _ = hook.check("U1: x\n\nUnit: ABC-1\n; note\n; Unit: ZZZ-9\n", prefixes=(";",))
        self.assertTrue(ok)
        ok, _ = hook.check("U1: x\n\nbody\n; Unit: ABC-1\n", prefixes=(";",))
        self.assertFalse(ok)
        ok, _ = hook.check("U1: x\n\nUnit: ABC-1\n; c\n", prefixes=hook.AUTO_CHARS)
        self.assertTrue(ok)
        ok, _ = hook.check("U1: x\n\nUnit: ABC-1\n; ------------------------ >8 ------------------------\nx\n\ny\n",
                           prefixes=(";",))
        self.assertTrue(ok)

    def test_bad_id_format(self):
        for bad in ("abc-1", "ABC1", "A-1", "ABC-", "ABC-x", "1BC-1", "ABC-1 extra"):
            self.bad("U1: thing\n\nUnit: %s\n" % bad)

    def test_valid_id_shapes(self):
        for good in ("DAS-1959", "AB-1", "A1-22", "ABC-100000"):
            self.ok("U1: thing\n\nUnit: %s\n" % good)

    def test_fixup_has_no_exception(self):
        self.bad("fixup! U1: thing\n")
        self.ok("fixup! U1: thing\n\nUnit: ABC-1\n")

    def test_empty(self):
        ok, reason = hook.check("# only a comment\n")
        self.assertFalse(ok)
        self.assertIn("empty", reason)

    def test_trailing_whitespace_and_crlf(self):
        self.ok("U1: thing\r\n\r\nUnit: ABC-1  \r\n")


class FakeRun:
    def __init__(self, comment_char="", merge_head=None):
        self.comment_char, self.merge_head, self.calls = comment_char, merge_head, []

    def __call__(self, cmd):
        self.calls.append(cmd)

        class R:
            returncode, stdout = 0, ""
        r = R()
        if cmd[:3] == ["git", "config", "--get"]:
            r.stdout, r.returncode = self.comment_char, (0 if self.comment_char else 1)
        elif cmd[:3] == ["git", "rev-parse", "--git-path"]:
            r.stdout = (self.merge_head or "/nonexistent/MERGE_HEAD") + "\n"
        return r


class MainTests(unittest.TestCase):
    def run_hook(self, text, fake=None):
        old = hook._run
        hook._run = fake or FakeRun()
        try:
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "MSG")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    code = hook.main([p])
                return code, err.getvalue()
        finally:
            hook._run = old

    def test_exit_codes(self):
        self.assertEqual(self.run_hook("U1: x\n\nUnit: ABC-1\n")[0], 0)
        code, err = self.run_hook("U1: x\n\nno trailer\n")
        self.assertEqual(code, 1)
        self.assertIn("Unit: <ISSUE-ID>", err)
        self.assertNotIn("Traceback", err)

    def test_merge_head_exempts_the_commit(self):
        with tempfile.TemporaryDirectory() as d:
            mh = os.path.join(d, "MERGE_HEAD")
            open(mh, "w").close()
            self.assertEqual(self.run_hook("Merge branch 'x'\n", FakeRun(merge_head=mh))[0], 0)
        self.assertEqual(self.run_hook("Merge branch 'x'\n")[0], 1)

    def test_core_comment_char_is_honored(self):
        msg = "U1: x\n\nbody\n; Unit: ABC-1\n"
        self.assertEqual(self.run_hook(msg, FakeRun(comment_char=";"))[0], 1)
        self.assertEqual(self.run_hook("U1: x\n\nUnit: ABC-1\n; hi\n", FakeRun(comment_char=";"))[0], 0)
        self.assertEqual(hook.comment_prefixes.__name__, "comment_prefixes")

    def test_usage_errors(self):
        p = subprocess.run([sys.executable, str(HOOK)], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(p.returncode, 2)
        p = subprocess.run([sys.executable, str(HOOK), "/nonexistent/MSG"], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(p.returncode, 2)
        self.assertNotIn("Traceback", p.stderr)

    def test_hook_is_executable(self):
        self.assertTrue(os.access(str(HOOK), os.X_OK))


if __name__ == "__main__":
    unittest.main()
