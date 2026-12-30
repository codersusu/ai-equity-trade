"""Offline fixtures for archive membership, execution and accounting."""
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
import pandas as pd

from account import BASE, economics, replay
from history import (Tape, fund_audit, membership, month_bars, past_and_present, tail)
from market import Calendar, Fill, Intent, FUNDS
from participation import execute, participate
from test_lab import fake
from transfer import funds, high


class ArchiveInput(unittest.TestCase):
    def test_change_at_open(self):
        dates = pd.bdate_range("2015-03-19",periods=3)
        common = [f"A{k:03}" for k in range(499)]
        with TemporaryDirectory() as temp:
            path = Path(temp)
            before, after = common+["OLD"],common+["NEW"]
            pd.DataFrame(dict(date=["2015-03-02","2015-03-20"],
                              tickers=[",".join(before),",".join(after)])).to_csv(
                path/"sp500-changes.csv",index=False)
            frame = pd.DataFrame(dict(ticker=before+["NEW"],company=before+["NEW"],
                                       start_date=["2015-03-02"]*500+["2015-03-20"],
                                       end_date=[""]*499+["2015-03-20",""]))
            frame.to_csv(path/"sp500-intervals.csv",index=False)
            with patch("history.RAW",path):
                labels = membership(dates)
                self.assertEqual(list(labels.OLD),[True,False,False])
                self.assertEqual(list(labels.NEW),[False,True,True])
                frame.loc[499,"end_date"]="2015-03-23"
                frame.to_csv(path/"sp500-intervals.csv",index=False)
                with self.assertRaises(ValueError):
                    membership(dates)

    def test_empty_reference_month_is_not_a_zero_difference(self):
        import warnings
        book = fake(3, FUNDS)
        daily = pd.DataFrame(dict(open=100.,close=100.,volume=10000), index=book.cal.dates)
        reference = pd.DataFrame(np.nan, index=book.cal.dates, columns=range(390))
        with patch("sources.yahoo", return_value=daily), warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            report = fund_audit(book.cal, "2016-08", book.bars, reference)
        row = next(r for r in report if r["symbol"] == "SPY")
        self.assertEqual(row["minute_overlap"], 0)
        self.assertTrue(np.isnan(row["minute_median_abs_bp"]))
        self.assertTrue(np.isnan(row["minute_p99_abs_bp"]))

    def test_mask_and_quarantine(self):
        cal=fake(3).cal
        flags=pd.DataFrame(dict(A=[True,False,True]),index=cal.dates)
        t=cal.dates[[0,0,0,0,0,1,2]]+pd.to_timedelta([570,570,571,571,572,570,570],unit="m")
        frame=pd.DataFrame(dict(ticker="A",open=10.,high=12.,low=10.,
                                close=[11.,11.,11.,10.,11.,11.,11.],volume=[200,200,30,40,0,20,20]),index=t)
        bars,q,n=month_bars(frame,cal,flags)
        self.assertEqual(n["A"],(2,2,2))
        self.assertEqual([q[k] for k in ["duplicate_rows","conflict_rows","invalid"]],[1,2,1])
        self.assertTrue(np.isnan(bars["A"].open[1]).all())
        self.assertTrue(np.isnan(bars["A"].open[0,1]))

    def test_membership_history_not_filled(self):
        book=fake(23)
        book.cal.full[6]=False
        book.bars["SPY"].close[:,0]=np.arange(23)
        past=tail(book.cal,book.bars)
        self.assertEqual(len(past[0].dates),20)
        self.assertNotIn(6,past[1]["SPY"].close[:,0])
        more=fake(2,["SPY","NEW"])
        extra=Calendar(pd.bdate_range("2023-04-04",periods=2),np.ones(2,bool))
        _,z,n=past_and_present(past,extra,more.bars)
        self.assertEqual(n,20)
        self.assertTrue(np.isnan(z["NEW"].close[:20]).all())
        self.assertEqual(z["NEW"].open[20,0],100)

    def test_no_shift_into_entry(self):
        book=fake(3,FUNDS)
        for z in book.bars.values():
            z.close[:,59]=101
        book.bars["QQQ"].close[:,59]=103
        book.bars["QQQ"].close[1,0]=103
        book.bars["SPY"].close[2,59]=np.nan
        with patch("transfer.prior_and_close",return_value=(np.full(3,100.),None)):
            result=funds(book)["T.S"]
            self.assertEqual(len(result),1)
            o=result[0]
            self.assertEqual((o.symbol,o.decide,o.entry,o.exit),("QQQ",60,61,386))
            for z in book.bars.values():
                z.close[:,60:]=1e6
                z.open[:,60:]=np.nan
            self.assertEqual(funds(book)["T.S"],result)

    def test_first_thirty_only(self):
        b=fake(3).bars["SPY"]
        b.high[0,29]=101
        b.high[1,30]=120
        b.high[2,29]=120
        b.low[2,0]=np.nan
        self.assertEqual(list(high(b)),[True,False,False])

    def test_sparse_copy_and_unobservable_exit(self):
        book=fake(2)
        b=book.bars["SPY"]
        b.open[1,385:]=np.nan
        b.open[1,16]=102
        tape=Tape(book.cal)
        tape.add(1,"SPY",b,1)
        b.open[1,16]=87
        o=Intent(1,"SPY",15,16,385,100)
        self.assertEqual(tape.fill(o,True,"base").price,102)
        last=tape.fill(o,False,"base")
        self.assertEqual((last.price,last.second,last.outage),(102,23400,True))
        x=replay(tape,[o],book.cal.dates[0],book.cal.dates[1],slots=3,detail=True)
        self.assertEqual(x.trades.outage.sum(),1)
        self.assertLess(x.trades.net_bp.iloc[0],-50)


class Participation(unittest.TestCase):
    def setUp(self):
        self.book=fake(1,["A"])
        self.b=self.book.bars["A"]
        self.o=Intent(0,"A",15,16,385,100,cap=100)
        self.b.volume[0,16]=3500
        self.b.volume[0,385:]=[1000,1100,1500,2000,500]

    def test_partial_two_sided_and_commissions(self):
        r=execute(self.book,self.o,10000,False)
        self.assertEqual((r["requested"],r["bought"],r["sold"],r["exit_tickets"]),(90,35,35,3))
        p=Fill(100.,960)
        debit=economics(35,p,p,BASE,True)[0]
        credit=sum(economics(q,p,p,BASE,True)[1] for q in (10,11,14))
        self.assertAlmostEqual(r["pnl"],credit-debit,7)
        self.assertEqual(r["residual"],0)

    def test_no_retroactive_filter(self):
        initial=execute(self.book,self.o,10000,False)
        self.b.volume[0,385:]=0
        last=execute(self.book,self.o,10000,False)
        self.assertEqual(initial["debit"],last["debit"])
        self.assertEqual((last["sold"],last["residual"]),(0,35))
        self.assertLess(last["pnl"],-175)
        self.b.volume[0,16]=99
        no=execute(self.book,self.o,10000,False)
        self.assertEqual((no["bought"],no["pnl"]),(0,0))

    def test_worst_quote_and_cash(self):
        self.b.high[0,16]=102
        self.b.low[0,385:]=98
        day=self.book.cal.dates[0]
        usual,t=participate(self.book,[self.o],day,day)
        worst,w=participate(self.book,[self.o],day,day,True)
        self.assertEqual(usual.fills.iloc[0],1)
        self.assertAlmostEqual(usual.ret.iloc[0]*30000,t.pnl.sum())
        self.assertLess(worst.ret.iloc[0],usual.ret.iloc[0])
        self.assertEqual(t.requested.sum(),w.requested.sum())


if __name__=="__main__":
    unittest.main()
