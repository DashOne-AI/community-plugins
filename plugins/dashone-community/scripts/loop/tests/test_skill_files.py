"""loop-from-plan stays small and its links resolve.

SKILL.md is injected whole on every invocation and again after a compaction, so its size is
context every run pays more than once. The detail lives in references/, read when needed.
"""
import re
import subprocess
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[3]
SKILL = PLUGIN / "skills" / "loop-from-plan"
LANES = PLUGIN / "references" / "lanes.md"
MAX_BYTES = 13000
LINK = re.compile(r"\]\(([^)\s]+)\)")


def slug(heading):
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def anchors(path):
    text = path.read_text(encoding="utf-8")
    return {slug(h) for h in re.findall(r"^#+ (.+)$", text, re.M)}


class SkillFiles(unittest.TestCase):
    def files(self):
        return [SKILL / "SKILL.md"] + sorted((SKILL / "references").glob("*.md"))

    def test_entry_point_is_small(self):
        size = (SKILL / "SKILL.md").stat().st_size
        self.assertLessEqual(size, MAX_BYTES, "move detail to references/ instead")

    def test_links_resolve(self):
        for source in self.files():
            for target in LINK.findall(source.read_text(encoding="utf-8")):
                if "://" in target:
                    continue
                name, _, anchor = target.partition("#")
                path = (source.parent / name).resolve() if name else source
                with self.subTest(source=source.name, target=target):
                    self.assertTrue(path.is_file())
                    if anchor:
                        self.assertIn(anchor, anchors(path))

    def test_every_reference_is_listed(self):
        entry = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        for path in self.files()[1:]:
            self.assertIn("(references/%s)" % path.name, entry)

    def test_section_command_prints_one_section(self):
        entry = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        program = re.search(r"awk -v h=\"## <Heading>\" '([^']+)'", entry).group(1)
        out = subprocess.run(["awk", "-v", "h=## Gates", program, str(LANES)],
                             stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout
        self.assertTrue(out.startswith("## Gates\n"))
        self.assertEqual(len(re.findall(r"^## ", out, re.M)), 1)
        self.assertGreater(len(out), 100)


if __name__ == "__main__":
    unittest.main()
