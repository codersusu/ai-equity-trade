"""Mark-to-market aggregation using made-up accounts and missing minutes."""
import unittest

from mark_paths import measure
from verify_marks import Day, book, verify_coverage


def ticket(**kw):
    # 100 shares at $10, $11 exit; 2 bp each half spread and slippage.
    t = dict(date="2024-06-05", rule="N.up", symbol="AAA", group="stock", entry_min=16,
             entry_plan=16, decide=15, exit_plan=20, exit_min=20, opening_nav=30000.,
             qty=100, gross=100., commission=2., regulatory=.07, outage=0, outage_cost=0.,
             spread=.42, slip=.42, pnl=97.09, contribution=97.09/30000.)
    return {**t, **kw}


def quotes():
    return {i: (10., p, 100000) for i, p in enumerate([99., 10., 9., 7., 13., .01], 15)}


def day(date, result):
    return Day(date, *result)


class Marks(unittest.TestCase):
    def test_inventory_costs_and_missing_extreme(self):
        # The $99 and $0.01 closes both lie outside the holding period.
        d = day("2024-06-05", measure([(ticket(), quotes())]))
        verify_coverage(d, [ticket()])
        self.assertEqual((d.scheduled, d.observed, d.low_min, d.high_min), (4, 4, 18, 19))
        self.assertAlmostEqual(d.low, (700.-1001.41)/30000., places=13)
        self.assertAlmostEqual(d.high, (1300.-1001.41)/30000., places=13)
        self.assertAlmostEqual(d.close, 97.09/30000., places=13)
        self.assertAlmostEqual(d.drawdown, d.low, places=13)
        data = book([d])
        self.assertEqual((data["down_1pct"], data["positive_close_after_1pct"]), (1, 1))
        self.assertEqual(data["close_dd_pct"], 0.)
        self.assertEqual(data["trough_min"], 18)

    def test_must_observe_all_positions(self):
        a, b = quotes(), quotes()
        b.pop(18)
        t1, t2 = ticket(), ticket(symbol="BBB")
        d = day("2024-06-05", measure([(t1, a), (t2, b)]))
        verify_coverage(d, [t1, t2])
        self.assertEqual((d.scheduled, d.observed, d.low_min, d.high_min), (4, 3, 17, 19))
        self.assertAlmostEqual(d.low, 2*(900-1001.41)/30000., places=13)
        self.assertAlmostEqual(d.close, 2*97.09/30000., places=13)
        self.assertEqual(book([d])["down_1pct"], 0)

    def test_split_clock_uses_realized_cash(self):
        first, later = ticket(), ticket(entry_min=22, entry_plan=22, exit_min=26, decide=21,
                                        exit_plan=26, symbol="BBB")
        q = {m+6: r for m, r in quotes().items()}
        d = day("2024-06-05", measure([(first, quotes()), (later, q)]))
        verify_coverage(d, [first, later])
        self.assertEqual((d.scheduled, d.observed), (8, 8))
        self.assertEqual((d.low_min, d.high_min), (18, 25))
        self.assertAlmostEqual(d.high, (1300-1001.41+97.09)/30000., places=13)
        self.assertEqual((d.peak_min, d.trough_min), (19, 24))

    def test_no_forward_fill_and_keep_outage_penalty(self):
        t = ticket(exit_min=390, pnl=91.59, outage=1, outage_cost=5.5, contribution=91.59/30000.)
        q = {16: (10., 10., 100), 17: (10., 11., 100)}
        d = day("2024-06-05", measure([(t, q)]))
        verify_coverage(d, [t])
        self.assertEqual((d.observed, d.scheduled), (2, 374))
        self.assertAlmostEqual(d.close, 91.59/30000., places=13)
        self.assertEqual(d.trough_min, 390)


class Windows(unittest.TestCase):
    def test_prior_days_peak_survives(self):
        d1 = Day("D1", 2, 2, .10, 0., .20, 1.10/1.2-1, -1, 37, 37, 390)
        d2 = Day("D2", 2, 1, -.02, -.10, 0., -.10, 37, -1, -1, 37)
        data = book([d1, d2])
        self.assertEqual((data["peak_day"], data["trough_day"]), ("D1", "D2"))
        self.assertAlmostEqual(data["observed_dd_pct"], 100*(.9*1.1/1.2-1))
        self.assertAlmostEqual(data["close_dd_pct"], -2.)
        self.assertAlmostEqual(data["coverage_pct"], 75.)
        self.assertEqual(data["complete_days"], 1)

    def test_low_before_high_is_not_a_peak_to_trough_loss(self):
        d = Day("D1", 2, 2, .11, -.03, .14, -.03, 43, 61, -1, 43)
        data = book([d])
        self.assertAlmostEqual(data["observed_dd_pct"], -3.)
        with self.assertRaises(ValueError):
            Day.read({**vars(d), "low_min": 61, "high_min": 43})

    def test_invalid_calendar_and_missing_trade(self):
        d = Day("D1", 2, 2, .11, -.03, .14, -.03, 43, 61, -1, 43)
        with self.assertRaises(AssertionError):
            book([d, d])
        with self.assertRaises(AssertionError):
            verify_coverage(d, [ticket(date="D1")])


if __name__ == "__main__":
    unittest.main()
