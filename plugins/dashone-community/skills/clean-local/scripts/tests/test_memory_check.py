import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_local_cleanup import Base, tree_hash  # noqa: E402


class MemoryBase(Base):
    def mem(self, profile, project, files):
        d = self.home / profile / "projects" / project / "memory"
        d.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (d / name).write_text(text)
        return d

    def check(self, *argv):
        code, text, rep, path = self.main("memory", *argv)
        self.assertEqual(code, 0)
        return text, rep["memory"], rep


def note(name, body, desc="d"):
    return "---\nname: %s\ndescription: %s\n---\n%s\n" % (name, desc, body)


class MemoryCheck(MemoryBase):
    def test_clean_folder_has_no_findings(self):
        self.mem(".claude", "-a", {
            "MEMORY.md": "- [One](one.md) - hook\n- [Two](two.md) - hook\n",
            "one.md": note("one", "alpha see [[two]]"), "two.md": note("two", "beta")})
        text, mem, _ = self.check()
        self.assertEqual(mem["findings"], 0)
        self.assertIn("No findings", text)

    def test_exact_duplicates_across_projects_of_one_profile(self):
        self.mem(".claude", "-a", {"MEMORY.md": "- [A](a.md)\n", "a.md": note("a", "same body")})
        self.mem(".claude", "-b", {"MEMORY.md": "- [B](b.md)\n", "b.md": note("b", "same body  ")})
        self.mem(".claude", "-c", {"MEMORY.md": "- [C](c.md)\n", "c.md": note("c", "other")})
        _, mem, _ = self.check()
        (prof,) = mem["profiles"]
        (group,) = prof["duplicates"]
        self.assertEqual(sorted(os.path.basename(p) for p in group), ["a.md", "b.md"])

    def test_never_across_profiles(self):
        self.mem(".claude", "-a", {"MEMORY.md": "- [A](a.md)\n", "a.md": note("a", "same body")})
        self.mem(".claude-work", "-a", {"MEMORY.md": "- [A](a.md)\n", "a.md": note("a", "same body")})
        _, mem, _ = self.check()
        self.assertEqual(len(mem["profiles"]), 2)
        self.assertTrue(all(p["duplicates"] == [] for p in mem["profiles"]))
        self.assertEqual(mem["findings"], 0)

    def test_shared_symlinked_folder_is_not_a_duplicate(self):
        d = self.mem(".claude", "-a", {"MEMORY.md": "- [A](a.md)\n", "a.md": note("a", "body")})
        other = self.home / ".claude" / "projects" / "-b"
        other.mkdir()
        os.symlink(str(d), str(other / "memory"))
        _, mem, _ = self.check()
        self.assertEqual(mem["profiles"][0]["duplicates"], [])
        self.assertEqual(len(mem["profiles"][0]["folders"]), 2)

    def test_unresolved_links_use_frontmatter_name_or_stem(self):
        self.mem(".claude", "-a", {
            "MEMORY.md": "- [x](x.md)\n- [y](y_file.md)\n",
            "x.md": note("by-name", "see [[by-name]] [[y_file]] [[ghost]] [[other|alias]]"),
            "y_file.md": note("why", "see [[why]] [[x]]")})
        text, mem, _ = self.check()
        links = mem["profiles"][0]["folders"][0]["unresolved_links"]
        self.assertEqual([(i["file"], i["target"]) for i in links],
                         [("x.md", "ghost"), ("x.md", "other")])
        self.assertIn("unresolved", text)
        self.assertNotIn("error", text.lower())

    def test_index_entry_without_file_and_file_not_in_index(self):
        self.mem(".claude", "-a", {
            "MEMORY.md": "- [Gone](gone.md) - x\n- [Web](https://example.com/x.md)\n"
                         "- [Kept](kept.md#top) - x\n- [Enc](my%20note.md)\n",
            "kept.md": note("kept", "k"), "my note.md": note("mn", "m"),
            "orphan.md": note("orphan", "o")})
        _, mem, _ = self.check()
        f = mem["profiles"][0]["folders"][0]
        self.assertEqual(f["index_dead_entries"], ["gone.md"])
        self.assertEqual(f["not_in_index"], ["orphan.md"])

    def test_missing_index(self):
        self.mem(".claude", "-a", {"one.md": note("one", "x")})
        self.mem(".claude", "-empty", {})
        text, mem, _ = self.check()
        folders = mem["profiles"][0]["folders"]
        self.assertEqual(len(folders), 1)
        self.assertTrue(folders[0]["index_missing"])
        self.assertIn("index missing: 1", text)

    def test_writes_nothing_and_output_is_short(self):
        for n in range(60):
            self.mem(".claude", "-p%d" % n, {
                "MEMORY.md": "- [G](g.md)\n", "a.md": note("a%d" % n, "same [[ghost%d]]" % n),
                "b.md": note("b", "same")})
        before = tree_hash(str(self.home / ".claude" / "projects"))
        text, mem, _ = self.check()
        self.assertLessEqual(len(text.splitlines()), 40)
        self.assertEqual(tree_hash(str(self.home / ".claude" / "projects")), before)
        self.assertGreater(mem["findings"], 100)

    def test_no_memory_at_all(self):
        text, mem, _ = self.check()
        self.assertEqual(mem["findings"], 0)

    def test_links_in_code_and_invalid_names_are_ignored(self):
        self.mem(".claude", "-a", {
            "MEMORY.md": "- [A](a.md)\n",
            "a.md": note("a", "```\n[[in-fence]]\n```\nuse `[[inline]]` and [[ -lead]] [[-dash]] [[bad/name]] "
                              "[[bad$]] [[real-ghost]]")})
        _, mem, _ = self.check()
        links = mem["profiles"][0]["folders"][0]["unresolved_links"]
        self.assertEqual([i["target"] for i in links], ["real-ghost"])

    def test_index_forms_double_brackets_and_angle_links(self):
        self.mem(".claude", "-a", {
            "MEMORY.md": "- [[one]] hook\n- [My note](<my note.md>)\n- [[ghost-entry]]\n"
                         "- [x](<gone file.md>)\n",
            "one.md": note("one", "x"), "my note.md": note("mn", "y"), "orphan.md": note("o", "z")})
        _, mem, _ = self.check()
        f = mem["profiles"][0]["folders"][0]
        self.assertEqual(sorted(f["index_dead_entries"]), ["[[ghost-entry]]", "gone file.md"])
        self.assertEqual(f["not_in_index"], ["orphan.md"])
        self.assertEqual(f["unresolved_links"], [])

    def test_link_targets_are_redacted_in_stdout_and_report(self):
        tok = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0"
        self.mem(".claude", "-a", {
            "MEMORY.md": "- [x](%s.md)\n- [[%s-idx]]\n" % (tok, tok),
            "a.md": note("a", "see [[%s]]" % tok)})
        text, mem, rep = self.check()
        blob = text + str(rep)
        self.assertNotIn("A1b2C3d4", blob)
        self.assertIn("[redacted]", str(rep))

    def test_stray_files_in_projects_are_skipped(self):
        self.mem(".claude", "-a", {"MEMORY.md": "- [A](a.md)\n", "a.md": note("a", "x")})
        (self.home / ".claude" / "projects" / ".DS_Store").write_text("x")
        self.assertEqual(self.check()[1]["findings"], 0)


if __name__ == "__main__":
    unittest.main()
