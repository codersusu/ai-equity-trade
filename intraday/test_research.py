"""Offline regression tests for the frozen protocol. No downloaded data needed."""
import unittest

import numpy as np
import pandas as pd

import daily
import metrics
import minute


def bars(step=1):
    dates = pd.bdate_range("2024-01-02", periods=22)
    return {f: pd.DataFrame(100., index=dates, columns=range(0, 390, step))
            for f in minute.FIELDS}


def orders(dates):
    return pd.DataFrame(dict(ref=100., buy=100., sell=100., buyvol=1000.,
                             sellvol=2000., delay=0), index=dates)


class MinuteTests(unittest.TestCase):
    def test_calendar_invalid_and_duplicate_prints(self):
        rows = [["2024-11-27 09:30", 100, 101, 99, 100, 500],
                ["2024-11-27 09:31", 100, 101, 99, 103, 500],  # impossible close
                ["2024-11-29 09:30", 100, 101, 99, 100, 500]]  # short session
        raw = pd.DataFrame(rows + rows[:1], columns=["timestamp", *minute.FIELDS])
        args = ("SPY", 1, "2024-11-27", "2024-11-29", raw)
        sessions, data, audit, missing = minute.prepare(*args)
        self.assertEqual(list(sessions.day), [27, 29])  # Thanksgiving absent
        self.assertEqual(list(data["open"].index.day), [27])
        self.assertEqual((audit["exact_duplicates"], audit["invalid_on_grid"]), (1, 1))
        self.assertEqual(missing.tolist(), [389])
        raw.loc[3, "volume"] += 1
        with self.assertRaises(ValueError):
            minute.prepare(*args)

    def test_signals_and_future_perturbation(self):
        for step in (1, 5):
            data = bars(step)
            day = data["open"].index[20]
            data["volume"].loc[day, :30-step] = 150  # inclusive 1.5x threshold
            data["close"].loc[day, 30-step] = data["low"].loc[day, 30-step] = 99.5
            data["close"].loc[day, 60-step] = data["high"].loc[day, 60-step] = 101
            before = pd.DataFrame(minute.signals(data, step))
            self.assertEqual(before.loc[day].to_dict(), dict(M=False, B=True, R=True, V=True, N=True))
            for field in data.values():
                field.loc[day, 60:] *= 2
                field.iloc[-1] *= 3
            after = pd.DataFrame(minute.signals(data, step))
            pd.testing.assert_frame_equal(before.loc[:day], after.loc[:day])
            data["close"].loc[day, 60-step] = 99
            short = minute.signals(data, step)
            self.assertTrue(short["R"].loc[day])
            self.assertFalse(short["M"].loc[day])
            data["close"].loc[day, 60-step] = 101
            data["volume"].iloc[0, 0] = np.nan  # first day required by V only
            now = minute.signals(data, step)
            self.assertFalse(now["V"].loc[day])
            self.assertTrue(now["N"].loc[day])

    def test_lagged_lookbacks(self):
        data = bars()
        data["close"][59] = data["high"][59] = 100. + np.arange(1, 23)
        data["volume"].iloc[19:, :30] *= 2
        signals = minute.signals(data, 1)
        self.assertEqual(signals["V"].tolist(), [False]*20 + [True]*2)
        self.assertEqual(signals["N"].tolist(), [False]*14 + [True]*8)

    def test_clocks_and_missing_quotes(self):
        for step in (1, 5):
            data = bars(step)
            for key in ["open", "close"]:
                data[key] += data[key].columns  # encode offsets as prices
            for rule, start, end in [("M", 360, 385), ("R", 30, 150), ("B", 60, 385)]:
                row = minute.window(data, rule, step).iloc[0]
                self.assertEqual((row.ref, row.buy, row.sell),
                                 (100 + start-step, 100 + start+step, 100 + end))
        data = bars()
        dates = data["open"].index
        active = pd.Series(True, index=dates)
        data["open"].iloc[0, 61] = np.nan
        data["open"].iloc[1, 385:387] = np.nan
        data["open"].iloc[1, 387] = 101
        data["open"].iloc[1, 65] = 102
        win = minute.window(data, "B", 1)
        self.assertEqual(win.delay.iloc[1], 2)
        out = minute.fixed(win, active, dates, 4)
        self.assertFalse(out.trade.iloc[0])
        self.assertAlmostEqual(out.net.iloc[1], .0096)
        self.assertAlmostEqual(out.stress.iloc[1], .0092)
        late = minute.window(data, "B", 1, late=True).iloc[1]
        self.assertEqual((late.buy, late.sell, late.delay), (102, 101, 0))
        data["open"].iloc[1, 385:] = np.nan
        with self.assertRaises(ValueError):
            minute.account(minute.window(data, "B", 1), active, dates)


class ExecutionTests(unittest.TestCase):
    def test_fees_and_slippage(self):
        self.assertEqual(minute.commission(500, 30000), 2.5)
        self.assertEqual(minute.commission(5, 25), .25)
        self.assertEqual(minute.transact(100, 100, 101, 0, "zero"), (10000, 10100))
        paid, received = minute.transact(100, 100, 101, 1, "fixed")
        self.assertAlmostEqual(paid, 10001 + 1 + .0003)
        self.assertAlmostEqual(received, 10100 * .9999 * (1 - .0000206) - 1 - .0003)

    def test_settlement_and_rejected_gap(self):
        dates = pd.bdate_range("2024-01-02", periods=3)
        win = orders(dates)
        active = pd.Series(True, index=dates)
        args = (win, active, dates, 10000, 0, "zero")
        self.assertEqual(minute.account(*args, historic=True).qty.tolist(), [95, 4, 91])
        self.assertEqual(minute.account(*args).qty.tolist(), [95, 95, 95])
        win.loc[dates[0], "buy"] = 106  # qty sized at 100, funding insufficient
        self.assertFalse(minute.account(*args).trade.iloc[0])
        bank_holiday = pd.DatetimeIndex(["2024-10-11", "2024-10-14", "2024-10-15"])
        self.assertEqual(minute.settlement_indices(bank_holiday, False).tolist(), [2, 2, 3])
        transitions = pd.to_datetime(["2017-09-01", "2017-09-05", "2024-05-24", "2024-05-28"])
        self.assertEqual(list(map(minute.lag, transitions)), [3, 2, 2, 1])

    def test_missed_fills(self):
        dates = pd.bdate_range("2024-01-02", periods=11)
        win = orders(dates)
        win["sell"] = np.arange(101., 112.)
        out = minute.scenarios(win, win, pd.Series(True, index=dates), dates)
        self.assertEqual((out.miss == 0).sum(), 2)
        self.assertEqual(out.adverse.eq(0).tolist(), [False]*9 + [True]*2)

    def test_daily_signals_availability_and_costs(self):
        dates = pd.bdate_range("2024-01-30", periods=6)
        raw = pd.DataFrame(dict(open=100., high=103., low=97., volume=1000.,
                                close=[99, 98, 101, 99.01, 98, 103]), index=dates)
        quotes, audit = daily._validate(raw.drop(dates[2]), dates, "mock")
        self.assertEqual(audit["absent_dates"], 1)
        signals = daily._signals(quotes)
        self.assertEqual(signals["D"].tolist(), [False, True, True, False, False, True])
        self.assertEqual(signals["F"].tolist(), [True, False, True, False, False, False])
        result = daily._simulate(quotes, signals["D"], 10)
        np.testing.assert_allclose(result.net, [0, -.021, 0, 0, 0, .029])
        np.testing.assert_allclose(result.stress, [0, -.022, 0, 0, 0, .028])
        self.assertFalse(result.trade.iloc[2])
        self.assertFalse(result.bench_traded.iloc[2])
        raw.loc[dates[3], "close"] = np.nan
        with self.assertRaises(ValueError):
            daily._validate(raw, dates, "mock")


class StatisticsTests(unittest.TestCase):
    def test_compounding_and_initial_drawdown(self):
        returns = np.array([-.1, 0., -.1, .2])
        stats = metrics.stats(returns)
        self.assertAlmostEqual(metrics.compound(returns), -.028)
        self.assertAlmostEqual(stats["total_pct"], -2.8)
        self.assertAlmostEqual(stats["mdd_pct"], -19)
        with self.assertRaises(ValueError):
            metrics.stats([.1, -1.])

    def test_holm_keeps_original_order_and_monotonicity(self):
        np.testing.assert_allclose(metrics.holm([.9, .02, .014, .01, .8]), [1, .06, .056, .05, 1])

    def test_circular_bootstrap_against_explicit_resampling(self):
        a = np.array([1., 0., -3., 2., 1., 0., 4.]) / 1024
        draws = 500
        starts = np.random.default_rng(metrics.SEED).integers(len(a), size=(draws, 3))
        indices = (starts[:, :, None] + np.arange(3)).reshape(draws, -1)[:, :len(a)]
        means = a[indices % len(a)].mean(axis=1)
        ci = np.quantile(means, [.025, .975]) * 1e4
        p = (1 + (means - a.mean() >= a.mean()).sum()) / (draws + 1)
        np.testing.assert_allclose(metrics.inference(a, block=3, draws=draws), [*ci, p])
        with self.assertRaises(ValueError):
            metrics.inference(a, block=20)


if __name__ == "__main__":
    unittest.main()
