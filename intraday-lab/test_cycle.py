"""Calendar boundaries, incomplete information and multi-leg cash tests."""
from unittest.mock import patch
import unittest
import numpy as np
import pandas as pd

from account import replay
from controls import baskets
from cycle import components, orders, turn
from market import Calendar, FUNDS, Intent
from test_lab import fake


class CycleTests(unittest.TestCase):
    def test_calendar_not_sample_boundaries(self):
        dates=pd.to_datetime(["2024-01-19","2024-01-31","2024-02-01","2024-02-05",
                              "2024-02-06","2024-07-03","2024-07-05","2024-11-29",
                              "2026-12-22"])
        self.assertEqual(list(turn(dates)),[False,True,True,True,False,True,False,True,False])
        with self.assertRaises(ValueError):
            turn(pd.to_datetime(["2024-07-04"]))

    def test_skip_not_move_short_day_and_signal_lag(self):
        b=fake(2)
        b.cal.full[0]=False
        b.bars["SPY"].close[:,3]=100
        b.bars["SPY"].close[:,4]=200
        pool=orders(b,"A","SPY")
        self.assertEqual(pool,[Intent(1,"SPY",4,5,385,100)])

    def test_dividend_is_not_an_overnight_loss(self):
        dates=pd.to_datetime(["2024-01-30","2024-01-31"])
        daily=pd.DataFrame(dict(open=[99.,99.],high=105.,low=95.,close=[100.,102.],
                                dividend=[0.,1.],split=1.,volume=10000),index=dates)
        cal=Calendar(dates,np.ones(2,bool))
        with patch("cycle.yahoo",return_value=daily):
            test=components("SPY",cal,np.array([False,True]))
        self.assertEqual(test["gap_bp"],0)
        self.assertAlmostEqual(test["intraday_bp"],3/99*1e4)
        self.assertAlmostEqual(test["day_contribution_bp"],test["close_close_bp"])

    def test_incomplete_group_and_fee_minimums(self):
        book=fake(3,FUNDS)
        def observation(symbol,minute):
            if minute==1:
                return np.array([100.,100.,100.])
            return np.array([101.,101.,101.]) if symbol!="IWM" else np.array([101.,100.,np.nan])
        book.prior=observation
        sets=baskets(book)
        self.assertEqual([o.day for o in sets["all"]],[0]*3+[1]*3)
        self.assertEqual([o.day for o in sets["same"]],[0]*3)
        t=replay(book,sets["same"],*book.cal.dates[[0,-1]],slots=3,stock=False).trades
        self.assertEqual(t.commission.sum(),6)
        np.testing.assert_allclose(t.spread/t.notional,1.e-4)
        np.testing.assert_allclose(t.slip/t.notional,1.e-4)


if __name__=="__main__":
    unittest.main()
