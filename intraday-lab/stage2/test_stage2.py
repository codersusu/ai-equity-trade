"""Synthetic fixtures and public metadata checks. No downloads or private cache."""
import unittest

import numpy as np
import pandas as pd

from inputs import HOME
from fund_rules import FundPanel, breadth, prior_levels
from issuers import Identity, eps_history, overnight
from ledger import CAL, Plan, Observation, PrintPair, CASES, costs, replay, slots_for
from market import Bars, Fill
from account import ALL, economics
from market_quality import parse
from notices import calendar_checks
from pools import EQUITY, GROUPS
from stock_rules import choose
import bars


def day(date):
    return int(CAL.dates.get_loc(date))


def mock_trade(t="2024-01-03", name="SPY", price=100., earn=1., cap=1000):
    p = Plan(day(t), name, 15, 16, 385, price, cap)
    return Observation(p, PrintPair(price, 1000, price+earn, 1000, 385),
                       PrintPair(price+earn, 500, price, 800, 387))


class CashTest(unittest.TestCase):
    def test_match_first_stage(self):
        for stock in (True, False):
            for sc in ALL:
                case = {"frictionless": "free", "no_commission": "zero_commission"}.get(sc.name, sc.name)
                if case not in CASES:
                    continue
                q = 311
                x, y = Fill(12.15, 100), Fill(12.99, 900)
                a, b, d = economics(q, x, y, sc, stock)
                u, v, f = costs(q, PrintPair(x.price, 10., y.price, 20., 100), case,
                                "stock" if stock else "core")
                np.testing.assert_allclose([u, v, *f], [a, b, *d.values()], atol=1e-10)

    def test_fees_impact_and_ownership(self):
        a = mock_trade()
        for case in CASES:
            result = replay([a], 1, "test", case)
            t = result.trades.iloc[0]
            self.assertAlmostEqual(t.pnl, t.gross-t.spread-t.slip-t.commission-
                                  t.regulatory-t.outage_cost)
            self.assertAlmostEqual(result.daily.pnl.sum(), t.pnl)
            self.assertLessEqual(result.daily.exposure.max(), 1.)
            self.assertEqual(t.qty, {"10k": 90, "partial": 10, "half": 135}.get(case, 270))
            if case in {"late", "stress_late"}:
                self.assertEqual(t.entry_min, 20)
                self.assertLess(t.pnl, 0)
        self.assertAlmostEqual(replay([a], 3, "test", "free").trades.iloc[0].pnl, 90)
        self.assertEqual([slots_for(k) for k in ["M.industry", "M.fit", "P.add", "P.end", "X.65"]],
                         [9, 1, 3, 1, 3])

    def test_timing_and_settlement(self):
        a, b = mock_trade("2024-01-03"), mock_trade("2024-01-04")
        self.assertEqual(replay([a, b], 1, "test").trades.qty.tolist(), [270, 272])
        self.assertEqual(replay([a, b], 1, "test", "historical").trades.qty.tolist(), [270, 26])
        with self.assertRaises(AssertionError):
            replay([a, a], 2, "test")
        with self.assertRaises(ValueError):
            Plan(day("2024-01-03"), "SPY", 15, 15, 385, 100., 100)
        with self.assertRaises(ValueError):
            mock_trade("2024-11-29")

    def test_failed_or_uncertain_fills(self):
        a = mock_trade()
        outage = Observation(a.plan, PrintPair(100., 100., 102., np.nan, 390), a.late)
        shortfall = replay([outage], 1, "test", "outage5").trades.iloc[0]
        self.assertEqual(shortfall.outage, 1)
        self.assertLess(shortfall.net_bp, -500)
        expensive = Observation(a.plan, PrintPair(120., 100., 140., 100., 385), a.late)
        self.assertEqual(replay([expensive], 1, "test").missed.iloc[0].reason, "budget")
        missed = Observation(a.plan, PrintPair(np.nan, np.nan, 100., 100., 385), a.late)
        self.assertEqual(replay([missed], 1, "test").missed.iloc[0].reason, "missing_entry")


class IdentityTest(unittest.TestCase):
    def test_asof_mapping(self):
        links = pd.DataFrame({"ticker": ["ABC"]*5+["XYZ"]*2, "cik": [10, 10, 20, 20, 30, 20, 20],
            "date": pd.to_datetime(["2020-01-02", "2020-01-09", "2020-03-04", "2020-03-05",
                                    "2020-03-10", "2020-03-08", "2020-03-10"])})
        reports = pd.DataFrame({"cik": [10, 20], "sic": [2821, 6770], "accession": ["a", "b"],
                                "date": pd.to_datetime(["2020-01-09", "2020-01-01"])})
        book = Identity(links, reports)
        dates = np.array(["2020-01-09", "2020-01-10", "2020-03-05", "2020-03-06",
                          "2020-03-09", "2020-03-11", "2020-10-11"], dtype="datetime64[D]").astype(int)
        cik, sic = book.resolve(np.ones(len(dates), dtype=int), dates)
        self.assertEqual(cik.tolist(), [0, 10, 0, 20, 0, 0, 0])
        self.assertEqual(sic.tolist(), [0, 2821, 0, 0, 0, 0, 0])

    def test_future_and_ambiguous_link(self):
        z = pd.DataFrame({"ticker": ["A"]*4, "cik": [1, 1, 10, 1],
            "date": pd.to_datetime(["2021-01-01", "2021-01-02", "2021-01-06", "2021-01-06"])})
        r = pd.DataFrame({"cik": [1], "sic": [3200], "accession": ["a"],
                          "date": pd.to_datetime(["2021-01-01"])})
        a, b = Identity(z.iloc[:2], r), Identity(z, r)
        for t, expected in [("2021-01-05", 1), ("2021-01-06", 1), ("2021-01-07", 0)]:
            now = np.array([np.datetime64(t, "D").astype(int)])
            self.assertEqual(int(b.resolve(np.array([1]), now)[0][0]), expected)
            self.assertEqual(int(a.resolve(np.array([1]), now)[0][0]), 1)

    def test_overlapping_filings_and_lag(self):
        f = pd.DataFrame({"form": "10-Q", "cik": 1, "fp": "Q1", "period": np.arange(10),
            "accession": np.arange(10), "current": np.arange(10.), "year_ago": 1.,
            "date": pd.date_range("2020-01-01", periods=10)})
        f.loc[8, "date"] = f.loc[7, "date"]
        out = eps_history(f)
        self.assertTrue(out.score.iloc[:6].isna().all())
        self.assertAlmostEqual(out.scale.iat[7], out.scale.iat[8])
        self.assertAlmostEqual(out.scale.iat[6], np.arange(6).std(ddof=1))
        f.loc[9, "current"] = 10000000.
        np.testing.assert_allclose(eps_history(f).scale, out.scale)

    def test_announcement_cutoff_and_weekends(self):
        table = pd.DataFrame({"local": pd.to_datetime(["2024-03-08 15:59:59", "2024-03-08 16:00:00",
            "2024-03-11 09:15:00", "2024-03-11 09:15:01", "2024-11-29 17:00:00"]),
            "cik": 1, "accession": list("abcde"), "vendor_symbol": "X", "ticker_confidence": "ok"})
        keep = overnight(table)
        self.assertEqual(keep.accession.tolist(), ["b", "c"])
        self.assertTrue((keep.i == day("2024-03-11")).all())


class TapeTest(unittest.TestCase):
    def test_dst_and_conflicts(self):
        dates = pd.to_datetime(["2024-03-08 14:30", "2024-03-08 14:30", "2024-03-08 14:31",
                                "2024-03-08 14:31", "2024-03-11 13:30", "2024-03-11 13:31",
                                "2024-03-11 13:29"], utc=True)
        df = pd.DataFrame({"ticker": "Z", "timestamp": dates, "open": 5., "high": 6., "low": 4.,
                           "close": [5., 5., 5.2, 5.3, 5.8, 7., 6.], "volume": 500.})
        cal = bars.calendar("2024-03")
        counter = bars.Counter()
        good, _ = bars.normalize(df, cal, counter)
        slots = [cal.dates.get_loc(t)*391 for t in ["2024-03-08", "2024-03-11"]]
        self.assertEqual(good.index.tolist(), slots)
        self.assertEqual([counter[x] for x in ["invalid", "conflicting_keys", "exact_duplicates"]],
                         [1, 1, 1])

    def test_prior_and_split(self):
        q = pd.DataFrame({"split": [1., 1., 2., 1.], "dividend": [0., 1., 0., 0.],
                          "close": [100., 101., 102., 103.]})
        close = np.zeros((4, 390))
        close[:, -1] = [200., 202., 102., 103.]
        prior, _ = prior_levels(Bars(None, None, None, close, None), q)
        np.testing.assert_allclose(prior, [np.nan, 198., np.nan, 102.])

    def test_pool_invariance(self):
        b = {}
        for j, s in enumerate(EQUITY):
            m = np.full((2, 66), 100.)
            m[0, 59] += j+1
            b[s] = Bars(m, m, m, m, m)
        result, active = breadth(FundPanel(2, b, {}, {}, pd.DataFrame()))
        self.assertEqual(list(result), ["B.3", "B.12", "B.30", "B.39"])
        self.assertEqual(result["B.3"][0].symbol, GROUPS["core"][-1])
        self.assertEqual(result["B.39"][0].symbol, EQUITY[-1])
        self.assertEqual(active.tolist(), [True, False])
        b[EQUITY[-1]].close[0, 61:] = 9999.
        self.assertEqual(result, breadth(FundPanel(2, b, {}, {}, pd.DataFrame()))[0])

    def test_unique_rank(self):
        t = pd.DataFrame({"i": [1]*5, "symbol": list("BCDEA"), "key": [4., 1., 4., 9., 4.]})
        picked = choose(t, t.key < 9., t.key)
        self.assertEqual(picked.symbol.tolist(), ["A", "B", "D"])

    def test_rule605_field_order(self):
        x = b"T|NITE|202502|SPY|11|21|2|700|100|590|10|599|1|0|0|0|-0.005|0.0026|0\n"
        result, counts = parse(x, "NITE", "2025-02")
        self.assertEqual(counts, [1, 1, 0, 0])
        self.assertAlmostEqual(result.effective.iat[0], .0026)
        self.assertEqual(result.exec_shares.iat[0], 600)

    def test_calendars(self):
        self.assertEqual([len(x) for x in calendar_checks()], [315, 268, 89])
        sample = pd.read_csv(HOME/"filing_sample.csv")
        self.assertEqual(sample.equal.sum(), 90)


if __name__ == "__main__":
    unittest.main()
