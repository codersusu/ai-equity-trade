"""Audit direction, timing and matched-date construction."""
from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

from index_routes import same_day
from notices import check_route


class TransferEvidenceTests(unittest.TestCase):
    def test_promotion_requires_opposing_deletion(self):
        text = "S&P 500 Addition Company XYZ. S&P MidCap 400 Deletion Company XYZ."
        args = dict(symbol="XYZ", mentions=2, mention=2, evidence="table", route="mid400")
        check_route(text, SimpleNamespace(side="add", **args))
        with self.assertRaises(AssertionError):
            check_route(text, SimpleNamespace(side="drop", **args))
        with self.assertRaises(AssertionError):
            check_route(text, SimpleNamespace(side="add", **(args | {"mention": 1})))

    def test_missing_prices_do_not_remove_the_pair_date(self):
        rows = pd.DataFrame(dict(window="develop", side=["add"]*6+["drop"],
                        date=["A", "B", "B", "C", "C", "C", "A"],
                        route=["mid400", "mid400", "not_stated", "small600", "mid400",
                               "not_stated", "not_stated"],
                        nine_L=[1., 0., 2., np.nan, 2., 1., 8.], o331_bp=[1., np.nan, 4., 1., 3., 5., .2]))
        rows["residual_bp"] = rows.o331_bp-.3
        paired = same_day(rows).set_index("date")
        self.assertEqual(list(paired.index), ["B", "C"])
        self.assertTrue(np.isnan(paired.at["B", "gap_price"]))
        self.assertEqual(paired.at["B", "gap_fund"], -2.)
        self.assertAlmostEqual(paired.at["C", "gap_price"], -3.)
        self.assertEqual(paired.at["C", "gap_fund"], 1.)
