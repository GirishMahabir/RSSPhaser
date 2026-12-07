from django.test import SimpleTestCase

from rssphaser.filtering.engine import (
    ListRule,
    MatchResult,
    RuleSet,
    Term,
    match,
    normalize,
    normalized_key,
    term_in,
)


def one_list(include, exclude=(), list_id=1):
    return RuleSet((ListRule(list_id, tuple(include), tuple(exclude)),))


class MatchTests(SimpleTestCase):
    def test_single_term_table(self):
        cases = [
            ("ai", "word", "Email from support", None),
            ("ai", "word", "New AI policy", ("ai", 1)),
            ("data breach", "word", "a data breach.", ("data breach", 1)),
            ("data breach", "word", "metadata breachy", None),
            ("CVE-", "contains", "Patch for cve-2026-1234", ("CVE-", 1)),
            ("STRASSE", "word", "Straße closed", ("STRASSE", 1)),
            ("café", "word", "café opens", ("café", 1)),
            ("ai", "word", "ＡＩ ethics", ("ai", 1)),
        ]
        for display, mode, title, expected in cases:
            with self.subTest(display=display, mode=mode, title=title):
                result = match(one_list([Term.of(display, mode)]), title, "")
                if expected is None:
                    self.assertIsNone(result)
                else:
                    self.assertEqual(result, MatchResult((expected[0],), expected[1], (1,)))

    def test_term_only_in_text_matches(self):
        result = match(one_list([Term.of("exim")]), "Headline", "Details about Exim here")
        self.assertEqual(result, MatchResult(("exim",), 1, (1,)))

    def test_exclude_cancels_only_its_own_list(self):
        a = ListRule(1, (Term.of("exim"),), (Term.of("webinar"),))
        b = ListRule(2, (Term.of("webinar"),), ())
        self.assertEqual(
            match(RuleSet((a, b)), "Exim webinar", ""), MatchResult(("webinar",), 1, (2,))
        )
        self.assertIsNone(match(RuleSet((a,)), "Exim webinar", ""))

    def test_exclude_found_in_text(self):
        rule_set = one_list([Term.of("exim")], [Term.of("webinar")])
        self.assertIsNone(match(rule_set, "Exim", "join our webinar"))

    def test_keep_all(self):
        self.assertEqual(match(RuleSet((), keep_all=True), "x", "y"), MatchResult((), 0, ()))

    def test_empty_rule_set(self):
        self.assertIsNone(match(RuleSet(()), "x", "y"))
        self.assertFalse(RuleSet(()).has_include_terms)
        self.assertTrue(one_list([Term.of("a")]).has_include_terms)
        self.assertFalse(one_list([], [Term.of("a")]).has_include_terms)

    def test_weights_sum(self):
        rule_set = one_list([Term.of("exim", weight=3), Term.of("rce", weight=2)])
        self.assertEqual(match(rule_set, "Exim RCE", ""), MatchResult(("exim", "rce"), 5, (1,)))

    def test_same_term_in_two_lists_counted_once(self):
        a = ListRule(1, (Term.of("Exim", weight=3),), ())
        b = ListRule(2, (Term.of("exim", weight=7),), ())
        self.assertEqual(match(RuleSet((a, b)), "exim", ""), MatchResult(("Exim",), 3, (1, 2)))

    def test_same_needle_different_mode_is_distinct(self):
        rule_set = one_list([Term.of("ai", "word"), Term.of("ai", "contains")])
        self.assertEqual(match(rule_set, "AI", "").score, 2)

    def test_empty_needle_never_matches(self):
        self.assertFalse(term_in(Term.of("  ", "contains"), "anything"))
        self.assertFalse(term_in(Term.of("  ", "word"), "anything"))
        self.assertIsNone(match(one_list([Term.of("")]), "anything", ""))

    def test_normalize(self):
        self.assertEqual(normalize("ＡＩ Straße"), "ai strasse")

    def test_normalized_key_trims_first(self):
        self.assertEqual(normalized_key("  ＡＩ Straße\n"), "ai strasse")
