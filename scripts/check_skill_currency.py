"""Find dollar amounts that Claude Code can read as positional arguments."""

import argparse
from collections.abc import Iterator
from pathlib import Path
import re
import sys


CURRENCY = re.compile(
    r"(?P<escape>\\*)"
    r"(?P<amount>\$(?:[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?|[0-9]+\.[0-9]{2}))"
    r"(?![0-9]|[,.][0-9])"
)


def body_start(lines: list[str]) -> int:
    if lines and lines[0] == "---":
        for index, line in enumerate(lines[1:], start=1):
            if line == "---":
                return index + 1
    return 0


def currency_literals(text: str) -> Iterator[tuple[int, str]]:
    lines = text.splitlines()
    start = body_start(lines)
    for number, line in enumerate(lines[start:], start=start + 1):
        for match in CURRENCY.finditer(line):
            # Claude Code escapes a placeholder only after a single backslash.
            if match["escape"] != "\\":
                yield number, match["amount"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "root",
        nargs="?",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository directory containing skills/ (default: this repository)",
    )
    root = parser.parse_args().root
    files = sorted(root.glob("skills/*/SKILL.md"))
    if not files:
        parser.error(f"no skills/*/SKILL.md files found in {root}")

    violations = 0
    for path in files:
        for line, amount in currency_literals(path.read_text(encoding="utf-8-sig")):
            print(
                f"{path.relative_to(root).as_posix()}:{line}: "
                f"{amount} can be substituted as an argument. Use USD {amount[1:]}.",
                file=sys.stderr,
            )
            violations += 1
    if violations:
        return 1

    print(f"Checked {len(files)} skill files. No ambiguous currency found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
