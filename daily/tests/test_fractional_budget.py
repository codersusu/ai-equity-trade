import json
from fractions import Fraction as F
from itertools import combinations
from unittest import TestCase

from audit import fractional_budget as f
from audit.sources import digest


class GridTests(TestCase):
    def test_exact_reserve(self):
        full = F("102") * F("1.0005")
        for dec in (0, 3, 9):
            self.assertEqual(f.slot(F(100), full, dec, 0), (10**dec, F(100), full, F(".05")))
            self.assertEqual(f.slot(F(100), full - F(1, 10**18), dec, 0)[0], 10**dec - 1)

    def test_fraction_minimum_on_mark(self):
        self.assertEqual(f.slot(F(10), F("1.02"), 3, 0)[0], 0)
        self.assertEqual(f.slot(F(10), F("1.021"), 3, 0)[0], 100)
        self.assertEqual(f.slot(F(25000), F("33.33"), 3, 0)[0], 1)
        self.assertEqual(f.slot(F(35000), F("33.33"), 3, 0)[0], 0)

    def test_cents_floor(self):
        units, mark, reserve, cost = f.slot(F("100.01"), F("103.1"), 3, 100)
        self.assertEqual(units, 1000)
        self.assertEqual(reserve, F("102.01") * F("1.0105"))
        self.assertEqual(cost, mark * F(".0105"))

    def test_invalid_inputs(self):
        for args in [
            (F(0), F(1), 0, 0),
            (F(10), F(0), 1, 0),
            (F(10), F(1), -1, 0),
            (F(10), F(1), 3, -1),
            (F(10), F(1), 10, 0),
            (10.1, F(1), 1, 0),
        ]:
            with self.assertRaises(ValueError):
                f.slot(*args)

    def test_zero_equity(self):
        s, _, _ = f.amounts([F(50)] * 30, 1000, 0, 0)
        self.assertEqual(s["slots_with_units"], 0)
        self.assertIsNone(s["cost_bp_marked_units"])
        self.assertIsNone(s["effective_names"])

    def test_whole_control_must_match(self):
        with self.assertRaisesRegex(ValueError, "control mismatch"):
            f.scenario([F(10)] * 30, 1000, {"slots_with_units": 0})


class BoundsTests(TestCase):
    def test_enumerate_small_example_with_ties(self):
        old = [F(1), F(1), F(0), F(3), F(1)]
        new = [F(2), F(1), F(3), F(4), F(2)]
        lo, hi = f.bounds(old, tuple(new), 13)
        for k in range(6):
            amounts = [
                sum((new if i in s else old)[i] for i in range(5)) * 100 / 13
                for s in combinations(range(5), k)
            ]
            self.assertEqual((lo[k], hi[k]), (min(amounts), max(amounts)))

    def test_unreachable_and_exact_targets(self):
        s, curve = f.coverage([F(0)] * 30, [F(3)] * 30, 100)
        self.assertEqual(s["possible_90"], 30)
        self.assertEqual(s["guaranteed_90"], 30)
        self.assertIsNone(s["possible_95"])
        self.assertEqual(curve[30], ["90.000000"] * 2)
        s, _ = f.coverage([F(3)] * 30, [F(33, 10)] * 30, 100)
        self.assertEqual(s["guaranteed_90"], 0)
        self.assertEqual(s["guaranteed_95"], 17)

    def test_no_percentage_rounding_before_threshold(self):
        s, _ = f.coverage([F(0)] * 30, [F("2.999999999")] * 30, 100)
        self.assertIsNone(s["possible_90"])

    def test_incomplete_or_expensive(self):
        with self.assertRaises(ValueError):
            f.bounds((1,), (), 2)
        with self.assertRaises(ValueError):
            f.bounds((0,), (3,), 2)
        with self.assertRaises(ValueError):
            f.coverage([F(1)] * 30, [F(0)] * 30, 100)

    def test_persisted_inputs_and_extrema(self):
        report = json.loads(f.REPORT.read_bytes())
        self.assertEqual(report["cases_including_controls"], 132)
        self.assertEqual(digest(f.PLAN), report["plan_sha256"])
        self.assertEqual(digest(f.b.REPORT), report["control_sha256"])
        self.assertEqual(
            report["input_sha256"], json.loads(f.b.REPORT.read_bytes())["input_sha256"]
        )
        for cap, stats in report["by_capital"].items():
            self.assertEqual(len(stats["cases"]), 11)
            for rec in stats["cases"].values():
                self.assertEqual(rec["measures"]["unfilled"]["possible_95"], 30)
                for case, seq in rec["bounds_by_count_0_to_30_pct"].items():
                    self.assertEqual(len(seq), 31)
                    base = (
                        rec["measures"]["whole"]["notional_pct"]
                        if case == "whole_fallback"
                        else "0.000000"
                    )
                    self.assertEqual(seq[0], [base] * 2)
                    self.assertEqual(seq[-1], [rec["measures"]["thousandth"]["notional_pct"]] * 2)
                    if cap == "1000":
                        self.assertEqual(rec["measures"][case]["guaranteed_95"], 30)
