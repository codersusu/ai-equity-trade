from decimal import Decimal as D
from fractions import Fraction
from itertools import product
from unittest import TestCase

from audit import weight_path as w


class Distances(TestCase):
    def test_exact_weights(self):
        a = w.weights({"A": D("0.100"), "B": D("0.200")})
        b = w.weights({"A": 300, "B": 600})
        self.assertEqual(a, b)
        self.assertEqual(a["A"], Fraction(1, 3))
        self.assertEqual(w.distance(a, b), 0)
        self.assertEqual(w.change(a, b)["total_variation_pct"], "0.0000")

    def test_invalid_inputs(self):
        for d in ({}, {"A": 0}, {"A": -1, "B": 2}):
            with self.assertRaises(ValueError):
                w.weights(d)
        with self.assertRaises(ValueError):
            w.distance({"A": 1}, {"x": D(".9")})
        with self.assertRaises(ValueError):
            w.year([{"A": 1}] * 4)

    def test_entries_exits_and_changes(self):
        a = w.weights({"X": 50, "Y": 20, "Z": 30})
        b = w.weights({"X": 40, "Y": 40, "F": 20})
        self.assertEqual(
            w.change(a, b),
            {
                "appear": 1,
                "disappear": 1,
                "common": 2,
                "weight_appearing_pct": "20.0000",
                "weight_disappearing_pct": "30.0000",
                "increase_common_pp": "20.0000",
                "decrease_common_pp": "10.0000",
                "total_variation_pct": "40.0000",
            },
        )

    def test_no_names_in_common(self):
        a, b = w.weights({"X": 50}), w.weights({"B": 1})
        r = w.change(a, b)
        self.assertEqual(r["total_variation_pct"], "100.0000")
        self.assertEqual(r["weight_appearing_pct"], "100.0000")
        self.assertEqual(r["common"], 0)

    def test_price_drift_with_unchanged_units(self):
        # One share each throughout. Values move. No entry, exit or change in units.
        r = w.change(w.weights({"A": 1, "B": 1}), w.weights({"A": 2, "B": 1}))
        self.assertEqual(r["total_variation_pct"], "16.6667")
        self.assertEqual(r["appear"] + r["disappear"], 0)

    def test_round_trip_not_seen_at_endpoints(self):
        a, b = w.weights({"A": 1}), w.weights({"B": 1})
        y = w.year([a, b, a, b, a])
        self.assertEqual(y["annual_distance_pct"], "0.0000")
        self.assertEqual(y["semiannual_path_pct"], "0.0000")
        self.assertEqual(y["quarterly_path_pct"], "400.0000")
        self.assertEqual(y["quarterly"]["interim_only"], 1)
        self.assertEqual(y["quarterly"]["both_endpoints_with_gap"], 1)
        self.assertEqual(y["quarterly"]["additional_appearances_vs_endpoints"], 4)

    def test_mixed_trajectories(self):
        options = [w.weights(b) for b in ({"A": 1}, {"B": 1}, {"A": 1, "B": 2})]
        for books in product(options, repeat=5):
            y = w.year(books)
            self.assertLessEqual(D(y["annual_distance_pct"]), D(y["semiannual_path_pct"]))
            self.assertLessEqual(D(y["semiannual_path_pct"]), D(y["quarterly_path_pct"]))
            observed = y["quarterly"]
            self.assertEqual(
                observed["total_appearances"] - observed["total_disappearances"],
                len(books[-1]) - len(books[0]),
            )
            self.assertGreaterEqual(
                observed["additional_appearances_vs_endpoints"],
                observed["interim_only"] + observed["both_endpoints_with_gap"],
            )

    def test_issuer_flags_keep_separate_classes(self):
        a = {"X": {"name": "ME", "lei": None}, "K": {"name": "NAME", "lei": "ABC"}}
        b = {"Z": {"name": "ME", "lei": None}, "B": {"name": "OTHER", "lei": "ABC"}}
        self.assertEqual(w.possible_link(a, b), {"name_pairs": 1, "lei_pairs": 1})
        self.assertEqual(w.possible_link(a, a), {"name_pairs": 0, "lei_pairs": 0})
