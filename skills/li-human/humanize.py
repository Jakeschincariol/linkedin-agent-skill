#!/usr/bin/env python3
"""
humanize.py - strip the machine fingerprint out of a draft.

Three passes, in this order:

  1. INVISIBLE   delete or normalise the characters a human keyboard never
                 produces: zero-width joiners, word joiners, soft hyphens,
                 BOMs, Unicode tag characters, non-breaking and narrow spaces.
                 These survive copy-paste and are the most mechanical tell in
                 any generated text. Emoji that are built from these
                 characters (family emoji, subdivision flags) are left whole.
  2. TYPOGRAPHIC em dash -> comma, en dash -> hyphen, curly quotes -> straight,
                 ellipsis -> three dots, bullet -> hyphen.
  3. LEXICAL     replace the slop lexicon in slop.json with plain words,
                 preserving capitalisation and leaving URLs untouched.
                 Capitalised words mid-sentence are treated as names and left
                 alone, entries can carry not_before / not_after guards for
                 senses that are not slop ("vital signs", "foster care"), and
                 entries marked "mode": "flag" are reported, never replaced.
                 "standalone": true entries are cut only where they open a
                 sentence, and reported anywhere else.

Structural tells (rule-of-three, "not just X, it's Y", hashtag walls) are
REPORTED, never auto-rewritten - rewriting a sentence's shape needs judgement,
so that is the model's job, not a regex's.

Usage
  python3 humanize.py draft.txt
  python3 humanize.py draft.txt --report
  pbpaste | python3 humanize.py - --report
  python3 humanize.py draft.txt --json
  python3 humanize.py draft.txt -o clean.txt
"""

import argparse
import json
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
LEX = os.path.join(HERE, "slop.json")

URL_RE = re.compile(r"https?://\S+|www\.\S+|\S+@\S+\.\S+")

# Emoji sequences that are made of invisible characters on purpose. A family
# emoji is several emoji glued with U+200D; the Scotland, England and Wales
# flags are U+1F3F4 followed by tag characters. Deleting those characters
# breaks the emoji apart, so these sequences are set aside before pass 1.
_EMOJI = r"[©®‼-㊙\U0001F000-\U0001FAFF](?:️|[\U0001F3FB-\U0001F3FF])*"
EMOJI_SEQ_RE = re.compile(
    r"\U0001F3F4[\U000E0020-\U000E007E]+\U000E007F"
    r"|" + _EMOJI + r"(?:‍" + _EMOJI + r")+"
)

# A sentence ends at . ! or ? followed by whitespace (so "$4.2M" is one
# sentence, not two), or at a line break.
SENT_SPLIT_RE = re.compile(r"(?<=[.!?])[\"')\]]*\s+|\n+")

# True when the text before a position ends where a new sentence starts: the
# start of the text or a line (bullets and numbered items included), or after
# . ! or ? and whitespace, with an optional opening quote or bracket.
SENT_START_RE = re.compile(
    r"(?:\A|[.!?][\"')\]]*\s+|\n)[ \t]*(?:[-*>]\s+|\d+[.)]\s+)?[\"'(\[]?\Z")

DELETE = "\x01"                         # marks where an empty replacement went
MODIFIERS = r"(?:\b(?:more|most)\s+)?"  # "More importantly," goes with "importantly"


def load_lexicon(path=LEX):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _cp(spec):
    """'U+200B' -> '\\u200b';  'U+E0000-U+E007F' -> (start, end)."""
    if "-" in spec:
        a, b = spec.split("-")
        return (int(a[2:], 16), int(b[2:], 16))
    return int(spec[2:], 16)


def split_sentences(text):
    """Sentences of more than two words."""
    return [s.strip() for s in SENT_SPLIT_RE.split(text) if s and len(s.split()) > 2]


def protect(text):
    """Swap URLs and emoji sequences for placeholders so no pass touches them."""
    found = []

    def stash(m):
        found.append(m.group(0))
        return f"\x00K{len(found) - 1}\x00"

    text = URL_RE.sub(stash, text)
    text = EMOJI_SEQ_RE.sub(stash, text)
    return text, found


def restore(text, found):
    return re.sub(r"\x00K(\d+)\x00", lambda m: found[int(m.group(1))], text)


def pass_invisible(text, lex):
    """Delete or space-normalise invisible characters. Returns (text, hits)."""
    hits = []
    for entry in lex["invisible"]:
        cp = _cp(entry["cp"])
        if isinstance(cp, tuple):
            pattern = "[" + re.escape(chr(cp[0])) + "-" + re.escape(chr(cp[1])) + "]"
        else:
            pattern = re.escape(chr(cp))
        n = len(re.findall(pattern, text))
        if n:
            hits.append({"name": entry["cp"] + " " + entry["name"], "count": n,
                         "action": entry["action"]})
            text = re.sub(pattern, "" if entry["action"] == "delete" else " ", text)
    # Any remaining Cf (format) character is invisible by definition.
    stray = [c for c in text if unicodedata.category(c) == "Cf"]
    if stray:
        hits.append({"name": "other invisible format chars", "count": len(stray),
                     "action": "delete"})
        text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return text, hits


def pass_typographic(text, lex):
    hits = []
    for entry in lex["typographic"]:
        ch = entry["from"]
        n = text.count(ch)
        if not n:
            continue
        hits.append({"name": f"{ch} {entry['name']}", "count": n, "to": entry["to"].strip() or "(space)"})
        if ch in ("—", "–"):
            # A dash that opens a line is a list marker or an attribution
            # ("— Jake"): make it a hyphen, and never pull the line upward.
            text = re.sub(r"(?m)^([ \t]*)" + ch + r"[ \t]*", r"\1- ", text)
            # After a full stop the dash adds nothing: "Done. — Jake" -> "Done. Jake"
            text = re.sub(r"([.!?;:])[ \t]*" + ch + r"[ \t]*", r"\1 ", text)
        if ch == "—":
            # " word — word " and "word—word" both collapse to a comma + space.
            text = re.sub(r"[ \t]*—+[ \t]*", ", ", text)
        elif ch == "–":
            text = re.sub(r"(?<=\d)[ \t]*–[ \t]*(?=\d)", "-", text)   # 5–10  -> 5-10
            text = re.sub(r"[ \t]+–[ \t]+", ", ", text)               # used as em dash
            text = text.replace("–", "-")
        else:
            text = text.replace(ch, entry["to"])
    # A comma inserted before existing punctuation, a closing quote or the end
    # of a line reads wrong. Same line only.
    text = re.sub(r",[ \t]*([,.;:!?])", r"\1", text)
    text = re.sub(r",[ \t]*([\"')\]])", r"\1", text)
    text = re.sub(r",[ \t]*(\n|\Z)", r"\1", text)
    return text, hits


def _match_case(src, repl):
    if not repl:
        return repl
    if src.isupper() and len(src) > 1:
        return repl.upper()
    if src[0].isupper():
        return repl[0].upper() + repl[1:]
    return repl


def compile_entry(entry):
    find = entry["find"]
    core = re.sub(r"\\ | ", r"\\s+", re.escape(find))
    if not entry["replace"] and entry.get("mode") != "flag" and find[:1].isalpha():
        core = MODIFIERS + core
    # (?<!\w) / (?!\w) rather than \b, so an entry that ends in "?" can match.
    return re.compile(r"(?<!\w)" + core + r"(?!\w)", re.IGNORECASE)


def entry_allowed(text, m, entry):
    """False where a match is a name or another sense of the word."""
    s = m.group(0)
    if s[0].isupper() and not s.isupper() and not SENT_START_RE.search(text[:m.start()]):
        return False        # capitalised mid-sentence: a name (Arsenal, Beacon Health)
    nb = entry.get("not_before")
    if nb and re.match(r"\s*(?:" + nb + r")", text[m.end():], re.IGNORECASE):
        return False
    na = entry.get("not_after")
    if na and re.search(r"(?:" + na + r")\s*\Z", text[:m.start()], re.IGNORECASE):
        return False
    return True


def lexicon_matches(text, entry, pattern=None):
    pattern = pattern or compile_entry(entry)
    return [m for m in pattern.finditer(text) if entry_allowed(text, m, entry)]


def resolve_deletions(text):
    """Close the gap each empty replacement left, keeping the sentence whole."""
    parts = text.split(DELETE)
    out = parts[0]
    for right in parts[1:]:
        right = right.lstrip(" \t")
        if SENT_START_RE.search(out):
            # The cut phrase opened a sentence.
            right = re.sub(r"^(?:[,;:]|that\b)[ \t]*", "", right)
            if re.match(r"[.!?]", right):
                # The phrase was the whole sentence ("Let that sink in."): drop it.
                right = re.sub(r"^[.!?]+[ \t]*", "", right)
                out = out.rstrip(" \t")
                if right and not right.startswith("\n") and out and not out.endswith("\n"):
                    out += " "
            else:
                right = re.sub(r"^([\"'(\[]?)([a-z])",
                               lambda m: m.group(1) + m.group(2).upper(), right)
            out += right
        else:
            out = out.rstrip(" \t")
            if right.startswith(","):
                if out.endswith(","):      # "It is, notably, the best" -> "It is the best"
                    out = out[:-1]
                right = right[1:].lstrip(" \t")
            if re.match(r"[.!?;:]", right) and out.endswith((",", ";", ":")):
                out = out[:-1]
            joined = (not right or re.match(r"[.!?;:,)\]\n]", right)
                      or out.endswith(("\n", "(", "[")) or not out)
            out += ("" if joined else " ") + right
    out = re.sub(r"(?m)^[ \t]+$", "", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out


def pass_lexical(text, lex):
    """Replace slop words and phrases. Longest first so phrases win.

    Returns (text, hits, review): review lists the "flag" entries that were
    found and left in place for a human to judge.
    """
    hits, review = [], []
    entries = sorted(lex["phrases"] + lex["words"],
                     key=lambda e: len(e["find"]), reverse=True)
    for entry in entries:
        found = lexicon_matches(text, entry)
        if not found:
            continue
        if entry.get("standalone"):
            # Only cut where the phrase opens its own sentence ("Thoughts?" as a
            # closer); inside a sentence ("So what are your thoughts?") a cut
            # would leave a fragment, so hand it back for a rewrite instead.
            inside = [m for m in found if not SENT_START_RE.search(text[:m.start()])]
            found = [m for m in found if SENT_START_RE.search(text[:m.start()])]
            if inside:
                review.append({"find": entry["find"], "count": len(inside),
                               "suggest": "rewrite the sentence", "family": entry["family"]})
            if not found:
                continue
        if entry.get("mode") == "flag":
            review.append({"find": entry["find"], "count": len(found),
                           "suggest": entry["replace"] or "(cut)", "family": entry["family"]})
            continue
        hits.append({"find": entry["find"], "replace": entry["replace"] or "(deleted)",
                     "count": len(found), "family": entry["family"]})
        out, last = [], 0
        for m in found:
            out.append(text[last:m.start()])
            out.append(_match_case(m.group(0), entry["replace"]) if entry["replace"] else DELETE)
            last = m.end()
        out.append(text[last:])
        text = "".join(out)
    text = resolve_deletions(text)
    # An em dash that became a comma, followed by a sentence connective, leaves
    # a splice ("is important, also, it's proof"). Promote it to a full stop.
    text = re.sub(r",[ \t]*(also|so|still|basically|in the end)[ \t]*,[ \t]*",
                  lambda m: ". " + m.group(1)[0].upper() + m.group(1)[1:] + ", ", text)
    return text, hits, review


def scan_structures(text, lex):
    flags = []
    for s in lex["structures"]:
        try:
            pattern = re.compile(s["regex"], re.MULTILINE)
        except re.error:
            continue
        found = pattern.findall(text)
        if found:
            flags.append({"name": s["name"], "count": len(found), "fix": s["fix"]})
    # Sentence-length uniformity is structural too.
    lens = [len(s.split()) for s in split_sentences(text)]
    if len(lens) >= 4:
        mean = sum(lens) / len(lens)
        var = sum((n - mean) ** 2 for n in lens) / len(lens)
        cv = (var ** 0.5) / mean if mean else 0
        if cv < 0.35:
            flags.append({
                "name": f"Uniform sentence length (variation {cv:.2f})",
                "count": len(lens),
                "fix": "Break one sentence in half. Let another run long. Machines write even.",
            })
    return flags


def humanize(text, lex):
    text, kept = protect(text)
    text, inv = pass_invisible(text, lex)
    text, typo = pass_typographic(text, lex)
    text, lexi, review = pass_lexical(text, lex)
    text = restore(text, kept)
    return text.strip() + "\n", {
        "invisible": inv,
        "typographic": typo,
        "lexical": lexi,
        "review": review,
        "structures": scan_structures(text, lex),
    }


def render_report(report, out=sys.stderr):
    def head(title):
        print(f"\n{title}\n" + "-" * len(title), file=out)

    total = sum(h["count"] for h in report["invisible"]) \
        + sum(h["count"] for h in report["typographic"]) \
        + sum(h["count"] for h in report["lexical"])

    head("HUMANIZE REPORT")
    print(f"{total} machine artefacts removed, "
          f"{len(report['review'])} words to check in context, "
          f"{len(report['structures'])} structural tells flagged for rewrite", file=out)

    if report["invisible"]:
        head("1. INVISIBLE CHARACTERS")
        for h in report["invisible"]:
            print(f"  {h['count']:>3}x  {h['name']}  -> {h['action']}", file=out)
    if report["typographic"]:
        head("2. TYPOGRAPHY")
        for h in report["typographic"]:
            print(f"  {h['count']:>3}x  {h['name']}  -> {h['to']}", file=out)
    if report["lexical"]:
        head("3. SLOP LEXICON")
        for h in report["lexical"]:
            print(f"  {h['count']:>3}x  {h['find']}  -> {h['replace']}   [{h['family']}]", file=out)
    if report["review"]:
        head("4. CHECK IN CONTEXT  (left as written - slop in one sense, fine in another)")
        for h in report["review"]:
            print(f"  {h['count']:>3}x  {h['find']}  -> maybe {h['suggest']}   [{h['family']}]", file=out)
    if report["structures"]:
        head("5. STRUCTURAL TELLS  (not auto-fixed - rewrite these yourself)")
        for h in report["structures"]:
            print(f"  {h['count']:>3}x  {h['name']}\n        {h['fix']}", file=out)
    if not any(report.values()):
        head("CLEAN")
        print("  Nothing to strip.", file=out)
    print("", file=out)


def main():
    ap = argparse.ArgumentParser(description="Strip the machine fingerprint out of a draft.")
    ap.add_argument("input", nargs="?", default="-", help="file, or - for stdin")
    ap.add_argument("-o", "--out", help="write cleaned text here instead of stdout")
    ap.add_argument("--report", action="store_true", help="print what changed, to stderr")
    ap.add_argument("--json", action="store_true", help="emit {text, report} as JSON")
    ap.add_argument("--lexicon", default=LEX, help="path to slop.json")
    args = ap.parse_args()

    raw = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8").read()
    lex = load_lexicon(args.lexicon)
    clean, report = humanize(raw, lex)

    if args.json:
        print(json.dumps({"text": clean, "report": report}, indent=2, ensure_ascii=False))
        return
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(clean)
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        sys.stdout.write(clean)
    if args.report:
        render_report(report)


if __name__ == "__main__":
    main()
