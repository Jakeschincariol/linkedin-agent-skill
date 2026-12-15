#!/usr/bin/env python3
"""Regression tests for skills/li-human. Run: python3 tests/test_humanizer.py"""

import importlib.util
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "li-human")


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SKILL, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


H = load("humanize")
D = load("detect")
LEX = H.load_lexicon()


def clean(text):
    return H.humanize(text, LEX)[0].rstrip("\n")


class Humanize(unittest.TestCase):
    def check(self, src, want):
        self.assertEqual(clean(src), want)

    # Emoji built from invisible characters stay whole.
    def test_zwj_emoji_kept(self):
        self.check("My family \U0001F468‍\U0001F469‍\U0001F467 came.",
                   "My family \U0001F468‍\U0001F469‍\U0001F467 came.")

    def test_subdivision_flag_kept(self):
        flag = "\U0001F3F4\U000E0067\U000E0062\U000E0073\U000E0063\U000E0074\U000E007F"
        self.check(f"Go {flag} go.", f"Go {flag} go.")

    def test_stray_invisible_still_removed(self):
        self.check("zero​width and joi‍ner", "zerowidth and joiner")

    # Names and other senses are left alone.
    def test_proper_nouns_kept(self):
        self.check("We met the Arsenal fan at Beacon Health.",
                   "We met the Arsenal fan at Beacon Health.")

    def test_sentence_start_still_replaced(self):
        self.check("Leverage your network.", "Use your network.")

    def test_other_senses_kept(self):
        self.check("Financial leverage is risky. She runs foster care. Check vital signs.",
                   "Financial leverage is risky. She runs foster care. Check vital signs.")
        self.check("We leverage AI to foster trust. It is vital.",
                   "We use AI to build trust. It is important.")

    def test_flag_words_reported_not_replaced(self):
        text, report = H.humanize("The landscape photographer's journey.", LEX)
        self.assertEqual(text.strip(), "The landscape photographer's journey.")
        self.assertEqual({r["find"] for r in report["review"]}, {"landscape", "journey"})

    # Deleted words leave a grammatical sentence.
    def test_modifier_deleted_with_word(self):
        self.check("More importantly, we shipped. Most importantly, it worked.",
                   "We shipped. It worked.")

    def test_paired_commas(self):
        self.check("It is, notably, the best.", "It is the best.")

    def test_whole_sentence_phrase_removed(self):
        self.check("We shipped in May. Let that sink in.\nNext time, faster.",
                   "We shipped in May.\nNext time, faster.")

    def test_standalone_phrase_only(self):
        self.check("You're welcome to join us.", "You're welcome to join us.")
        self.check("We picture this as a start.", "We picture this as a start.")
        self.check("Picture this: a quiet office.", "A quiet office.")

    def test_question_phrase_matches(self):
        self.check("We cut it to 20 minutes. What are your thoughts?",
                   "We cut it to 20 minutes.")

    def test_standalone_phrase_inside_sentence_is_flagged(self):
        text, report = H.humanize("So what are your thoughts?", LEX)
        self.assertEqual(text.strip(), "So what are your thoughts?")
        self.assertEqual([r["find"] for r in report["review"]], ["what are your thoughts?"])

    def test_inflections(self):
        self.check("He leveraged the deal and streamlined the team, fostering trust.",
                   "He used the deal and simplified the team, building trust.")

    def test_empower_grammatical(self):
        self.check("We empower teams to ship.", "We help teams to ship.")

    # Typography and cleanup do not reach across lines or into unrelated text.
    def test_line_start_dash(self):
        self.check("Ship it — or don't.\n— Jake, founder",
                   "Ship it, or don't.\n- Jake, founder")

    def test_dash_after_full_stop(self):
        self.check("Done. — Jake", "Done. Jake")

    def test_em_dash_mid_sentence(self):
        self.check("The answer — surprisingly — was no.", "The answer, surprisingly, was no.")

    def test_en_dash_range(self):
        self.check("It took 5–10 days.", "It took 5-10 days.")

    def test_line_starting_with_punctuation(self):
        self.check("We moved to\n.NET 8 last year.", "We moved to\n.NET 8 last year.")

    def test_emoticon_spacing(self):
        self.check("Great quote :) see you", "Great quote :) see you")

    def test_urls_untouched(self):
        self.check("Read https://example.com/leverage-guide today.",
                   "Read https://example.com/leverage-guide today.")


class Detect(unittest.TestCase):
    POST = ("I didn’t expect the client call to go that way. We’d spent three weeks on "
            "the deck and they skipped straight to pricing.\n\nSo I asked what they’d "
            "budgeted. Silence. Then Mark, their CFO, said “honestly, half what you "
            "quoted.”\n\nWe walked. It stung for a week. Two months later they came back "
            "at full price, because the cheaper agency missed the launch.\n\nI’m still not "
            "sure walking was right. But I’d do it again.")

    def score(self, text):
        return D.run(text, LEX)[0]

    def test_curly_quotes_not_penalised(self):
        straight = D.straighten(self.POST)
        a, b = self.score(self.POST), self.score(straight)
        self.assertEqual(a["FINGERPRINT"][0], b["FINGERPRINT"][0])
        self.assertEqual(a["VOICE"][0], b["VOICE"][0])

    def test_emoji_not_counted_as_invisible(self):
        r = self.score("Family \U0001F468‍\U0001F469‍\U0001F467 day out.")
        self.assertEqual(r["FINGERPRINT"][0], 100.0)

    def test_money_is_one_number(self):
        self.assertEqual(len(D.NUMBERS.findall("It cost $4,200 and 15% more.")), 2)

    def test_decimal_does_not_split_sentence(self):
        self.assertEqual(len(D.sentences("Revenue hit $4.2M this year after a slow start.")), 1)

    def test_slop_count_skips_names(self):
        self.assertTrue(self.score("We met the Arsenal fan at the ground on Saturday "
                                   "and talked for an hour about the season, the manager "
                                   "and the new signings coming in.")["SLOP DENSITY"][1]
                        .startswith("0 stock terms"))

    def test_overlapping_terms_count_once(self):
        detail = self.score("We delved into the numbers.")["SLOP DENSITY"][1]
        self.assertTrue(detail.startswith("1 stock terms"), detail)

    def test_curly_structural_tell_found(self):
        self.assertIn("not-just", self.score(self.POST + "\nIt\u2019s not just a tool, it\u2019s a habit.")["VOICE"][1])


if __name__ == "__main__":
    unittest.main(verbosity=1)
