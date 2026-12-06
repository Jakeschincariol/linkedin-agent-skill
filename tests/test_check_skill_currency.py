from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from scripts.check_skill_currency import currency_literals


CHECKER = Path(__file__).resolve().parents[1] / "scripts" / "check_skill_currency.py"


class CurrencyLiteralTests(unittest.TestCase):
    def test_finds_amounts_in_prose_and_fenced_examples(self):
        text = 'Numbers over adjectives. "$4,200" beats "a lot".\n'
        text += '~~~\nA $12,000 proposal writer. It cost $18,000.\n~~~\n'
        self.assertEqual(
            list(currency_literals(text)),
            [(1, "$4,200"), (3, "$12,000"), (3, "$18,000")],
        )

    def test_finds_decimals_without_eating_sentence_punctuation(self):
        self.assertEqual(
            list(currency_literals("It cost $1.50, down from $1,234.56.")),
            [(1, "$1.50"), (1, "$1,234.56")],
        )

    def test_allows_currency_wording_and_argument_placeholders(self):
        text = "USD 4,200 or 18,000 dollars. Use $0, $12, and $ARGUMENTS[4]."
        self.assertEqual(list(currency_literals(text)), [])

    def test_allows_one_escape_but_detects_double_backslashes(self):
        self.assertEqual(
            list(currency_literals(r"Costs \$4,200 or \\$12,000.")),
            [(1, "$12,000")],
        )

    def test_skips_frontmatter_and_preserves_physical_line_numbers(self):
        text = "---\r\ndescription: Save $1,000\r\n---\r\n\r\nSave $1,000.\r\n"
        self.assertEqual(list(currency_literals(text)), [(5, "$1,000")])


class CheckerCliTests(unittest.TestCase):
    def test_pack_passes_the_checker(self):
        result = subprocess.run(
            [sys.executable, str(CHECKER)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reports_unsafe_skill_and_accepts_the_fixed_copy(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / "skills" / "li-post" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            (skill.parent / "hooks.json").write_text('{"example": "$12,000"}', encoding="utf-8")
            command = [sys.executable, str(CHECKER), str(root)]

            skill.write_text("A $4,200 result.\n", encoding="utf-8")
            before = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(before.returncode, 1)
            self.assertIn("skills/li-post/SKILL.md:1: $4,200", before.stderr)

            skill.write_text("A USD 4,200 result.\n", encoding="utf-8")
            after = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(after.returncode, 0)
            self.assertIn("Checked 1 skill files.", after.stdout)

    def test_rejects_a_root_without_skills(self):
        with TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, str(CHECKER), directory],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 2)
        self.assertIn("no skills/*/SKILL.md files found", result.stderr)


if __name__ == "__main__":
    unittest.main()
