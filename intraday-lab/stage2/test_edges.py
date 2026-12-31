"""Synthetic tests for the post-selection earnings-gap stress checks."""
import unittest

import numpy as np
import pandas as pd

from gap_edges import LIMITS, envelope, pick


class Edges(unittest.TestCase):
    def make(self):
        g = pd.DataFrame(dict(i=[0]*8, symbol=list("DABCZYXW"), rv=[2, 2, 2, 2, 1.5, 2.5, 4, 9],
                              gap=[.02, .02, .20, .15, .02, .21, .03, .04],
                              early=[.0025, .003, .003, .003, .02, .04, 0, -.0025]))
        return g.assign(sec=True, accession="release")

    def selection(self, g, key):
        e = envelope(g, pd.to_datetime(["2025-01-03"]))
        return "".join(e.loc[pick(e.assign(future=np.arange(len(e))), key)].symbol)

    def test_one_change(self):
        self.assertEqual(len(LIMITS), 9)
        for label, x in LIMITS.items():
            n = sum(a != b for a, b in zip(x, LIMITS["original"], strict=True))
            self.assertEqual(n, int(label != "original"))

    def test_boundaries_and_order(self):
        g = self.make()
        for k, s in [("original", "ABC"), ("hi25", "YAB"), ("vol2.5", ""), ("hi15", "ACD"),
                     ("lo3", "BC"), ("drift-25", "XAB")]:
            self.assertEqual(self.selection(g, k), s)
            self.assertEqual(self.selection(g.assign(gap=-g.gap), k), s)
        self.assertEqual(self.selection(g.iloc[[0, 3]], "drift25"), "C")
        self.assertEqual(self.selection(g.iloc[[2, 4]], "vol1.5"), "BZ")

    def test_no_relaxation_of_membership_or_disclosure(self):
        g = self.make()
        g.loc[1, "accession"] = None
        g.loc[2, "sec"] = False
        for label in LIMITS:
            self.assertFalse(set(self.selection(g, label)) & set("ABW"))

    def test_timing(self):
        g = self.make()
        h = g.sample(frac=1, random_state=72).assign(o16=500., x385=1.)
        for label in LIMITS:
            self.assertEqual(self.selection(g, label), self.selection(h, label))


if __name__ == "__main__":
    unittest.main()
