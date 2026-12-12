#!/usr/bin/env python3
"""Minimal regression check for humanize.py and detect.py. Run: python3 test_humanize.py"""

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from humanize import humanize, load_lexicon  # noqa: E402
from detect import words  # noqa: E402

LEX = load_lexicon()


def main():
    # Lexicon terms that end in punctuation are matched and removed.
    clean, _ = humanize("We need to ship this. What are your thoughts?\n", LEX)
    assert "thoughts" not in clean.lower(), clean

    # Deleting a connective between commas leaves no ",," behind.
    clean, _ = humanize("Moreover, notably, it works.\n", LEX)
    assert ",," not in clean and clean.startswith("Also, it works."), clean

    # No trailing whitespace is left at the end of a line after a deletion.
    clean, _ = humanize("It shipped. Let that sink in.\nNext line.\n", LEX)
    assert not any(line != line.rstrip() for line in clean.splitlines()), repr(clean)

    # Engagement bait is flagged even when hashtags follow on the same line.
    _, rep = humanize("It shipped on Tuesday.\nAgree? #ai #tech\n", LEX)
    assert any(s["name"] == "Reflex engagement bait" for s in rep["structures"]), rep

    # Accented words count as one word, not two fragments.
    assert words("café naïve résumé don't") == ["café", "naïve", "résumé", "don't"]

    # --json keeps non-ASCII text readable.
    out = subprocess.run([sys.executable, os.path.join(HERE, "detect.py"), "-", "--json"],
                         input="Déjà vu at the café.", capture_output=True, text=True).stdout
    assert "\\u" not in out and json.loads(out)["verdict"], out

    print("ok")


if __name__ == "__main__":
    main()
