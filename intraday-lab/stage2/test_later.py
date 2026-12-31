"""Synthetic tests for the separate later diagnostic and EDGAR census."""
from collections import Counter
import unittest

import numpy as np
import pandas as pd

from later_io import CAL, reduce_bars, stamps
from later import DAYS, STAGE, execute, features, overnight, select
from release_check import check_clocks, details


class LaterInput(unittest.TestCase):
    def test_timezone_boundary_and_bar_aggregation(self):
        slots = stamps()
        self.assertIn("2026-10-30T13:30:00+0000", slots)
        self.assertIn("2026-11-02T14:30:00+0000", slots)
        self.assertNotIn("2026-11-27T14:30:00+0000", slots)
        data = pd.DataFrame(dict(Datetime=slots[:78], Open=8., High=10., Low=7., Close=9., Volume=500.))
        observed = reduce_bars(data, "SYM", slots, Counter()).iloc[0]
        self.assertEqual((observed.cap15, observed.dv15, observed.dollars), (5, 13500., 351000.))
        self.assertEqual((observed.o20, observed.o25, observed.x385), (8., 8., 8.))
        self.assertTrue(np.isnan(reduce_bars(data.iloc[:-1], "SYM", slots, Counter()).iloc[0].x385))
        data.loc[1, "Volume"] = 0
        data = pd.concat([data, data.iloc[[0]]], ignore_index=True)
        stats = Counter()
        out = reduce_bars(data, "SYM", slots, stats).iloc[0]
        self.assertEqual((stats["invalid"], stats["duplicate_rows"], out.bars), (1, 2, 76))
        self.assertTrue(np.isnan(out.dv15))

    def test_full_lag_grid_no_price_carry(self):
        days = np.flatnonzero(CAL.full)
        d = pd.DataFrame(dict(day=days, symbol="A", bars=60, dollars=120., dv15=90., close=35.,
                       o0=35., c4=37., h5=38., c14=39., cap15=10.))
        today = np.flatnonzero(days == STAGE[0])[0]
        d.loc[today, ["dv15", "dollars"]] = [180., 240.]
        d.loc[today-1, "close"] = np.nan
        d.loc[today-4:today-1, "bars"] = 59
        sample = features(d).iloc[0]
        self.assertEqual((sample.rv, sample.liquidity, sample.breakout), (2., 120., True))
        self.assertTrue(np.isnan(sample.gap))
        d.loc[today-5, "bars"] = 59
        self.assertTrue(np.isnan(features(d).iloc[0].liquidity))

    def test_overnight_window_excludes_after_half_day(self):
        news = pd.DataFrame(dict(reported_et=pd.to_datetime([
            "2026-09-04 15:59:59", "2026-09-04 16:00:00", "2026-09-08 09:15:00",
            "2026-09-08 09:15:01", "2026-11-27 17:00:00", "2026-11-30 08:00:00"])))
        result = overnight(news)
        self.assertEqual(list(result.index), [1, 2])
        self.assertTrue((DAYS[result.i] == "2026-09-08").all())

    def test_no_fill_information_used_for_ties(self):
        g = pd.DataFrame(dict(symbol=list("DBEA"), i=STAGE[0], accession="test",
                 sec=True, breakout=True, early=.02, gap=.03, rv=2., ready=True))
        t, cases = select(g)
        self.assertEqual(list(t[t.rule.eq("N.up")].symbol), list("ABD"))
        self.assertEqual(int(cases["N.up"].sum()), 4)
        self.assertFalse(t.rule.eq("N.down").any())

    def test_outage_and_missing_open_keep_slot(self):
        row = dict(rule="N.up", symbol="AAA", event="test", date=DAYS[STAGE[0]], c14=50., cap15=200,
                   cik=3, o20=50., v20=1000., o25=np.nan, v25=np.nan,
                   x385=np.nan, v385=np.nan, last=50.)
        orders = pd.DataFrame([row])
        total, _, trades, _ = execute(orders, "N.up", "base")
        self.assertEqual((total["unresolved"], trades[0]["qty"]), (1, 180))
        self.assertAlmostEqual(trades[0]["outage_cost"], 45.)
        worst = execute(orders, "N.up", "outage5")[0]
        self.assertLess(worst["net_usd"], -450.)
        failed, _, _, skips = execute(orders, "N.up", "late")
        self.assertEqual((failed["missed"], skips[0]["reason"]), (1, "missing_entry"))

    def test_settlement_holiday(self):
        row = dict(rule="N.up", symbol="AAA", event="", c14=50., cap15=200,
                   cik=3, o20=50., v20=1000., o25=np.nan, v25=np.nan,
                   x385=51., v385=1000., last=51.)
        orders = pd.DataFrame([dict(row, date=pd.Timestamp(d)) for d in ["2026-11-10", "2026-11-11"]])
        total, accounts, trades, _ = execute(orders, "N.up", "free")
        self.assertEqual([r["qty"] for r in trades], [180, 126])
        self.assertEqual(total["net_usd"], 306.)
        cash = pd.DataFrame(accounts).set_index("date").settled
        self.assertEqual(cash.loc["2026-11-12"], 30306.)


class DocumentDetails(unittest.TestCase):
    def test_shared_filing(self):
        data = (b"CIK: <a>00423</a> CIK: 00534 Accepted 2026-09-08 08:00:01 "
                b"Acct 001-01 Item 2.02 EX-99.1")
        got = details(data, 534, "001-01")
        self.assertEqual((got["companies"], got["issuer_present"], got["ex_99"]), (2, 1, 1))
        self.assertFalse(details(data, 53, "001-01")["issuer_present"])
        t = pd.DataFrame([dict(**got, reported_et=pd.Timestamp(got["detail_et"]), date="2026-09-08")])
        self.assertEqual(check_clocks(t).verified.iloc[0], 1)
        t.loc[0, "detail_et"] = "2026-09-08 11:00:01"
        self.assertEqual(check_clocks(t).verified.iloc[0], 0)


if __name__ == "__main__":
    unittest.main()
