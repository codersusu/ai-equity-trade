"""Dated ETF list, selection, observation and tier regressions."""
from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

import dynamic as study
import dynamic_io as bars
import dynamic_pool as pool
from ledger import CAL, Observation, Plan, PrintPair, replay_days


class ETFHistory(unittest.TestCase):
    def test_duplicates_and_non_equity_products(self):
        titles = ["Vanguard Stock Index Fund", "iShares Country ETF", "iShares Country ETF",
                  "iShares Treasury Bond", "PowerShares Commodity", "SPDR Technology ETF",
                  "Schwab Equity", "VanEck Bear 2X", "Unrelated Equity", "SPDR Short Treasury"]
        symbols = ["VX", "II", "II", "TL", "AA", "BB", "YY", "BF", "CC", "DD"]
        names = pd.DataFrame(dict(symbol=symbols, class_year=2017, title=titles, cik="000001",
                                  class_id=[f"C{j:09}" for j in range(len(titles))],
                                  series=[f"S{j:09}" for j in range(len(titles))]))
        base = pd.DataFrame(dict(symbol=sorted(set(symbols+["QQQ", "Z"])),
                           class_year=2017, month="2018-03", median=1e8))
        r = pool.classify(base, names).set_index("symbol")
        self.assertEqual(list(r[r.decision.eq("eligible")].index), ["BB", "VX", "YY"])
        self.assertEqual(r.loc[["BB", "VX", "YY"], "position"].tolist(), [1, 2, 3])
        self.assertEqual(r.loc["QQQ", "decision"], "fixed_core")
        self.assertEqual(r.loc["Z", "decision"], "no_series")
        self.assertEqual(r.loc["II", "decision"], "ambiguous")
        self.assertEqual(r.loc["CC", "decision"], "other_series")
        self.assertTrue(r.loc[["TL", "AA", "BF", "DD"], "decision"].eq("other_mandate").all())

    def test_missing_turn_order_and_leader_ties(self):
        def row(x=10.4):
            return SimpleNamespace(c0=10., c3=10.2, c59=x)
        rows = {s: row() for s in ["SPY", "IWM", "QQQ", "XLF", "ZZZ", "AAA", "DDD", "EEE"]}
        rows["AAA"] = row(10.9)
        rows["ZZZ"] = row(10.9)
        basket = ["MISSING", "ZZZ", "DDD", "EEE", "AAA"]
        plans, audit = study.rank(rows, basket, True, False)
        select = lambda label: sorted(t[1] for t in plans if t[0] == label)
        self.assertEqual(select("M.alt3"), ["DDD", "ZZZ"])
        self.assertEqual(select("B.3"), ["IWM"])
        self.assertEqual(select("B.all"), ["AAA"])
        self.assertEqual(select("F.alt3"), [])
        self.assertEqual(next(row for row in audit if row["rule"] == "M.alt3")["target"], 3)
        rows["QQQ"] = row(10.)
        plans, _ = study.rank(rows, basket, False, False)
        self.assertFalse(plans)

    def test_no_price_carry_into_next_minute(self):
        cal = SimpleNamespace(dates=pd.DatetimeIndex(["2015-01-02"]), full=np.array([True]))
        cols = ["open", "close", "volume"]
        t = pd.DataFrame([[50., 50., 199.], [51., 51., 301.], [55., 56., 300.], [60., 61., 200.]],
                         index=[0, 3, 6, 386], columns=cols)
        raw = bars.reduce_ticks(t, np.array(["TEST"]), cal)
        x = raw.iloc[0]
        self.assertEqual(x.cap4, 5)
        self.assertTrue(np.isnan(x.o5))
        self.assertEqual((x.t385, x.x385), (386, 60.))
        self.assertEqual((x.t387, x.x387), (390, 61.))
        self.assertTrue(np.isnan(x.v387))

    def test_equalized_tier_does_not_change_default(self):
        i = int(CAL.dates.get_loc(pd.Timestamp("2015-01-05")))
        p = Plan(i, "SPY", 60, 61, 386, 100., 1000)
        q = PrintPair(100., 5000., 105., 8000., 386)
        args = ([Observation(p, q, q)], 1, "base", CAL.dates, [i], np.arange(len(CAL.dates))+1)
        original = replay_days(*args)
        common = replay_days(*args, uniform_tier="industry")
        self.assertGreater(original.trades.pnl.iat[0], common.trades.pnl.iat[0])
        pd.testing.assert_frame_equal(replay_days(*args).trades, original.trades)


if __name__ == "__main__":
    unittest.main()
