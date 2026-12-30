"""No external documents needed. Test loss syntax, horizons, order and fail-closed checks."""

import json
from unittest import TestCase

from audit import benchmark_reports as b
from audit import sources


class FundReports(TestCase):
    def test_loss_sign_and_precision(self):
        row = "−2.00% (3.01)% (4.02 %) 1.99% -3.64 %"
        self.assertEqual(b.rates(row, 5), [-200, -301, -402, 199, -364])
        for bad in ("(2.33%", "2.33%)", "2.5%", "2.50%", "--1.23% 2.12%"):
            with self.assertRaises(ValueError):
                b.rates(bad, 2)

    def test_calendar_supplements_and_lifetime_are_excluded(self):
        self.assertEqual(b.comparison("12/31/04", 2004, "QQQ"), {})
        s = (
            "From Inception to 09/30/2011 Cumulative Total Return 1 Year 5 Year Since Inception "
            "Return Based on NAV (1.00%) 11.00% 14.00% Return based on Close Price ... "
            "Annualized Total Return 1 Year 5 Year Since Inception Return Based on NAV "
            "(1.00%) 2.11% 1.99% Return based on Close Price ..."
        )
        self.assertEqual(b.comparison(s, 2011, "QQQ"), {1: (-100, -100), 5: (1100, 211)})
        for bad in ("12/31/2011", "09/30/2010"):
            with self.assertRaisesRegex(ValueError, "date"):
                b.comparison(s.replace("09/30/2011", bad), 2011, "QQQ")
        with self.assertRaisesRegex(ValueError, "headers"):
            b.comparison(s.replace("Since Inception", "10 Year"), 2011, "QQQ")

    def test_rounding_checks_joint_intersection_in_cumulative_units(self):
        self.assertTrue(b.rounding([1000, 1000], (2100, 1000))["joint_overlap"])
        self.assertTrue(b.rounding([0], (1, 1))["joint_overlap"])  # closed intervals touch
        c = b.rounding([0, 0], (-1, 1))
        self.assertTrue(c["cumulative_overlap"])
        self.assertTrue(c["annualized_overlap"])
        self.assertFalse(c["joint_overlap"])
        self.assertAlmostEqual(c["gap_bp"], 1.500025)
        self.assertEqual(b.rounding([2687], (2678, 2678))["gap_bp"], 8.0)

    def test_first_recovery_and_scale(self):
        r = b.summarize([-5000, 10000, 0, 5000], 2001)
        self.assertEqual(r["peak_trough_recovery"], [2000, 2001, 2002])
        self.assertEqual(r["endpoint_drawdown_pct"], -50)
        self.assertEqual(r["total_pct_lower_mid_upper"][1], 50)
        self.assertEqual(r["years_ge_50_pct"], 2)
        self.assertEqual(r["years_ge_100_pct"], 1)
        self.assertEqual(b.summarize([500, 300], 1995)["peak_trough_recovery"], None)
        self.assertEqual(
            b.summarize([500, 300, -1000], 1995)["peak_trough_recovery"], [1996, 1997, None]
        )
        with self.assertRaisesRegex(ValueError, "invalid"):
            b.summarize([-10000], 2000)

    def test_only_checks_wholly_in_window_apply(self):
        notes = {(2005, 5): ("2005-5y", {"joint_overlap": False})}
        years = dict.fromkeys(range(2000, 2010), 0)
        self.assertIn("withheld_due_to", b.screen(years, notes, 2001, 2005))
        self.assertNotIn("withheld_due_to", b.screen(years, notes, 2002, 2006))

    def test_no_spurious_performance_from_disagreement(self):
        r = json.loads(sources.REFERENCE.read_bytes())["checks"]["published_benchmarks"]
        self.assertEqual(r["plan_sha256"], sources.digest(b.PLAN))
        self.assertEqual(
            r["SPY"]["amendments_report_year_old_new_bp"], [["2004A", 2001, 2660, -2660]]
        )
        self.assertFalse(r["SPY"]["comparison_tables"]["2010-10y"]["joint_overlap"])
        self.assertTrue(r["SPY"]["comparison_tables"]["2011-10y"]["joint_overlap"])
        self.assertEqual(r["QQQ"]["comparison_tables"]["2007-1y"]["gap_bp"], 8.0)
        for ticker, ratio in (("SPY", 1.0101 / 0.734), ("QQQ", 1.0778 / 0.3268)):
            f = r[ticker]
            self.assertAlmostEqual(f["replacement_ratio_lower_mid_upper"][1], ratio)
            self.assertEqual(len(f["annual_financial_highlights_bp"]), 11)
            self.assertTrue(all(set(t) == {"withheld_due_to"} for t in f["windows"].values()))
