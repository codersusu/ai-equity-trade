"""Supplementary checks of external classifications and trading-print clocks."""
import io
from itertools import combinations, islice, product
import string
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import pandas as pd

import midas
import midas_io
from finra_check import START
from validation_tape import evaluate
from rank_effect import fixed_choices
from account_attribution import minimum
from eps_precision import ERROR, band, day_bound


def wrap(name, payload):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr(name, payload)
    return stream.getvalue()


class Coverage(unittest.TestCase):
    def test_nested_classification(self):
        names = ["".join(w) for w in islice(product(string.ascii_uppercase, repeat=3), 1100)]
        a = ["Date,Ticker,Security,McapRank"]+[f"20140630,{s},Stock,10" for s in names]
        a += [a[1], "20140630,ZZZ,Stock,9", "20140630,ZZZ,ETF,8",
              "20140630,ABC.A,Stock,", "20140630,NA,Stock,1"]
        blob = wrap("inner.zip", wrap("panel.csv", "\n".join(a)))
        result, details = midas_io.reduce_file(io.BytesIO(blob), pd.Period("2014Q2"))
        self.assertEqual(len(result), 1102)
        self.assertEqual(details["usable_last"], 1101)
        self.assertEqual(details["exact_duplicates"], 1)
        self.assertEqual(details["conflicted_rows"], 2)
        self.assertEqual(details["missing_rank"], 1)
        self.assertIn("NA", result.symbol.tolist())
        self.assertNotIn("ZZZ", result.symbol.tolist())
        with self.assertRaises(ValueError):
            midas_io.reduce_file(io.BytesIO(blob), pd.Period("2014Q3"))

    def test_population_includes_missing_and_standardizes_by_date_size(self):
        from member_audit import compare, summarize
        grid = pd.DataFrame(dict(i=[50]*6+[51, 51], symbol=["X", "Y", "T", "S", "X.B", "Q", "Z", "Q"],
                                 term=[False, False, True, True, False, False, False, True]))
        cap = grid[["i", "symbol"]].assign(cap_rank=[10, 10, 10, 8, 10, -1, 10, 10])
        seen = grid.loc[[0, 2, 3, 4, 6], ["i", "symbol"]]
        daily = seen.assign(minutes=301, dv15=1000., close=14.)
        opening = seen.assign(o0=14., c14=[None, 15, 15, 15, 15])
        cells = summarize(grid, cap, daily, opening)
        self.assertEqual(cells.n.sum(), 8)
        out = compare(cells).set_index("field")
        self.assertEqual(out.at["first", "paired_former"], 3)
        self.assertEqual(out.at["first", "terminal_matched"], 2/3)
        self.assertEqual(out.at["early", "former_rate"], .5)
        self.assertEqual(out.at["early", "former_matched"], 2/3)
        self.assertEqual(out.at["decision", "former_matched"], 1/3)

    def test_roster_is_old_enough(self):
        current = pd.Period("2021Q1")
        prior = pd.Period("2020Q2")
        midas.frozen.cache_clear()
        with patch.object(midas, "last_names", return_value=(pd.Index(["SPY", "A", "B"]),
                          pd.Timestamp("2020-06-30"))) as read:
            self.assertListEqual(list(midas.frozen(current)[0]), ["A", "B"])
            read.assert_called_once_with(prior)
        midas.frozen.cache_clear()
        with patch.object(midas, "last_names", return_value=(pd.Index(["A"]), pd.Timestamp("2020-09-30"))):
            with self.assertRaises(AssertionError):
                midas.frozen(current)
        midas.frozen.cache_clear()

    def test_future_classification_only(self):
        day = pd.Timestamp("2023-02-28")
        after = pd.Timestamp("2023-08-28")
        a = pd.DataFrame(dict(date=[day]*3, symbol=["A", "B", "C"]))
        labels = pd.DataFrame(dict(date=[day, day, after, after], symbol=["A", "B", "A", "C"],
                                   stock=[True, False, False, True], cap_rank=[7, 2, 4, 8]))
        with patch.object(midas, "read_quarter", return_value=labels):
            checked = midas.labels(a)
        self.assertEqual(checked.kind.tolist(), ["stock", "other", "absent"])
        self.assertEqual(checked.later_kind.tolist(), ["other", "absent", "stock"])
        self.assertTrue(checked.later.eq(after).all())
        self.assertListEqual(checked.cap_rank.tolist(), [7, 2, -1])
        self.assertListEqual(a.columns.tolist(), ["date", "symbol"])

    def test_condition_on_actual_number_of_orders(self):
        # The second row is a miss. An executed order must not replace it.
        trips = np.array([[1., 1., 24.], [1., 0., 0.], [1., 1., -30.], [1., 1., 17.], [1., 1., 40.]])
        for k in range(1, len(trips)+1):
            for slots in [1, 3]:
                ranked, average = fixed_choices(trips[:k], slots)
                exact = [trips[list(rows)].sum(axis=0) for rows in combinations(range(k), min(slots, k))]
                np.testing.assert_array_equal(ranked, exact[0])
                np.testing.assert_allclose(average, np.mean(exact, axis=0))

    def test_score_envelope_both_signs(self):
        rng = np.random.default_rng(20261230)
        for n in range(6, 9):
            old = rng.normal(0., .05, size=(1200, n))
            v = np.std(old, axis=1, ddof=1)
            change = v+rng.uniform(-.002, .002, size=len(old))
            lo, hi = band(change, v)
            for _ in range(10):
                std = np.std(old + rng.uniform(-2*ERROR, 2*ERROR, old.shape), axis=1, ddof=1)
                shifted = (change+rng.uniform(-2*ERROR, 2*ERROR, v.shape))/std
                self.assertTrue((lo <= shifted).all() and (shifted <= hi).all())
            self.assertTrue(np.isfinite(lo).any() and np.isneginf(lo).any())

    def test_duplicate_eps_and_boundary(self):
        day = pd.DataFrame(dict(symbol=list("AABCD"), score=[3., 2., 2., 1.2, 1.1],
                              lo=[2.6, 1.95, 1.5, 1.17, 1.09], hi=[3.2, 2.2, 2.8, 1.25, 1.13]))
        selected, bounds = day_bound(day)
        self.assertEqual(selected, ("A", "B", "C"))
        self.assertEqual(bounds["uncertain"], 0)
        day.loc[4, "hi"] = 1.17
        self.assertEqual(day_bound(day)[1]["possible_entry"], 1)
        day.loc[3, "lo"] = -np.inf
        self.assertEqual(day_bound(day)[1]["possible_loss"], 1)
        lo, hi = band(.1, 0.)
        self.assertTrue(lo < 1 and hi >= 1)

    def test_minimum_and_cap_are_separate(self):
        for q, price, variable, floor in [
                (1, 23., .01, .22), (13, 30., .07, .93), (200, 30., 1., 0.),
                (301, 20., 1.51, 0.), (500, .20, 1., 0.)]:
            np.testing.assert_allclose(minimum(q, price), [variable, floor], atol=1e-10)

    def test_targeted_print_audit_does_not_change_fills(self):
        day = pd.Timestamp("2021-06-30")
        a = pd.DataFrame([dict(date=day, symbol="A", rule="X.65", window="validate", qty=40,
                                entry_min=16, exit_min=390, clock=385, gross_bp=10.,
                                notional=4000., outage=1)])
        key = ("A", "20210630")
        t0, t1 = START+60*16, START+60*385
        shared = {t0: [(100., 40)], t1+6: [(102., 15), (104., 24)], t1+22: [(100., 11)]}
        comp = evaluate({key: shared}, a).iloc[0]
        self.assertAlmostEqual(comp.gross_delta_bp, 290.)
        self.assertEqual(comp.exit_lag, 6)
        self.assertEqual((comp.enough12, comp.enough60), (0, 1))
        self.assertEqual(a.outage.iat[0], 1)
        self.assertEqual(a.exit_min.iat[0], 390)
        none = evaluate({key: {t1+60: [(100., 40)]}}, a).iloc[0]
        self.assertTrue(np.isnan(none.exit_only_usd) and np.isnan(none.replaced_usd))
        missing = evaluate({key: {t1: [(100., 40)]}}, a).iloc[0]
        self.assertTrue(np.isfinite(missing.exit_only_usd) and np.isnan(missing.replaced_usd))

    def test_persistence_cutoffs_and_ties(self):
        from selection_review import cohorts
        raw = pd.DataFrame(dict(rule=[f"V.{n:02}" for n in range(39)], active=20,
                                sharpe=1., later_gain=np.arange(39)))
        raw.loc[1, "active"] = 19
        raw.loc[2, "sharpe"] = np.nan
        original = cohorts(raw, "V")
        self.assertEqual(original.loc["V.00", "prior_rank"], 1.)
        self.assertEqual(original.loc["V.01", "sample"], "excluded")
        self.assertEqual(original.loc["V.02", "sample"], "excluded")
        self.assertEqual((original["sample"] == "top").sum(), 12)
        self.assertEqual((original["sample"] == "middle").sum(), 13)
        self.assertEqual((original["sample"] == "bottom").sum(), 12)
        self.assertEqual(original.loc["V.38", "sample"], "bottom")
        revised = raw.iloc[::-1].copy()
        revised["later_gain"] *= -1
        pd.testing.assert_frame_equal(original, cohorts(revised, "V"))

    def test_leadership_includes_later_inactive(self):
        from selection_review import compare
        g = pd.DataFrame(dict(rule=["b", "c", "a", "d", "f", "e"], family="B",
                              sort_period="develop", prior_rank=np.arange(1, 7),
                              sample=["top"]*2+["middle"]*2+["bottom"]*2))
        d = pd.DataFrame(np.tile([.02, .0, .003, .005, -.002, -.01], (100, 1)), columns=g.rule)
        a = pd.DataFrame(dict(active=(d != 0).sum(0), unresolved=0, gross=d.mean()*10000,
                              net=d.mean()*10000, commission=0., regulatory=0.,
                              slip=0., spread=0., outage_cost=0.))
        rows, tests = compare(g, "validate", d, a)
        self.assertEqual(rows[0]["no_trade"], 1)
        self.assertEqual(rows[0]["positive"], 1)
        self.assertAlmostEqual(tests[0]["daily_bp"], 100.)
        self.assertAlmostEqual(tests[1]["daily_bp"], 160.)

    def test_overnight_gap_keeps_missing_dates_and_distributions(self):
        from exit_risk import fund_gaps
        dates = pd.bdate_range("2022-10-03", periods=5)
        raw = pd.DataFrame(dict(open=[99., 99., 99., 92.4], close=[100., 100., 105., 90.],
                                 dividend=[.0, 1., 0., 0.]), index=dates[[0, 1, 3, 4]])
        result = fund_gaps({"ABC": raw}, dates)
        np.testing.assert_allclose(result.ABC, [0., np.nan, np.nan, -.12, np.nan], atol=1e-12)

    def test_unmatched_exits_do_not_become_zero(self):
        from exit_risk import summarize
        cases = pd.DataFrame(dict(window="validate", rule="M.sector", date=["2021-06-30", "2021-06-30"],
                                  core_missing=[0, 3], exit_lag=np.nan, exit_qty_met=0,
                                  exit_only_usd=np.nan, pnl=-5., estimated_gap_pct=np.nan, gap_usd=np.nan))
        seen = summarize(cases).iloc[0]
        self.assertEqual((seen.unconfirmed, seen.dates, seen.core_all_missing), (2, 1, 1))
        self.assertTrue(np.isnan(seen.repriced_delta_usd))
        self.assertTrue(np.isnan(seen.median_absolute_pct))


class FamilyKeys(unittest.TestCase):
    def test_expanded_correction_keeps_overlapping_references(self):
        old = pd.DataFrame(dict(rule=["M.QQQ", "M.QQQ"], family=["primary", "diagnostic"],
                                daily_bp=1., p=.02, p5=.02, p60=.02))
        rows = old.iloc[:1].assign(rule="X.midas", family="coverage", p=.01)
        both = midas.comparison(rows, old, 3, "level")
        np.testing.assert_allclose(both.p_holm_3, [.04, .04, .03])
        with self.assertRaises(AssertionError):
            midas.comparison(old.iloc[:1], old, 3, "level")


if __name__ == "__main__":
    unittest.main()
