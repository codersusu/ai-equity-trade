"""The cross-source comparison must not use current volume or change the union."""
import unittest
import numpy as np
import pandas as pd
import dollar_cross as dc


class TestDayAlignment(unittest.TestCase):
    def test_exclude_today_and_keep_unknowns(self):
        full = np.delete(np.arange(32), [4, 17])
        s = 24
        past = full[full < s][-20:]
        rows = pd.DataFrame(dict(i=[s]*4, date=[pd.Timestamp("2015-02-01")]*4, symbol=list("ABCD"),
                                 band=["low", "regular", "unknown", "low"]))
        minute, daily = [], []
        for symbol, days, other in zip(rows.symbol, [16, 20, 15, 20], [20, 15, 20, 16]):
            minute.extend((symbol, i, 20e6 if symbol == "B" else 19e6) for i in past[:days])
            daily.extend((symbol, i, 20e6) for i in past[-other:])
            minute.extend([(symbol, 4, 70e6), (symbol, s, 91e6)])
            daily.extend([(symbol, 17, 18e6), (symbol, s, 1e6)])
        a = pd.DataFrame(minute, columns=["symbol", "i", "dollars"])
        b = pd.DataFrame(daily, columns=["symbol", "i", "dollar"])
        q = dc.measure(rows, a, b, full)
        self.assertEqual(list(q.minute_count), [16, 20, 15, 20])
        self.assertEqual(list(q.daily_count), [20, 15, 20, 16])
        self.assertEqual(list(q.replacement), ["regular", "regular", "unknown", "regular"])
        self.assertEqual(list(q.same_daily), ["regular", "unknown", "unknown", "regular"])

    def test_distinct_lists_then_top_three(self):
        x = pd.DataFrame(dict(date=[pd.Timestamp("2015-02-01")]*5, rule=["N.up"]*5, symbol=list("ADCBE"),
            position=[1, 4, 3, 2, 5], band=["regular", "regular", "regular", "regular", "low"],
            replacement=["low", "regular", "regular", "regular", "regular"]))
        self.assertEqual(list(dc.plans(x, "N.up", "original", "minute").symbol), list("ABC"))
        self.assertEqual(list(dc.plans(x, "N.up", "original", "daily").symbol), list("BCD"))
        self.assertEqual(list(dc.plans(x, "N.up", "thin", "daily").symbol), list("A"))
