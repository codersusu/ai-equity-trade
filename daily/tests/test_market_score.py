from math import sqrt
from statistics import mean, stdev
from unittest import TestCase

from audit import market_score as m

YEAR = (201101, 201112)


def annual(monthly, rf=0):
    return {d: (r, rf) for d, r in zip(m.src.months(*YEAR), monthly, strict=True)}


class MetricTests(TestCase):
    def test_tail_weight_is_not_rounded_to_a_whole_observation(self):
        # 5% of 25 is 1.25, so the loss is (100 + 50/4) / 1.25.
        self.assertEqual(m.tail_loss_bp([20] * 23 + [-100, -50], 5), 90)
        self.assertEqual(m.tail_loss_bp([1, 1, 1], 1), -1)
        self.assertEqual(m.tail_loss_bp([1, -3], 100), 1)
        self.assertEqual(m.tail_loss_bp([-40] * 10 + [300] * 10, 15), 40)
        for pct in (0, -1, 101):
            with self.assertRaises(ValueError):
                m.tail_loss_bp([1], pct)

    def test_one_year_no_loss_and_empty_denominators(self):
        out = m.score(annual([0] * 12), YEAR)
        for key in ["sharpe", "serial_sensitivity", "sortino", "calmar", "monthly_peak_to_trough"]:
            self.assertIsNone(out[key])
        self.assertEqual(out["cumulative_pct"], 0)
        self.assertEqual(out["negative_years"], 0)
        self.assertEqual(out["below_bill_years"], 0)
        gain = m.score(annual([100] * 12), YEAR)
        self.assertAlmostEqual(gain["compound_annual_pct"], 100 * (1.01**12 - 1))

    def test_initial_peak_equal_recovery_and_bills(self):
        result = m.score(annual([-2000, 2500] + [0] * 10, rf=30), YEAR)
        dd = result["monthly_peak_to_trough"]
        self.assertEqual((dd["peak"], dd["trough"], dd["recovered"]), (201012, 201101, 201102))
        self.assertEqual(dd["loss_pct"], 20)
        self.assertEqual(result["below_bill_years"], 1)
        self.assertEqual(result["negative_years"], 0)
        self.assertEqual(result["calmar"], 0)
        self.assertAlmostEqual(result["bill_compound_annual_pct"], (1.003**12 - 1) * 100)
        partial = m.score(annual([-4000, 4000] + [0] * 10), YEAR)
        self.assertAlmostEqual(partial["compound_annual_pct"], -16)
        self.assertIsNone(partial["monthly_peak_to_trough"]["recovered"])
        self.assertAlmostEqual(partial["calmar"], -0.4)

    def test_downside_uses_all_months_and_same_cash(self):
        returns = [0] + [200] * 11
        result = m.score(annual(returns, rf=100), YEAR)
        self.assertAlmostEqual(result["sortino"], 10)
        self.assertAlmostEqual(result["sharpe"], (mean(returns) - 100) / stdev(returns) * sqrt(12))
        self.assertEqual(result["worst_month_pct"], 0)
        self.assertEqual(result["monthly_es_loss_pct"]["99"], 0)

    def test_serial_adjustment_matches_convolution(self):
        x = [5, 4, 0, -1, 0, 1, -2, -1, -1, 3, 7, 8, 7, -4, -1, 2, -1, 9]
        avg = mean(x)
        moving = [
            sum(x[j] - avg for j in range(len(x)) if i - 11 <= j <= i) for i in range(len(x) + 11)
        ]
        volatility = sqrt(sum(k * k for k in moving) / (len(x) - 1))
        plain, serial = m.sharpe_check(x)
        self.assertAlmostEqual(plain, sqrt(12) * avg / stdev(x))
        self.assertAlmostEqual(serial, 12 * avg / volatility)
        with self.assertRaises(ValueError):
            m.sharpe_check([0] * 11)

    def test_overlapping_months_and_ties_are_explicit(self):
        dates = m.src.months(*m.WINDOWS["common"])
        samples = {name: {d: (-1, 0) for d in dates} for name in m.src.REGIONS}
        samples["Japan"][dates[0]] = (0, 1)
        out = m.joint(samples)
        self.assertEqual(out["all_negative"], 12)
        self.assertEqual(list(out["negative_markets_per_month"]), list(map(str, dates[:13])))
        self.assertEqual(out["on_these_months"]["Japan"]["positive"], 0)
        facts = m.pairs(samples, m.WINDOWS["common"])["US__Japan"]
        self.assertEqual(facts["different_rf"], 1)
        self.assertEqual(facts["both_negative"], 251)
        self.assertIsNone(facts["correlation"])

    def test_no_partial_calendar_year_and_missing_month(self):
        with self.assertRaises(ValueError):
            m.score(annual([0] * 12), (201102, 201112))
        with self.assertRaises(KeyError):
            m.score({}, YEAR)
