"""Offline unit checks using artificial prices, not evidence about returns."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import account
from market import (Bars, Calendar, FUNDS, Intent, MinuteBook, Screens,
                    Fill, make_bars, sessions)
from signals import band, panel, rolling, spy, screens
from stats import circular, compounds, holm, performance
from world import simulate


def fake(n=24, symbols=("SPY",)):
    dates = pd.bdate_range("2023-02-01", periods=n)
    cal = Calendar(dates, np.full(n, True))
    def create():
        data = np.full((5, n, 390), 100.)
        data[4] = 100000.
        return Bars(*data)
    return MinuteBook(cal, {s: create() for s in symbols})


class CalendarAndInputs(unittest.TestCase):
    def test_calendar(self):
        k = sessions("2024-07-01", "2024-07-05")
        self.assertEqual(list(k.dates.day), [1, 2, 3, 5])
        self.assertEqual(k.full.tolist(), [True, True, False, True])
        self.assertNotIn(pd.Timestamp("2025-01-09"), sessions("2025-01-01", "2025-01-31").dates)

    def test_duplicates_conflicts_and_bad_low(self):
        k = fake().cal
        x = pd.DataFrame(dict(open=1., high=2., low=[1, 1, 1, 1, 2],
                              close=[1, 1, 1, 2, 1], volume=10.), index=k.dates[0]+
                         pd.to_timedelta([570, 570, 571, 571, 572], unit="m"))
        data, audit = make_bars(x, k)
        self.assertEqual([audit[x] for x in ["exact_dup", "conflicting_rows", "invalid_rows"]],
                         [1, 2, 1])
        self.assertEqual(data.open[0, 0], 1)
        self.assertEqual(np.isfinite(data.open).sum(), 1)

    def test_lag_and_missing_grid(self):
        v = rolling([1, 2, 30, 4, np.nan, 6, 7],
                    np.array([True, True, False, True, True, True, True]), 2)
        np.testing.assert_allclose(v, [np.nan, np.nan, np.nan, 1.5, 3., np.nan, np.nan])

    def test_fomc_dates(self):
        a = pd.read_csv("fomc.csv", parse_dates=["date"])
        self.assertEqual(len(a), 110)
        self.assertFalse(a.date.duplicated().any())
        self.assertFalse(a.date.isin(pd.to_datetime(["2020-03-03", "2020-03-18",
                                                    "2020-08-27", "2019-10-11"])).any())
        self.assertTrue(a.date.dt.strftime("%Y%m%d").eq(
            a.fed_statement.str.extract(r"monetary(\d{8})a", expand=False)).all())


class Timing(unittest.TestCase):
    def test_band_one_trade_and_stop(self):
        book = fake(16)
        b = book.bars["SPY"]
        b.close[14, 29] = b.high[14, 29] = 103
        b.close[14, 119] = b.high[14, 119] = 106
        b.close[15, 29] = b.high[15, 29] = 101
        prev = np.full(16, 100.)
        prev[15] = 102
        orders = band(book.cal, b, prev)
        self.assertEqual([(o.day, o.entry, o.exit) for o in orders], [(14, 31, 61)])
        b.volume[14, 0] = np.nan
        self.assertEqual(band(book.cal, b, prev), [])

    def test_later_prices_cannot_move_first_entry(self):
        book = fake(15)
        b = book.bars["SPY"]
        b.close[-1, 29] = b.high[-1, 29] = 102
        before = band(book.cal, b, np.full(15, 100.))[0]
        b.close[-1, 30:] = b.high[-1, 30:] = 110
        after = band(book.cal, b, np.full(15, 100.))[0]
        self.assertEqual((before.entry, before.reference), (after.entry, after.reference))
        self.assertEqual((before.exit, after.exit), (61, 385))

    def test_signals_include_overnight(self):
        book = fake(1)
        x = book.bars["SPY"]
        x.close[0, 29] = 99.
        x.close[0, 359] = 97.
        o, _ = spy(book, previous=np.array([98.]), events=[])
        self.assertEqual(len(o["A.G"]), 1)
        self.assertEqual(len(o["A.H"]), 0)
        x.close[0, 360:] = 200
        self.assertEqual(o, spy(book, previous=np.array([98.]), events=[])[0])

    def test_prior_slots_and_alpha_ranking(self):
        book = fake(22, symbols=("SPY", "A", "B", "C", "D"))
        for s in "ABCD":
            book.bars[s].close[:-1, 389] = 103
        orders = [o for o in panel(book)["C.Z"] if o.day == 21]
        self.assertEqual([o.symbol for o in orders], list("ABC"))
        book.bars["D"].close[-1, 389] = 99999
        self.assertEqual(orders, [o for o in panel(book)["C.Z"] if o.day == 21])

    def test_volume_breakout_only_past_volume(self):
        b = fake(21, ("SPY", "A"))
        a = b.bars["A"]
        a.close[-1, 4] = a.high[-1, 4] = 102.
        a.close[-1, 14] = a.high[-1, 14] = 103.
        a.volume[-1, :15] *= 3.
        before = panel(b)["C.X"]
        self.assertEqual(len(before), 1)
        a.volume[-1, 15:] = 1e15
        a.close[-1, 15:] = 0.1
        self.assertEqual(before, panel(b)["C.X"])

    def test_screen_asof_then_lag(self):
        cal = fake(1).cal
        t = cal.dates[0]+pd.Timedelta("09:30:00")
        index = t+pd.to_timedelta([30, 58, 60, 74, 76, 80], unit="s")
        table = pd.DataFrame({s: [110, 108, 500, 300, 120, 123] for s in FUNDS}, index=index)
        book = Screens(table, cal, {s: [102.] for s in FUNDS})
        self.assertEqual(book.prior("SPY", 1)[0], 108)
        self.assertTrue(np.isnan(book.prior("SPY", 2)[0]))
        o = Intent(0, "SPY", 1, 1, 2, 108)
        self.assertEqual(book.fill(o, True, "base").price, 120.)
        self.assertTrue(book.fill(o, False, "base").outage)
        self.assertIsNone(book.fill(o, True, "slow"))

    def test_screen_tie_and_sign(self):
        cal = fake(2).cal
        screen = type("Book", (), {"cal":cal})()
        def prior(s, minute):
            if minute != 60:
                return np.array([100., 100.])
            return np.array([101., 99. if s=="SPY" else 101.])
        screen.prior = prior
        with patch("signals.prior_and_close", return_value=(np.ones(2)*99, None)):
            o = screens(screen)
        self.assertEqual(o["B.S"][0].symbol, "IWM")
        self.assertEqual(o["B.L"][0].symbol, "SPY")


class LedgerTest(unittest.TestCase):
    def test_rounding_and_costs(self):
        self.assertEqual(account.commission(100, 100), 1.)
        self.assertEqual(account.commission(500, 100), 2.5)
        self.assertEqual(account.commission(10, .2), .02)
        buy, sale, c = account.economics(100, Fill(100, 0), Fill(100, 10), account.BASE)
        self.assertAlmostEqual(buy, 10002.01)
        self.assertAlmostEqual(c["regulatory"], .25)
        self.assertAlmostEqual(buy-sale, 4.25)

    def test_trade_delay_and_observed_low(self):
        b = fake()
        o = Intent(0, "SPY", 30, 31, 60, 100.)
        b.bars["SPY"].open[0, 35] = 104.
        b.bars["SPY"].low[0, 60] = 50.
        self.assertEqual(b.fill(o, True, "late").price, 104)
        a = b.adverse(o, b.fill(o, True, "base"), b.fill(o, False, "base"))
        self.assertEqual(a[0], 100.)

    def test_settlement_and_funding(self):
        self.assertEqual(account.settle(pd.Timestamp("2024-05-24"), True),
                         pd.Timestamp("2024-05-29"))
        self.assertEqual(account.settle(pd.Timestamp("2026-10-09")),
                         pd.Timestamp("2026-10-13"))
        b = fake(3)
        orders = [Intent(i, "SPY", 30, 31, 60, 100) for i in range(3)]
        res = account.replay(b, orders, "2023-02-01", "2023-02-03",
                             account.Scenario("historical", historical=True, free=True))
        self.assertEqual(res.trades.qty.tolist(), [270, 27, 245])
        self.assertAlmostEqual(compounds(res.daily.ret), 0.)

    def test_missing_entry_and_exit(self):
        b = fake(2)
        b.bars["SPY"].open[0, 31] = np.nan
        b.bars["SPY"].open[1, 60] = np.nan
        orders = [Intent(i, "SPY", 30, 31, 60, 100) for i in range(2)]
        res = account.replay(b, orders, "2023-02-01", "2023-02-02")
        self.assertEqual(res.missed.reason.tolist(), ["missing_entry"])
        self.assertEqual(res.trades.exit_sec.item(), 61*60)
        b.bars["SPY"].open[1, 61:] = np.nan
        with self.assertRaises(ValueError):
            account.replay(b, orders, "2023-02-01", "2023-02-02")

    def test_unknown_exit_not_dropped(self):
        d = fake(1).cal.dates
        frame = pd.DataFrame(dict(open=[1.]))
        data = (d, {"cost_bp":3}, np.ones(1), np.array([True]), np.array([True]),
                np.array([False]), frame, frame)
        run = simulate("SPY", "U", data, "outage_5pct")
        self.assertEqual(run.trades.outage.sum(), 1)
        self.assertAlmostEqual(run.daily.ret.item(), -.0503)

    def test_overshoot_and_cap(self):
        b = fake(2)
        orders = [Intent(0,"SPY", 30, 31, 60, 70), Intent(1,"SPY", 30, 31, 60, 100, 7)]
        res = account.replay(b, orders, "2023-02-01", "2023-02-02")
        self.assertEqual(res.missed.reason.item(), "exceeds_budget")
        self.assertEqual(res.trades.qty.item(), 7)


class Statistics(unittest.TestCase):
    def test_holm_and_drawdown(self):
        np.testing.assert_allclose(holm([.02, .014, .5, .001]), [.042, .042, .5, .004])
        self.assertAlmostEqual(performance([-.3, .2])["max_dd_pct"], -30.)
        self.assertAlmostEqual(performance([.5, -.5])["total_pct"], -25.)

    def test_resampling(self):
        a = np.linspace(-.04, .04, 103)
        np.testing.assert_equal(circular(a, 20, 200), circular(a, 20, 200))
        self.assertEqual(circular(np.zeros(50))["p"], 1.)
        self.assertLess(circular(a+.04, 5, 1000)["p"], .01)
        self.assertGreater(circular(a-.04, 5, 1000)["p"], .95)


if __name__ == "__main__":
    unittest.main()
