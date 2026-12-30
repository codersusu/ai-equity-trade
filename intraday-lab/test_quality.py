"""Integrity checks on pairing, quote clocks and mixed venues."""
import unittest
import numpy as np
import pandas as pd

from cycle_history import monthly
from quotes import estimate, observed


class CalendarMatches(unittest.TestCase):
    def test_partial_and_nonobserved_months(self):
        dates=pd.bdate_range("2026-01-01","2026-03-31")
        calendar=np.ones(len(dates),bool)
        turn=dates.day<=4
        ret=turn.astype(float)/100
        ret[dates=="2026-02-20"]=np.nan
        select=dates<"2026-03-31"
        vals=monthly(dates,turn,calendar,ret,select)
        self.assertEqual(list(vals.month),["2026-01"])
        self.assertEqual(vals.diff_bp.iloc[0],100)
        calendar[dates=="2026-02-20"]=False
        vals=monthly(dates,turn,calendar,ret,select)
        self.assertEqual(list(vals.month),["2026-01","2026-02"])


class TickClock(unittest.TestCase):
    def test_quote_clock_and_signed_crossing(self):
        # The 315-second trade has a crossed quote. Keep the first of
        # two observations at 317, not the one with a lower purchase ask.
        data=pd.DataFrame(dict(date="2026-11-30",second=[314,315,317,317,23115],
                               bid=[99,101,99,100,98],ask=[101,99,101,100,102],
                               trade=[100,100,100,100,100],mid=100.,outside=False))
        data["spread_bp"]=(data.ask-data.bid)*100
        selected=observed(data)
        self.assertEqual(selected["09:35:15"].ask,101)
        clocks,pairs=estimate("TEST",data)
        time=next(x for x in clocks if x["slot"]=="09:35:15")
        self.assertEqual(time["wait_s"],2)
        record=next(x for x in pairs if x["first"]=="09:35:15")
        self.assertAlmostEqual(record["two_half_spreads_bp"],300)
        self.assertAlmostEqual(record["print_to_cross_bp"],300)
        self.assertEqual(len(pairs),1)

    def test_no_forward_day_fill(self):
        empty=pd.DataFrame(columns=["second","bid","ask"])
        self.assertEqual(observed(empty),{})
        early=pd.DataFrame(dict(second=[23114],bid=[100],ask=[101]))
        self.assertNotIn("15:55:15",observed(early))


if __name__=="__main__":
    unittest.main()
