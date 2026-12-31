"""Synthetic counterfactuals for issuer pool membership and account attribution."""
import unittest

import numpy as np
import pandas as pd

from news_pools import attach, explain, rank, PRINTS


class Roster(unittest.TestCase):
    @staticmethod
    def names():
        data = pd.DataFrame(dict(i=0, symbol=list("ABCDEF"), o0=11, c14=12., cap15=100,
            gap=.06, rv=[5., 4., 4., 3., 10., 11.], breakout=True, rich=True,
            liquidity=[20e6, 21e6, 30e6, 26e6, 19.9e6, np.nan],
            cik=[1, 2, 3, 4, 5, 6], sic=5300, sp=[True, False, True, False, False, False],
            accession=["q"+str(k) for k in range(6)]))
        return data

    def test_partition_reranks_before_selection(self):
        df = self.names()
        choice = {pool: t for (rule, pool), t, _ in rank(df) if rule == "N.up"}
        for pool, names in dict(original="ABC", member="AC", outside="BD", thin="E", union="EAB").items():
            self.assertEqual(choice[pool].symbol.tolist(), list(names))
        self.assertEqual(choice["outside"].also_original.tolist(), [True, False])
        self.assertEqual(choice["union"].also_original.tolist(), [False, True, True])

    def test_lost_exit_or_open_cannot_change_selection(self):
        df = self.names()
        marks = pd.DataFrame(1., index=df.index, columns=PRINTS)
        marks.loc[1, "o16"] = np.nan
        marks.loc[0, "t385"] = 390
        name, chosen, _ = next(rank(df))
        plans = list(attach(chosen, marks, name[0]))
        self.assertEqual([x.plan.symbol for x in plans], list("ABC"))
        self.assertTrue(np.isnan(plans[1].base.buy))
        self.assertEqual(plans[0].base.sold, 390.)

    def test_news_and_liquidity(self):
        data = self.names()
        data.loc[0, "accession"] = None
        data.loc[1, "rich"] = False
        data.loc[2, "cik"] = 0
        data.loc[3, "sic"] = 0
        data.loc[4, "gap"] = -.02
        result = {rule: t.symbol.tolist() for (rule, p), t, _ in rank(data) if p == "union"}
        self.assertEqual(result, {"N.up": [], "N.down": ["E"], "N.break": ["E"], "X.sec": ["E", "A"]})

    def test_resize_add_drop(self):
        first = pd.DataFrame(dict(date=[0, 0], symbol=list("AB"), contribution=[.01, -.02]))
        second = pd.DataFrame(dict(date=[0, 0], symbol=list("AC"), contribution=[.02, .03]))
        diff = explain(first, second, pd.Series([-.01, 0.]), pd.Series([.05, 0.]))
        self.assertEqual((diff["paired"], diff["gained"], diff["lost"]), (1, 1, 1))
        np.testing.assert_allclose([diff[f+"_bp"] for f in ["resized", "new", "removed", "difference"]],
                                   [50., 150., 100., 300.])

    def test_empty_pool_keeps_cash_days(self):
        data = self.names()
        empty = [x for x in rank(data) if x[0] == ("N.down", "thin")]
        self.assertEqual(len(empty), 1)
        _, trades, counts = empty[0]
        self.assertTrue(trades.empty)
        self.assertEqual((counts["active"], counts["orders"], counts["candidates"]), (0, 0, 0))
        prior = pd.DataFrame(dict(date=[0], symbol=["Z"], contribution=[.01]))
        y = pd.Series([.01, 0.])
        row = explain(prior, prior.iloc[:0], y, y*0.)
        self.assertEqual((row["paired"], row["gained"], row["lost"]), (0, 0, 1))
        self.assertAlmostEqual(row["difference_bp"], -50.)


if __name__ == "__main__":
    unittest.main()
