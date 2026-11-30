import base64
import datetime
import hashlib
import json
import os
import stat
import sys
import time
import unittest
from unittest import mock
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
                 user("[SYSTEM NOTIFICATION] x"),
                 user("meta text", isMeta=True), user("side text", isSidechain=True),
                 {"type": "user", "message": {"content": [
                     {"type": "tool_result", "tool_use_id": "t", "content": "tool output"}]}},
                 user("real first"), assistant("side answer", isSidechain=True),
                 assistant("answer"), user("real last")]
        self.one([self.rec("sess-1")], lines)
        body = Path(self.notes()[0]).read_text()
        for gone in ("system-reminder", "task-notification", "SYSTEM NOTIFICATION",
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

    def test_prs_from_record_and_pr_link_lines_only(self):
        u = lambda n: "https://github.com/o/r/pull/%d" % n
        prs = [{"url": u(1), "own": False}, {"url": u(2), "own": True},
               {"url": u(3), "own": True, "dismissed": True},
               {"url": u(4), "inherited": True}, {"url": u(5)}, {"url": u(6), "own": True}]
        lines = [user("prose mentions " + u(90)), assistant("and " + u(91)),
                 {"type": "pr-link", "sessionId": "s", "prNumber": 7, "prUrl": u(7)},
                 {"type": "pr-link", "prUrl": u(2)}, {"type": "pr-link", "prUrl": u(8)},
                 {"type": "pr-link", "prUrl": u(9)}, {"type": "pr-link", "prUrl": u(10)}]
        self.one([self.rec("sess-1", prs=prs, prUrl=u(11))], lines)
        body = Path(self.notes()[0]).read_text()
        got = [ln[4:] for ln in body.splitlines() if ln.startswith("PR: ")]
        self.assertEqual(got, [u(2), u(6), u(1), u(5), u(11)])
        self.assertEqual(len([ln for ln in body.splitlines() if ln.startswith("PR: ")]), 5)
        self.assertNotIn("PR: https://github.com/o/r/pull/9", body)
        self.assertNotIn("pull/3", body)

    def test_pr_links_without_record_prs(self):
        self.one([self.rec("sess-1")], [user("hi"), {"type": "pr-link", "prUrl": "https://github.com/o/r/pull/4"}])
        self.assertIn("PR: https://github.com/o/r/pull/4", Path(self.notes()[0]).read_text())

    def test_branch_order(self):
        lines = [user("a", gitBranch="feat/t"), user("b", gitBranch="HEAD")]
        self.one([self.rec("a1", sourceBranch="src/b")], lines, sid="a1")
        self.one([self.rec("a2", branch="rec/b", sourceBranch="src/b", worktreeBranch="wt/x")], lines, sid="a2")
        self.one([self.rec("a3", worktreeBranch="wt/x")], lines, sid="a3")
        self.one([self.rec("a4")], [user("a", gitBranch="HEAD")], sid="a4")
        branches = {}
        for p in self.notes():
            t = Path(p).read_text()
            branches[t.split("session: ")[1].split("\n")[0]] = t.split("branch: ")[1].split("\n")[0]
        self.assertEqual(branches, {"a1": "src/b", "a2": "rec/b", "a3": "feat/t", "a4": ""})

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


class Turns(HandoffBase):
    def asks(self, lines, sid="sess-1", **kw):
        self.one([self.rec(sid, **kw)], lines, sid=sid)
        body = next(Path(p).read_text() for p in self.notes() if "session: %s\n" % sid in Path(p).read_text())
        pick = lambda h: body.split("## %s\n" % h)[1].split("\n\n")[0]
        return pick("First request"), pick("Last request")

    def test_skipped_turns(self):
        lines = [user("summary", isCompactSummary=True), user("meta", isMeta=True),
                 user("[Request interrupted by user]"), user("Caveat: local commands"),
                 user("<local-command-stdout>x</local-command-stdout>"),
                 user("<local-command-stderr>x"), user("<bash-stdout>o"),
                 user("<bash-stderr>e"), user("<ci-monitor-event>e"), user("<side-sessions-event>e"),
                 user("<agent-message>e"), user("<cross-session-message>e"),
                 user("the ask"), user("[Request interrupted by user for tool use]")]
        self.assertEqual(self.asks(lines), ("the ask", "the ask"))

    def test_slash_command_becomes_the_request(self):
        full = ("<command-message>init</command-message>\n<command-name>/init</command-name>\n"
                "<command-args>foo bar</command-args>")
        bare = "<command-message>done</command-message>\n<command-name>/done</command-name>\n<command-args></command-args>"
        self.assertEqual(self.asks([user(full), user(bare)]), ("/init foo bar", "/done"))

    def test_leading_reminders_are_stripped(self):
        r = "<system-reminder>one</system-reminder>\n<system-reminder>two</system-reminder>\n"
        self.assertEqual(self.asks([user(r + "real text")]), ("real text", "real text"))

    def test_only_reminders_falls_back_to_last_prompt_then_none(self):
        only = user("<system-reminder>x</system-reminder>")
        self.assertEqual(self.asks([only, {"type": "last-prompt", "lastPrompt": "fallback"}]),
                         ("fallback", "fallback"))
        self.assertEqual(self.asks([only], sid="sess-2")[0], "(none)")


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

    def test_bound_never_shows_a_cut_token(self):
        text = " " * (ho.BOUND - 10) + "ABCDEF1234567890XYZ"
        self.assertEqual(ho.bound(text).strip(), "")
        self.assertNotIn("ABCDEF", ho.trim(text + "\nline"))
        self.assertLessEqual(len(ho.bound("w " * 9000)), ho.BOUND)

    def test_redaction_is_idempotent_and_keeps_plain_text(self):
        plain = "Basic configuration of the task-manager disk-usage report"
        self.assertEqual(ho.redact(plain), plain)
        once = ho.redact("API_" + "KEY=abc123xyz789")
        self.assertEqual(ho.redact(once), once)


def secret(*parts):
    return "".join(parts)


class Redaction(unittest.TestCase):
    def gone(self, text, *needles):
        out = ho.redact(text)
        for n in needles:
            self.assertNotIn(n, out, text)
        self.assertEqual(ho.redact(out), out)
        return out

    def test_bearer_and_basic_any_case_with_quotes(self):
        for t in ("Authorization: bearer abc123DEFghi456", 'x "Bearer abc123DEFghi456"',
                  "BEARER   abc123DEFghi456", "'basic dXNlcjpwYXNz'", "Basic dXNlcjpwYXNzd29yZA=="):
            self.gone(t, "abc123DEF", "dXNlcjpw")

    def test_known_prefixes_from_four_chars(self):
        for pre in ("sk-", "sk_live_", "sk_test_", "rk_live_", "rk_test_", "pk_live_", "pk_test_",
                    "whsec_", "gh" + "p_", "gh" + "o_", "gh" + "u_", "gh" + "s_", "gh" + "r_",
                    "github_" + "pat_", "sb_secret_", "sb_publishable_", "xo" + "xb-", "xo" + "xe-",
                    "xapp-", "npm_", "glpat-", "lin_api_", "dp.pt.", "dp.st.", "dp.sa.", "AI" + "za",
                    "AK" + "IA", "AS" + "IA"):
            out = self.gone("see %sQ9w8 now" % pre, "Q9w8")
            self.assertIn(ho.R, out, pre)

    def test_continuation_line_of_a_prefixed_token(self):
        out = self.gone("key sk-ant-api03-AAAA\nBBBBccccDDDD1234\nplain words here", "BBBB", "AAAA")
        self.assertIn("plain words here", out)

    def test_jwt_and_pem_and_pgp_blocks(self):
        self.gone(secret("ey", "JhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4fw"), "SflKx")
        self.gone("a -----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\nBBBB\n-----END OPENSSH PRIVATE KEY----- z",
                  "AAAA", "BBBB")
        self.gone("-----BEGIN PGP MESSAGE-----\nhQEMA1234\n-----END PGP MESSAGE----- tail", "hQEMA")
        self.gone("-----BEGIN CERTIFICATE-----\nMIIC1234 never closed", "MIIC1234")
        self.assertIn("tail", ho.redact("-----BEGIN PGP MESSAGE-----\nx\n-----END PGP MESSAGE----- tail"))

    def test_url_userinfo_forms(self):
        for url, needle in (("https://:pw1@host.com/x", "pw1"), ("https://tok9@host.com/x", "tok9"),
                            ("https://u:p@x@host.com/x", "p@x"), ("https://u:a/b@host.com/x", "a/b"),
                            ("postgres://user:pa55@db:5432/d?ssl=1", "pa55")):
            out = self.gone("run %s now" % url, needle)
            self.assertIn("host.com" if "host" in url else "db:5432", out)

    def test_assignments(self):
        cases = [("DB_PASS=s3cr3tvalue", "s3cr3t"), ("my_pwd: hunter2", "hunter2"),
                 ("aws_credentials = abc def", "abc def"), ("OAUTH_X: zz9 plural", "zz9"),
                 ('{"api_key": "v4lue"}', "v4lue"), ('{\\"token\\": \\"esc4ped\\"}', "esc4ped"),
                 ('SECRET="line one\nline two" next', "line two"), ("SECRET='a b c' x", "a b c"),
                 ("curl --token abc789 --other", "abc789"), ("--api-key  q1w2e3 run", "q1w2e3"),
                 ("X-Api-Key: k33y", "k33y"), ("Authorization: Zm9vOmJhcg", "Zm9vOmJhcg"),
                 ('PASSWORD="has \\" quote tail"', "tail")]
        for text, needle in cases:
            self.gone(text, needle)

    def test_catch_all_and_its_exemptions(self):
        self.gone("blob Zm9vYmFyMTIzNDU2Nzg5MDEyMzQ1 end", "Zm9vYmFy")
        keep = ["https://github.com/o/r/pull/12345678901234", "/Users/me/projects/some2/long-folder-name",
                "id 123e4567-e89b-12d3-a456-426614174000 ok", "sha " + "0123456789abcdef" * 2,
                "plain-words-without-any-digits-at-all", "src/some/long/dir/name/file2.py"]
        for text in keep:
            self.assertEqual(ho.redact(text), text)

    def test_performance_stays_linear(self):
        inputs = [base64.urlsafe_b64encode(os.urandom(60000)).decode(), "a-" * 20000,
                  "word key abc 123 -- " * 10000, ("ab=" + "x" * 60 + " ") * 3000, "://" * 60000,
                  "-----BEGIN X-----" * 12000, "[[" * 100000, "token \\" * 30000]
        for text in inputs:
            t = time.perf_counter()
            ho.redact(text)
            self.assertLess(time.perf_counter() - t, 0.5, text[:20])

    def test_lone_surrogates_do_not_crash(self):
        self.assertEqual(ho.redact("a\ud800b"), "a?b")
        ho.trim("x\udfff" * 100)


class Robustness(HandoffBase):
    def test_non_directories_in_projects_and_handoffs_are_skipped(self):
        self.transcript("sess-1", [user("hi")])
        (self.home / ".claude" / "projects" / ".DS_Store").write_text("x")
        self.app(records=[self.rec("sess-1")])
        self.assertEqual(self.stats(self.main("handoffs", "--apply")[2])["written"], 1)
        (self.home / ".claude" / "handoffs" / ".DS_Store").write_text("x")
        self.assertEqual(self.main("handoffs")[0], 0)

    def test_permission_error_still_stops(self):
        self.transcript("sess-1", [user("hi")])
        proj = self.home / ".claude" / "projects" / "-w-proj"
        self.app(records=[self.rec("sess-1")])
        proj.chmod(0)
        self.addCleanup(proj.chmod, 0o700)
        code, text, rep, _ = self.main("handoffs")
        self.assertEqual(code, 2)
        self.assertIn("state unclear", text)

    def test_lone_surrogates_in_record_and_transcript(self):
        self.one([self.rec("sess-1", title="bad \ud800 title")],
                 [user("ask \ud83d broken"), assistant(wrap_up("recap \udc00"))])
        (note,) = self.notes()
        Path(note).read_bytes().decode("utf-8")
        self.assertIn("ask", Path(note).read_text())

    def test_one_failing_chat_does_not_stop_the_run(self):
        self.app(records=[self.rec("bad-1"), self.rec("good-1")])
        for sid in ("bad-1", "good-1"):
            self.transcript(sid, [user("hi " + sid)])
        real = ho.read_transcript

        def flaky(path):
            if "bad-1" in path:
                raise ValueError("boom")
            return real(path)
        with mock.patch.object(ho, "read_transcript", flaky):
            code, _, rep, _ = self.main("handoffs", "--apply")
        self.assertEqual((code, self.stats(rep)["failed"], self.stats(rep)["written"]), (0, 1, 1))
        self.assertEqual(len(rep["handoffs"]["written"]), 1)

    def test_report_keeps_notes_written_before_a_stop(self):
        self.app(records=[self.rec("s-1"), self.rec("s-2")])
        for sid in ("s-1", "s-2"):
            self.transcript(sid, [user("hi")])
        real, calls = ho.write_note, []

        def stop_second(*a):
            calls.append(1)
            if len(calls) == 2:
                raise ho.RootUnsafe("changed under us")
            return real(*a)
        with mock.patch.object(ho, "write_note", stop_second):
            code, text, rep, _ = self.main("handoffs", "--apply")
        self.assertEqual(code, 2)
        self.assertEqual(len(rep["handoffs"]["written"]), 1)
        self.assertIn("notes written before the stop: 1", text)

    def test_symlinked_root_is_refused(self):
        self.transcript("sess-1", [user("hi")])
        self.app(records=[self.rec("sess-1")])
        target = Path(self.tmp, "elsewhere")
        target.mkdir()
        os.symlink(str(target), str(self.home / ".claude" / "handoffs"))
        for argv in (("handoffs", "--apply"), ("handoffs",)):
            code, text, _, _ = self.main(*argv)
            self.assertEqual(code, 2)
            self.assertIn("symlink", text)
        self.assertEqual(os.listdir(str(target)), [])

    def test_symlinked_project_folder_fails_only_that_chat(self):
        self.app(records=[self.rec("s-1", originCwd="/w/linked"), self.rec("s-2", originCwd="/w/real")])
        for sid in ("s-1", "s-2"):
            self.transcript(sid, [user("hi")])
        target = Path(self.tmp, "elsewhere")
        target.mkdir()
        root = self.home / ".claude" / "handoffs"
        root.mkdir(mode=0o700)
        os.symlink(str(target), str(root / "linked"))
        code, _, rep, _ = self.main("handoffs", "--apply")
        self.assertEqual((code, self.stats(rep)["failed"], self.stats(rep)["written"]), (0, 1, 1))
        self.assertEqual(os.listdir(str(target)), [])

    def test_symlinked_dot_claude_is_fine(self):
        real = Path(self.tmp, "real-claude")
        self.home.joinpath(".claude").rename(real)
        os.symlink(str(real), str(self.home / ".claude"))
        self.transcript("sess-1", [user("hi")])
        self.app(records=[self.rec("sess-1")])
        self.assertEqual(self.stats(self.main("handoffs", "--apply")[2])["written"], 1)


class ReviewRound2(unittest.TestCase):
    def test_branches_and_folders_stay_readable(self):
        for b in ("feat/das-1256-local-cleanup-u2", "claude/cloud-environment-setup-b24993"):
            self.assertEqual(ho.one_line(b, name=True), b)
        self.assertEqual(ho.project_of("/x/some-long-project-name-number-2026/.claude/worktrees/a"),
                         "some-long-project-name-number-2026")
        self.assertNotIn("abcd1234", ho.one_line("x/ghp_abcd1234", name=True))

    def test_everyday_credentials(self):
        for t in ("contrase\u00f1a: Xq9Zk", "clave: Xq9Zk", "**Password**: Xq9Zk",
                  "**Password:** Xq9Zk", "`API_KEY`: `Xq9Zk`", "curl -u user:Xq9Zk https://a.co",
                  "doppler secrets set API_TOKEN Xq9Zk --project p", "password:\nXq9Zk",
                  '"password":\n  "Xq9Zk"', "https://hooks.slack.com/services/T0/B0/Xq9Zk",
                  "my password is Xq9Zk", "la contrase\u00f1a es Xq9Zk", "ntn_Xq9Zk"):
            self.assertNotIn("Xq9Zk", ho.redact(t), t)
        self.assertNotIn("a1" * 32, ho.redact("a1" * 32))
        sha = "41529dd8af8370c12a88aa21761f28979af3305a"
        self.assertEqual(ho.redact(sha), sha)


if __name__ == "__main__":
    unittest.main()
