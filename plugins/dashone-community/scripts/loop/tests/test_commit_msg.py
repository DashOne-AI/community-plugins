import importlib.machinery
import importlib.util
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

    def test_merge_commit_allowed(self):
        self.ok("Merge branch 'staging' into jane/abc-100-fe\n")
        self.ok("Merge remote-tracking branch 'origin/staging'\n\n# Conflicts:\n#\tfile\n")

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


class MainTests(unittest.TestCase):
    def run_hook(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "MSG")
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            return subprocess.run([sys.executable, str(HOOK), p], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, universal_newlines=True)

    def test_exit_codes(self):
        good = self.run_hook("U1: x\n\nUnit: ABC-1\n")
        self.assertEqual(good.returncode, 0)
        bad = self.run_hook("U1: x\n\nno trailer\n")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("Unit: <ISSUE-ID>", bad.stderr)
        self.assertNotIn("Traceback", bad.stderr)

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
