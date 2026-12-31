"""Separate full-day completeness, opening eligibility and observed capacity."""
import unittest

import numpy as np
import pandas as pd

from opening_capacity import broad, ranked, top


class SizeAndHistory(unittest.TestCase):
    def setUp(self):
        symbols = list("ABCDEFXZ")
        self.grid = pd.DataFrame(dict(i=0, symbol=symbols, rich=True, gap=.05, early=.02, breakout=True,
                cik=22, sic=3200, c14=100., cap15=[90, 90, 89, 11, 90, 90, 90, 90],
                rv=[10, 4, 6, 9, 5, 3, 1, 200], accession="report",
                liquidity=[np.nan, 40e6, 20e6, 20e6, 4e6, 30e6, np.nan, np.nan]))
        self.grid.loc[7, "cik"] = 0
        self.grid["sec"] = self.grid.liquidity.ge(20e6) & self.grid.cik.gt(0)
        self.days = pd.DatetimeIndex(["2025-01-03"])

    def test_population_and_cash_reference(self):
        g = broad(self.grid, self.days)
        y = ranked(g, "N.up")
        self.assertEqual(y.symbol.tolist(), list("ADCEBF"))
        self.assertEqual(y.band.to_list(), ["unknown", "regular", "regular", "low", "regular", "regular"])
        for key, names in dict(original="DCB", opening="ADC", capacity="BF", combined="AEB").items():
            self.assertEqual(g.loc[top(y, key)].symbol.tolist(), list(names))

    def test_dollars_and_issuer_scope(self):
        t = self.grid.drop(columns=["rich"]).assign(ready=True, issuer_ok=self.grid.cik.gt(0), dv15=500000.)
        t.loc[0, "dv15"] = 499999.
        t.loc[1, "accession"] = None
        t.loc[3, "c14"] = 9100.
        g = broad(t, self.days)
        y = ranked(g, "X.sec")
        self.assertEqual(y.symbol.tolist(), list("DCEBF"))
        self.assertEqual(g.loc[top(y, "combined")].symbol.tolist(), list("EBF"))
        self.assertEqual(g.loc[top(ranked(g, "N.up"), "combined")].symbol.tolist(), list("EF"))

    def test_executable_quotes_do_not_enter_the_rank(self):
        t = self.grid.assign(o16=np.nan, x385=1., v16=0)
        modes = ("opening", "combined", "capacity", "original")
        for a in modes:
            x = broad(t, self.days)
            y = broad(self.grid.assign(o16=1., x385=600.), self.days)
            self.assertTrue(top(ranked(x, "N.break"), a).equals(top(ranked(y, "N.break"), a)))


if __name__ == "__main__":
    unittest.main()
