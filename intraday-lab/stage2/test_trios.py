from itertools import product
import unittest

import numpy as np
import pandas as pd

from etf_trios import (CORE, NAMES, PROFILES, REFERENCE, Rosters, Tape, batch, champion,
                       cash_legs, pricing)
from fund_rules import FundPanel
from joint_inference import draws, family_test
from ledger import CAL, ETF_CLASS, Observation, Plan, PrintPair, TIER, costs, due, replay_days
from market import Bars
from trio_inference import maximum


class Baskets(unittest.TestCase):
    def test_calendar_and_names(self):
        r = Rosters.create()
        self.assertEqual(len(r.labels), 16_279)
        self.assertEqual(r.labels[r.core], REFERENCE)
        x = np.full((5, len(NAMES)), np.nan)
        i = [NAMES.index(s) for s in CORE]
        j = [NAMES.index(s) for s in ("DIA", "EEM", "EFA")]
        x[:3, i] = .01
        x[0, j] = .01
        x[1, j[2]] = .04
        x[2, j[0]] = -.09
        x[3, j] = .05
        x[4, i] = .01
        x[4, i[0]] = 0.
        orders = r.choose(x)
        np.testing.assert_array_equal(orders[:, r.core], [i[0], i[0], i[0], -1, -1])
        np.testing.assert_array_equal(orders[:, r.labels.index("replace.DIA-EEM-EFA")],
                                      [j[0], -1, -1, j[0], -1])
        np.testing.assert_array_equal(orders[:, r.labels.index("add.DIA-EEM-EFA")],
                                      [j[0], j[2], i[0], -1, -1])
        np.testing.assert_array_equal((orders[:, 9139:] != -1).sum(axis=1), [7140, 7140, 7140, 0, 0])

    def test_champion_tie_and_activity(self):
        names = ["replace.B", "replace.A", "add.Z", "add.X"]
        t = pd.DataFrame(dict(sharpe=[1., 1., -1., 5.], trades=[30, 20, 40, 19],
                              signals=50, total_pct=-2.))
        self.assertEqual(champion(names, t).basket.tolist(), ["add.Z", "replace.A"])

    def test_exit_and_late_clock(self):
        data = np.full((2, 390), np.nan)
        data[:, 59] = 15.
        data[:, 61] = 16.
        data[:, 65] = 17.
        data[:, 387] = 18.
        data[1, 389] = 19.
        dummy = np.full_like(data, 202.)
        b = Bars(data, data, data, data, dummy)
        pan = FundPanel(2, {s: b for s in NAMES}, {}, {}, pd.DataFrame())
        normal = pricing(pan, 0, False)
        late = pricing(pan, 0, True)
        np.testing.assert_equal(normal.cap, 10)
        np.testing.assert_equal(normal.buy, 16.)
        np.testing.assert_equal(normal.sell, 18.)
        np.testing.assert_equal(late.buy, 17.)
        np.testing.assert_array_equal(late.sell[:, 0], [18., 19.])
        np.testing.assert_array_equal(late.outage[:, -1], [True, False])


class IndependentCashChecks(unittest.TestCase):
    def test_fee_legs_against_single_orders(self):
        for size, name, gap, stress in product([1, 200, 201, 51999], ["core", "style", "industry"],
                                               [True, False], [True, False]):
            pair = PrintPair(492.57, 300, 503.04, 400, 390 if gap else 386)
            charge = slice(2, 4) if stress else slice(0, 2)
            price = sum(TIER[name][charge])*1e-4
            a = cash_legs(size, pair.buy, pair.sell, price, gap)
            b = costs(size, pair, "stress" if stress else "base", name)[:2]
            np.testing.assert_allclose(a, b, atol=1e-9, rtol=0.)

    def test_settlement_holiday_and_missing_entry(self):
        # The Friday proceeds cannot fund the entire next session (Columbus Day).
        days = np.flatnonzero((CAL.dates >= "2023-10-06") & (CAL.dates <= "2023-10-18"))
        self.assertGreater(due(False)[days[0]], days[1])
        n = len(days)
        t = (n, len(NAMES))
        ref = np.full(t, 100.)
        qty = np.full(t, 500)
        qty[2, :] = 26
        qty[3, :] = 0
        buy = ref.copy()
        buy[4, :] = np.nan
        buy[5, :] = 200.
        sell = ref+3.
        gap = np.zeros(t, dtype=bool)
        gap[1] = True
        tape = Tape(ref, qty, buy, sell, gap)
        symbols = ["SPY", "XLF", "EWJ"]
        fills = np.tile([NAMES.index(s) for s in symbols], (n, 1))
        fills[-1, :] = -1
        for profile in PROFILES:
            actual, r = batch(fills, tape, days, days[0], profile)
            for i, ticker in enumerate(symbols):
                sample = []
                for j, d in enumerate(days[:-1]):
                    p = Plan(d, ticker, 60, 61, 386, 100., qty[j, 0], group=ETF_CLASS[ticker])
                    def mark(m):
                        return PrintPair(buy[j, 0], 5e4, sell[j, 0], 5e4, 390 if gap[j, 0] else m)
                    sample.append(Observation(p, mark(386), mark(388)))
                book = replay_days(sample, 1, "base" if profile == "cheap" else profile,
                                   CAL.dates, days, due(False), uniform_tier="core" if profile == "cheap" else None)
                np.testing.assert_allclose(r[:, i], book.daily.ret, atol=1e-14)
                self.assertEqual(actual.missed.iloc[i], 3)
                self.assertEqual(actual.unresolved.iloc[i], 1)
                self.assertEqual(actual.trades.iloc[i], len(book.trades))


class BlockAccounting(unittest.TestCase):
    def test_single_max_across_both_questions(self):
        rng = np.random.default_rng(411)
        x = rng.normal(size=(33, 5))
        x[:, 2] = 0.
        x[:, 4] = x[:, 1]
        for width in (1, 3, 5):
            out, peaks = maximum(x, list("ABCDE"), 1, 6, 710, width)
            matrix = np.column_stack([x, x[:, [0, 2, 3, 4]]-x[:, [1]]])
            raw, sd = draws(matrix, 6, 710)
            check = family_test(matrix.mean(0), raw, sd)
            for design, corroboration in [("block_se_bp", "block_se_bp"), ("statistic", "statistic"),
                    ("adjusted_p", "maximum"), ("raw_p", "unadjusted"), ("lower_bp", "lower_bp"),
                    ("upper_bp", "upper_bp")]:
                np.testing.assert_allclose(out[design], check[corroboration], atol=1e-9)
            ok = sd > 0
            null = (raw[:, ok]-matrix.mean(0)[ok])/sd[ok]
            np.testing.assert_allclose(peaks.maximum, null.max(1), atol=1e-13)
            np.testing.assert_allclose(peaks.absolute, np.abs(null).max(1), atol=1e-13)
