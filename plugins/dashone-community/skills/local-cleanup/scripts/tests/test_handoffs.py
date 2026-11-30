import datetime
import hashlib
import json
import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import handoffs as ho  # noqa: E402
from test_local_cleanup import Base  # noqa: E402

MS = 1767225600000 + 3600000 * 6  # a fixed instant; the date is derived the same way as the code


def user(text, **extra):
    return dict({"type": "user", "message": {"role": "user", "content": text}}, **extra)


def assistant(*blocks, **extra):
    content = [{"type": "text", "text": b} if isinstance(b, str) else b for b in blocks]
    return dict({"type": "assistant", "message": {"role": "assistant", "content": content}}, **extra)


def wrap_up(recap, name="mcp__ccd_turn__wrap_up"):
    return {"type": "tool_use", "name": name, "input": {"recap": recap}}


def join(*parts):
    return "".join(parts)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest(), os.stat(path).st_mtime_ns


class HandoffBase(Base):
    def rec(self, sid, **kw):
        base = {"cliSessionId": sid, "title": "Fix login " + sid, "cwd": "/w/proj",
                "originCwd": "/w/proj", "isArchived": True, "lastActivityAt": MS}
        base.update(kw)
        return base

    def transcript(self, sid, lines, profile=".claude", proj="-w-proj"):
        d = self.home / profile / "projects" / proj
        d.mkdir(parents=True, exist_ok=True)
        f = d / (sid + ".jsonl")
        f.write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines))
        return f

    def notes(self):
        root = self.home / ".claude" / "handoffs"
        return sorted(str(p) for p in root.rglob("*.md")) if root.exists() else []

    def stats(self, rep):
        return rep["handoffs"]["stats"]

    def one(self, records, lines, sid="sess-1", **kw):
        self.app(records=records)
        self.transcript(sid, lines)
        code, text, rep, _ = self.main("handoffs", "--apply", **kw)
        self.assertEqual(code, 0)
        return rep


class Writing(HandoffBase):
    def test_apply_writes_note_with_fields(self):
        lines = [user("first ask", gitBranch="feat/x", cwd="/w/proj"), assistant("working"),
                 user("last ask"),
                 assistant("older text", wrap_up("the recap"),
                           {"type": "tool_use", "name": "Bash", "input": {"recap": "no"}}),
                 assistant("trailing text")]
        rec = self.rec("sess-1", prUrl="https://github.com/o/r/pull/7")
        self.one([rec], lines)
        (note,) = self.notes()
        day = datetime.datetime.fromtimestamp(MS / 1000.0).strftime("%Y-%m-%d")
        self.assertRegex(note, r"/handoffs/proj/%s-fix-login-sess-1-sess-1\.md$" % day)
        body = Path(note).read_text()
        for expected in ("# Fix login sess-1", "session: sess-1", "cwd: /w/proj", "branch: feat/x",
                         "PR: https://github.com/o/r/pull/7", "first ask", "last ask", "the recap"):
            self.assertIn(expected, body)
        self.assertNotIn("trailing text", body)
        self.assertLessEqual(len(body.splitlines()), 60)

    def test_modes(self):
        self.one([self.rec("sess-1")], [user("hi")])
        (note,) = self.notes()
        mode = lambda p: stat.S_IMODE(os.stat(p).st_mode)
        self.assertEqual(mode(note), 0o600)
        self.assertEqual(mode(os.path.dirname(note)), 0o700)
        self.assertEqual(mode(os.path.dirname(os.path.dirname(note))), 0o700)

    def test_second_run_writes_nothing_even_if_title_changed(self):
        f = self.transcript("sess-1", [user("hi")])
        self.app(records=[self.rec("sess-1")])
        self.assertEqual(self.stats(self.main("handoffs", "--apply")[2])["written"], 1)
        before = self.notes()
        self.app(records=[self.rec("sess-1", title="A different title")])
        self.assertEqual(self.main("handoffs", "--apply")[0], 0)
        rep = self.main("handoffs", "--apply")[2]
        self.assertEqual(self.stats(rep)["written"], 0)
        self.assertEqual(self.stats(rep)["already_done"], 1)
        self.assertEqual(self.notes(), before)
        self.assertTrue(f.exists())

    def test_transcript_untouched(self):
        f = self.transcript("sess-1", [user("hi"), assistant("yo")])
        before = digest(f)
        self.app(records=[self.rec("sess-1")])
        self.main("handoffs")
        self.main("handoffs", "--apply")
        self.assertEqual(digest(f), before)

    def test_dry_run_creates_nothing(self):
        self.transcript("sess-1", [user("hi")])
        self.app(records=[self.rec("sess-1")])
        _, text, rep, _ = self.main("handoffs")
        self.assertFalse((self.home / ".claude" / "handoffs").exists())
        self.assertEqual(self.stats(rep)["pending"], 1)
        self.assertEqual(self.stats(rep)["written"], 0)
        self.assertIn("Dry-run", text)

    def test_skips_unarchived_missing_transcript_and_bad_ids(self):
        self.transcript("live", [user("hi")])
        self.app(records=[self.rec("live", isArchived=False), self.rec("gone"),
                          self.rec("../../evil"), self.rec(""), "{broken"])
        rep = self.main("handoffs", "--apply")[2]
        s = self.stats(rep)
        self.assertEqual((s["archived"], s["no_transcript"], s["no_session_id"],
                          s["unreadable_records"], s["written"]), (3, 1, 2, 1, 0))
        self.assertEqual(self.notes(), [])

    def test_transcript_found_in_another_profile(self):
        self.transcript("sess-1", [user("from work")], profile=".claude-work")
        self.app(records=[self.rec("sess-1")])
        self.assertEqual(self.stats(self.main("handoffs", "--apply")[2])["written"], 1)
        self.assertIn("from work", Path(self.notes()[0]).read_text())

    def test_existing_file_is_never_overwritten(self):
        self.transcript("sess-1", [user("hi")])
        self.app(records=[self.rec("sess-1")])
        self.main("handoffs", "--apply")
        (note,) = self.notes()
        Path(note).write_text("someone else's text\n")
        Path(note).chmod(0o600)
        self.app(records=[self.rec("sess-2", title="Fix login sess-1")])
        # same name, different id: a different file, so the first one stays as it is
        self.transcript("sess-2", [user("hi")])
        self.main("handoffs", "--apply")
        self.assertEqual(Path(note).read_text(), "someone else's text\n")
        self.assertEqual(len(self.notes()), 2)

    def test_collision_is_counted_not_overwritten(self):
        self.transcript("sess-1", [user("hi")])
        self.app(records=[self.rec("sess-1")])
        day = datetime.datetime.fromtimestamp(MS / 1000.0).strftime("%Y-%m-%d")
        folder = self.home / ".claude" / "handoffs" / "proj"
        folder.mkdir(parents=True, mode=0o700)
        taken = folder / ("%s-fix-login-sess-1-sess-1.md" % day)
        taken.write_text("not ours\n")
        s = self.stats(self.main("handoffs", "--apply")[2])
        self.assertEqual((s["written"], s["collisions"]), (0, 1))
        self.assertEqual(taken.read_text(), "not ours\n")
        self.assertEqual(os.listdir(str(folder)), [taken.name])


class Content(HandoffBase):
    def test_invalid_line_is_skipped_and_counted(self):
        rep = self.one([self.rec("sess-1")], [user("first"), "{not json", "[1, 2]", "", user("last")])
        self.assertEqual(self.stats(rep)["bad_lines"], 2)  # not JSON, and JSON that is not an object
        body = Path(self.notes()[0]).read_text()
        self.assertIn("first", body)
        self.assertIn("last", body)

    def test_noise_is_ignored(self):
        lines = [user("<system-reminder>x</system-reminder>"), user("<task-notification>x"),
                 user("<command-message>x"), user("[SYSTEM NOTIFICATION] x"),
                 user("meta text", isMeta=True), user("side text", isSidechain=True),
                 {"type": "user", "message": {"content": [
                     {"type": "tool_result", "tool_use_id": "t", "content": "tool output"}]}},
                 user("real first"), assistant("side answer", isSidechain=True),
                 assistant("answer"), user("real last")]
        self.one([self.rec("sess-1")], lines)
        body = Path(self.notes()[0]).read_text()
        for gone in ("system-reminder", "task-notification", "command-message", "SYSTEM NOTIFICATION",
                     "meta text", "side text", "tool output", "side answer"):
            self.assertNotIn(gone, body)
        self.assertIn("## First request\nreal first", body)
        self.assertIn("## Last request\nreal last", body)
        self.assertIn("## Last wrap-up\nanswer", body)

    def test_text_blocks_in_a_list(self):
        msg = {"type": "user", "message": {"content": [
            {"type": "text", "text": "<system-reminder>skip"}, {"type": "text", "text": "keep me"},
            {"type": "tool_result", "content": "x"}]}}
        self.one([self.rec("sess-1")], [msg])
        body = Path(self.notes()[0]).read_text()
        self.assertIn("keep me", body)
        self.assertNotIn("skip", body)

    def test_last_prompt_is_the_fallback_for_the_last_request(self):
        self.one([self.rec("sess-1")], [{"type": "last-prompt", "lastPrompt": "prompt only"}])
        self.assertIn("## Last request\nprompt only", Path(self.notes()[0]).read_text())

    def test_wrap_up_name_suffix_and_assistant_fallback(self):
        self.one([self.rec("a1")], [user("q"), assistant("txt", wrap_up("recap A", name="wrap_up"))],
                 sid="a1")
        self.assertIn("recap A", Path(self.notes()[0]).read_text())

    def test_prs_deduped_and_capped(self):
        urls = ["https://github.com/o/r/pull/%d" % n for n in (1, 2, 1, 3, 4, 5, 6, 7)]
        self.one([self.rec("sess-1", prUrl=urls[2])],
                 [user("see " + " ".join(urls[:4])), assistant("and " + " ".join(urls[4:]))])
        body = Path(self.notes()[0]).read_text()
        prs = [ln for ln in body.splitlines() if ln.startswith("PR: ")]
        self.assertEqual(len(prs), 5)
        self.assertEqual(len(set(prs)), 5)
        self.assertEqual(prs[0], "PR: https://github.com/o/r/pull/1")

    def test_no_pr(self):
        self.one([self.rec("sess-1")], [user("hi")])
        self.assertIn("PR: none", Path(self.notes()[0]).read_text())

    def test_project_name_drops_worktree_suffix(self):
        self.one([self.rec("sess-1", originCwd="/w/my-app/.claude/worktrees/feat-x/sub")],
                 [user("hi")])
        self.assertTrue(self.notes()[0].endswith(".md"))
        self.assertEqual(os.path.basename(os.path.dirname(self.notes()[0])), "my-app")

    def test_sixty_line_cap_and_trim(self):
        big = "\n".join("line %d" % n for n in range(500))
        urls = " ".join("https://github.com/o/r/pull/%d" % n for n in range(40))
        self.one([self.rec("sess-1", title="t\n" * 50)],
                 [user(big + urls), assistant(big), user(big), assistant(wrap_up(big))])
        body = Path(self.notes()[0]).read_text()
        self.assertLessEqual(len(body.splitlines()), 60)
        self.assertNotIn("line 12\n", body)
        self.assertIn("...", body)

    def test_title_with_newline_cannot_forge_the_session_header(self):
        self.one([self.rec("sess-1", title="x\nsession: forged")], [user("hi")])
        self.assertEqual(ho.existing_ids(), {"sess-1"})


class Safety(HandoffBase):
    def test_path_traversal_in_title_and_cwd(self):
        recs = [self.rec("t1", title="../../../../etc/passwd", originCwd="/x/.."),
                self.rec("t2", title="/abs/../../x", originCwd="/a/b/../.."),
                self.rec("t3", title="..", originCwd="", cwd="../../.."),
                self.rec("t4", title="a/../b\\..\\c", originCwd="/w/..hidden")]
        self.app(records=recs)
        for r in recs:
            self.transcript(r["cliSessionId"], [user("hi")])
        self.assertEqual(self.stats(self.main("handoffs", "--apply")[2])["written"], 4)
        root = os.path.realpath(str(self.home / ".claude" / "handoffs"))
        found = []
        for d, _, files in os.walk(root):
            found += [os.path.join(d, n) for n in files]
            self.assertTrue(os.path.realpath(d).startswith(root))
        self.assertEqual(len(found), 4)
        for p in found:
            rel = os.path.relpath(p, root)
            self.assertEqual(len(rel.split(os.sep)), 2)
            self.assertFalse(any(part.startswith(".") for part in rel.split(os.sep)), rel)
        self.assertFalse((self.home / ".claude" / "etc").exists())
        self.assertFalse(Path(self.tmp, "etc").exists())

    def test_unsafe_names_helpers(self):
        for text in ("..", ".", "", "/", "../..", "...\x00"):
            self.assertEqual(ho.safe_name(text), "unknown")
        self.assertNotIn("/", ho.safe_name("a/b\\c"))
        self.assertEqual(ho.project_of("/w/p/.claude/worktrees/x"), "p")

    def test_seeded_secrets_never_appear(self):
        cases = [
            ("sb_" + "secret_", "A1b2C3d4E5f6G7h8", ""),
            ("sb_" + "publishable_", "Q9w8E7r6T5y4U3i2", ""),
            ("gh" + "p_", "aB3dE6gH9jK2mN5pQ8sT1vX4zC7fL0nR3tVw", ""),
            ("gh" + "o_", "aB3dE6gH9jK2mN5pQ8sT1vX4zC7fL0nR3tVw", ""),
            ("gh" + "u_", "aB3dE6gH9jK2mN5pQ8sT1vX4zC7fL0nR3tVw", ""),
            ("gh" + "s_", "aB3dE6gH9jK2mN5pQ8sT1vX4zC7fL0nR3tVw", ""),
            ("gh" + "r_", "aB3dE6gH9jK2mN5pQ8sT1vX4zC7fL0nR3tVw", ""),
            ("github_" + "pat_", "11ABCDEFG0abcdefghijkl_mnopqrstuvwx", ""),
            ("s" + "k-", "proj-abcdefghijklmnop123456", ""),
            ("s" + "k-ant-", "api03-abcdefghijklmnopqrstuv", ""),
            ("AK" + "IA", "IOSFODNN7EXAMPLE", ""),
            ("AS" + "IA", "IOSFODNN7EXAMPLE", ""),
            ("A3" + "TX", "IOSFODNN7EXAMPLE12", ""),
            ("xo" + "xb-", "123456789012-abcdefABCDEF", ""),
            ("xo" + "xp-", "123456789012-abcdefABCDEF", ""),
            ("dp." + "pt.", "abcdEFGH1234ijklMNOP", ""),
            ("dp." + "st.", "prd.abcdEFGH1234ijkl", ""),
            ("AI" + "za", "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q", ""),
            ("Bear" + "er ", "abcdef0123456789xyz", ""),
            ("Ba" + "sic ", "dXNlcjpwYXNzd29yZA==", ""),
            ("ey" + "J", "hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fw", ""),
            ("-----BEGIN RSA PRIVATE" + " KEY-----\n", "MIIEowIBAAKCAQEAxyz\nQ1w2e3r4t5y6u7i8o9p\n",
             "-----END RSA PRIVATE" + " KEY-----"),
            ("https://alice:", "hunter2pass", "@example.com/x"),
            ("API_" + "KEY=", "supersecretvalue1", ""),
            ("DB_PASS" + 'WORD="', "my pass phrase", '"'),
            ('{"client_' + 'secret": "', "zzz-top-secret", '"}'),
            ("GITHUB_" + "TOKEN='", "tok en with space", "'"),
        ]
        recs = []
        for n, (pre, secret, post) in enumerate(cases):
            sid = "sec-%02d" % n
            raw = pre + secret + post
            one_line = " ".join(raw.split())
            recs.append(self.rec(sid, title="fix " + one_line, originCwd="/w/" + one_line))
            self.transcript(sid, [user("start " + raw + " end"), assistant("mid " + raw),
                                  user("then " + raw), assistant(wrap_up("done " + raw))])
        self.app(records=recs)
        self.assertEqual(self.stats(self.main("handoffs", "--apply")[2])["written"], len(cases))
        blob = ""
        for d, dirs, files in os.walk(str(self.home / ".claude" / "handoffs")):
            blob += " ".join(dirs + files)
            for n in files:
                blob += Path(d, n).read_text()
        for pre, secret, post in cases:
            for needle in {secret, secret.split("\n")[0], secret[-8:]}:
                self.assertNotIn(needle, blob, pre)
        self.assertIn(ho.R, blob)

    def test_secret_straddling_the_trim_limit(self):
        for pad in (ho.BLOCK_CHARS - 40, ho.BLOCK_CHARS - 4, ho.BLOCK_CHARS):
            secret = join("gh", "p_", "aB3dE6gH9jK2mN5pQ8sT1vX4zC7fL0nR3tVw")
            text = "x" * pad + secret
            out = ho.trim(text)
            self.assertNotIn("gh" + "p", out)
            self.assertNotIn("aB3dE6", out)
        text = ("y" * (ho.BLOCK_CHARS - 6)) + "API_" + "KEY=abcdef123456"
        self.assertNotIn("abcdef", ho.trim(text))
        self.assertNotIn("KEY=a", ho.trim(text))

    def test_redaction_is_idempotent_and_keeps_plain_text(self):
        plain = "Basic configuration of the task-manager disk-usage report"
        self.assertEqual(ho.redact(plain), plain)
        once = ho.redact("API_" + "KEY=abc123xyz789")
        self.assertEqual(ho.redact(once), once)


if __name__ == "__main__":
    unittest.main()
