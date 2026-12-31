"""A ticker, a registrant and a fund series do not have the same weight."""

import unittest
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

from audit.mark_inputs import Canadian, Mark, cusip
from audit.mark_statistics import (
    by_registrant,
    canadian_comparison,
    combine,
    compare_to_close,
    deviations,
    representatives,
    us_comparison,
)


def make(price, units=1, rate=None):
    return Mark(D(units), D(price) * units, D(rate) if rate else None)


class MarkStatisticsTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2019, 11, 30)
        self.reports = {
            a: SimpleNamespace(cik=c, date=self.day)
            for a, c in zip("abcd", (10, 10, 20, 30), strict=True)
        }
        self.rows = {
            (a, "issue", "CAD"): make(p, rate="1.25")
            for a, p in zip("abcd", (12, 14, 9, 10), strict=True)
        }

    def test_validate_units_keys_and_currencies(self):
        self.assertIsNone(cusip("000000000"))
        self.assertIsNone(cusip("N/A"))
        self.assertEqual(cusip("123456789"), "123456789")
        with self.assertRaises(ValueError):
            make(10, 0)
        with self.assertRaises(ValueError):
            make(-1)
        with self.assertRaises(ValueError):
            make(1, rate=-10)

    def test_one_filing_is_quantity_weighted(self):
        grouped = combine([make(10, 3, "1.25"), make(14, 1, "1.25")])
        self.assertEqual(grouped.price, 11)
        self.assertEqual(grouped.in_local_units, D("13.75"))
        mixed = combine([make(10, 1, "1.3"), make(14, 1, "1.25")])
        self.assertIsNone(mixed.in_local_units)
        with self.assertRaises(ValueError):
            combine([])

    def test_two_medians_not_a_pooled_fund_median(self):
        result = representatives(self.rows, self.reports)["issue", "CAD"]
        self.assertEqual((result["n_ciks"], result["n_reports"]), (3, 4))
        self.assertEqual(result["median"], 10)
        self.assertEqual(result["local_median"], D("12.50"))
        self.assertEqual(result["representative"], "d")
        self.assertEqual(by_registrant([(4, D(1)), (4, D(2))]), {4: D("1.5")})

    def test_coverage_keeps_no_mark_issues(self):
        base = {key: Canadian(None, make(10, rate="1.25"), key) for key in ["issue", "other"]}
        rows = {**self.rows, ("a", "issue", "USD"): make(11)}
        out, _ = canadian_comparison(rows, base, self.reports)
        self.assertEqual(out["issue_partition"], {"CAD/USD": 1, "no_mark": 1})
        self.assertEqual(out["CAD"]["at_least_three"]["n"], 1)
        self.assertEqual(out["USD"]["all"]["n"], 1)
        self.assertEqual(out["same_security_at_least_three_each"]["n"], 0)
        self.assertEqual(D(out["usd_versus_cad_on_same_security"]["median_signed_bp"]), 1000)

    def test_thresholds_and_whole_share_flip(self):
        self.assertEqual(deviations([])["median_abs_bp"], None)
        out = deviations([(D("100.05"), D(100)), (D("100.25"), D(100)), (D(101), D(100))])
        self.assertEqual(out["abs_over_bp"], {"5": 2, "25": 1, "100": 0})
        r = deviations([(D("33.34"), D("33.33"))])
        self.assertEqual(
            r["one_share_classification_changes"], {"1000": 1, "10000": 0, "100000": 0}
        )
        t = compare_to_close([D("20.01")], D(20))
        self.assertEqual(t["within_one_cent"], 1)
        self.assertEqual(t["within_bp_inclusive"]["5"], 1)

    def test_extreme_selection_is_deterministic(self):
        prices = {(self.day, "aapl"): D(10)}
        marks = {
            (a, "aapl", "USD"): make(px) for a, px in zip("dabc", (12, 8, 11, 10), strict=True)
        }
        out, choices = us_comparison(marks, prices, self.reports)
        self.assertEqual(choices["aapl"], (D(-2000), self.day, "a"))
        self.assertEqual(out["2019-11-30_aapl"]["registrants"]["n"], 3)
