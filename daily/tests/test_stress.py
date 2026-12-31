"""Disruption diagnostics must never turn missing data into a tradable price."""

import json
import unittest
from datetime import date
from decimal import Decimal as D

from audit.sources import REFERENCE, digest
from audit.stress import PLAN, august, compare, pair, summarize


class StressSessionTests(unittest.TestCase):
    def setUp(self):
        self.prior = date(2015, 8, 21)
        self.day = date(2015, 8, 24)
        self.series = {
            self.prior: (D(101), D(102), D(99), D(100), 200),
            self.day: (D(98), D(103), D(93), D(95), 100),
        }

    def test_denominators(self):
        row = pair(self.series, self.prior, self.day, set())
        self.assertEqual(row["open_pct"], -2)
        self.assertEqual(row["low_pct"], -7)
        self.assertEqual(row["close_pct"], -5)
        self.assertEqual(row["range_pct"], D(1000) / 95)
        self.assertTrue(row["gap_le_minus_2"])
        self.assertTrue(row["low_le_minus_7"])

    def test_avoid_substituting_an_earlier_close(self):
        prior = date(2015, 8, 20)
        self.assertEqual(pair(self.series, prior, self.day, set()), {"missing_bars": [str(prior)]})
        self.assertEqual(
            pair({}, self.prior, self.day, set())["missing_bars"], ["2015-08-21", "2015-08-24"]
        )

    def test_ex_date(self):
        self.assertIn("incomparable", pair(self.series, self.prior, self.day, {self.day}))
        self.assertIn("open_pct", pair(self.series, self.prior, self.day, {self.prior}))

    def test_rounding_edges(self):
        for value, printed, status in (
            ("-5.225", "-5.23", True),
            ("-5.2351", "-5.23", False),
            ("8.04999", "8.0", True),
            ("300.001", "300", False),
        ):
            self.assertEqual(compare(D(value), printed)["agrees_at_display_precision"], status)

    def test_mismatch_and_old_rule(self):
        both = {"spy": {"open_pct": D(0), "gap_le_minus_2": False, "low_le_minus_7": True}}
        rows = {
            "2010-05-06": {"symbols": both, "type": "broken_trades"},
            "2015-08-24": {"symbols": both, "type": "delayed_opens_and_luld"},
        }
        summary = summarize(rows)
        self.assertEqual(summary["usable_pairs"], 2)
        self.assertEqual(list(summary["mwcb_comparison"]), ["2015-08-24"])
        result = summary["mwcb_comparison"]["2015-08-24"]
        self.assertFalse(result["mwcb_1_reported"])
        self.assertTrue(result["spy_daily_low_le_minus_7"])

    def test_incomplete_control_is_not_a_shorter_average(self):
        with self.assertRaisesRegex(ValueError, "incomplete control"):
            august(
                json.loads(PLAN.read_bytes())["august_2015"],
                list(self.series),
                {"spy": self.series},
                {},
            )

    def test_report_and_spec(self):
        plan = json.loads(PLAN.read_bytes())
        report = json.loads(REFERENCE.read_bytes())["checks"]["stress_sessions"]
        self.assertEqual(digest(PLAN), report["spec_sha256"])
        self.assertEqual(len(plan["symbols"]) * len(plan["sessions"]), report["symbol_days"])
        self.assertEqual(set(plan["sessions"]), set(report["events"]))
        self.assertEqual(report["usable_pairs"], 20)
        self.assertEqual(len(report["mwcb_comparison"]), 6)
        self.assertEqual(report["august_2015"]["nyse_listed_sp500_counts"]["at_or_after_0945"], 54)
        agree = {
            k for k, v in report["august_2015"]["spy"].items() if v["agrees_at_display_precision"]
        }
        self.assertEqual(agree, {"spy_primary_open_pct", "spy_close_pct"})
