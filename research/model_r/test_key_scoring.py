"""Behavioral tests for the MODEL-R key label parser and key scoring rules."""

from __future__ import annotations

import unittest

from key_scoring import (
    KeyLabel,
    parse_key_label,
    score_key_estimate,
    summarize_key_scores,
)

C_MAJOR = KeyLabel(0, "major")
C_MINOR = KeyLabel(0, "minor")
G_MAJOR = KeyLabel(7, "major")
F_MAJOR = KeyLabel(5, "major")
A_MINOR = KeyLabel(9, "minor")
E_FLAT_MAJOR = KeyLabel(3, "major")
D_MAJOR = KeyLabel(2, "major")


class ParseKeyLabelTests(unittest.TestCase):
    def test_parse_key_label_reads_flats(self) -> None:
        self.assertEqual(parse_key_label("Eb minor"), KeyLabel(3, "minor"))

    def test_parse_key_label_reads_sharps(self) -> None:
        self.assertEqual(parse_key_label("F# major\n"), KeyLabel(6, "major"))

    def test_parse_key_label_ignores_case(self) -> None:
        self.assertEqual(parse_key_label("bb Major"), KeyLabel(10, "major"))

    def test_parse_key_label_rejects_unknown_tonic(self) -> None:
        with self.assertRaises(ValueError):
            parse_key_label("H minor")

    def test_parse_key_label_rejects_extra_words(self) -> None:
        with self.assertRaises(ValueError):
            parse_key_label("C minor / Eb major")


class ScoreKeyEstimateTests(unittest.TestCase):
    def test_score_exact_match_is_full(self) -> None:
        self.assertEqual(score_key_estimate(C_MAJOR, C_MAJOR), 1.0)

    def test_score_ascending_fifth_is_half(self) -> None:
        self.assertEqual(score_key_estimate(C_MAJOR, G_MAJOR), 0.5)

    def test_score_descending_fifth_needs_flag(self) -> None:
        self.assertEqual(score_key_estimate(C_MAJOR, F_MAJOR), 0.0)
        self.assertEqual(score_key_estimate(C_MAJOR, F_MAJOR, allow_descending_fifths=True), 0.5)

    def test_score_relative_minor_is_partial(self) -> None:
        self.assertEqual(score_key_estimate(C_MAJOR, A_MINOR), 0.3)

    def test_score_relative_major_is_partial(self) -> None:
        self.assertEqual(score_key_estimate(C_MINOR, E_FLAT_MAJOR), 0.3)

    def test_score_parallel_mode_is_small(self) -> None:
        self.assertEqual(score_key_estimate(C_MAJOR, C_MINOR), 0.2)

    def test_score_unrelated_key_is_zero(self) -> None:
        self.assertEqual(score_key_estimate(C_MAJOR, D_MAJOR), 0.0)

    def test_score_missing_estimate_is_zero(self) -> None:
        self.assertEqual(score_key_estimate(C_MAJOR, None), 0.0)


class SummarizeKeyScoresTests(unittest.TestCase):
    def test_summary_reports_accuracy_and_weights(self) -> None:
        pairs = [(C_MAJOR, C_MAJOR), (C_MAJOR, F_MAJOR), (C_MAJOR, A_MINOR), (C_MAJOR, None)]
        summary = summarize_key_scores(pairs)
        self.assertEqual(summary["tracks"], 4)
        self.assertAlmostEqual(summary["accuracy_percent"], 25.0)
        self.assertAlmostEqual(summary["weighted_ascending_fifths"], 32.5)
        self.assertAlmostEqual(summary["weighted_both_fifths"], 45.0)

    def test_summary_of_nothing_is_zero(self) -> None:
        summary = summarize_key_scores([])
        self.assertEqual(summary["tracks"], 0)
        self.assertEqual(summary["accuracy_percent"], 0.0)


if __name__ == "__main__":
    unittest.main()
