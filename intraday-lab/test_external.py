"""Small deterministic tests for the source exchange and Japanese costs."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
import pandas as pd

from japan_cost import FEATURES, TICKERS, read_month
from market import Calendar, Intent
from overlap import crossed, matched, quality, selections
from test_lab import fake


def fixture():
    b = fake(3,["A","B"])
    b.cal = Calendar(pd.DatetimeIndex(["2025-12-31","2026-01-02","2026-01-05"]),
                     np.ones(3,bool))
    return b


class TapeComparison(unittest.TestCase):
    def setUp(self):
        self.c, self.m = fixture(),fixture()
        self.a = Intent(1,"A",15,16,385,100.,cap=23)
        self.b = Intent(1,"B",15,16,385,100.,cap=40)

    def test_matched_minutes_only(self):
        a,b = self.c.bars["A"],self.m.bars["A"]
        a.volume[0,:]=2e9
        b.volume[1:,:]=2*a.volume[1:,:]
        a.close[1,2]=np.nan
        b.close[2,3]=np.nan
        a.volume[2,3]=2e9
        a.close[1,5]=101.
        row=quality(self.c,self.m).set_index("symbol").loc["A"]
        self.assertEqual((row.expected,row.matched,row.above25),(780,778,1))
        self.assertEqual(row.volume_C_over_M_pct,50)
        self.assertAlmostEqual(row.max_abs_bp,100)

    def test_orders_vs_rank(self):
        s=selections(self.c.cal,[self.a,self.b],[self.b,self.a])
        self.assertEqual(list(s.intersection),[2,0])
        self.assertEqual(list(s.union),[2,0])
        self.assertEqual(list(s.identical_set),[True,False])
        self.assertEqual(list(s.identical_rank),[False,False])
        with self.assertRaises(ValueError):
            selections(self.c.cal,[self.a,self.a],[])

    def test_crossed_source_keeps_intent_and_missing_orders(self):
        self.m.bars["A"].open[1,16]=101.
        self.m.bars["B"].open[1,16]=np.nan
        books={"C":self.c,"M":self.m}
        instructions={"C":[self.a,self.b],"M":[self.a]}
        r,days,ledgers=crossed(books,instructions)
        self.assertEqual(list(r.trades),[2,1,1,1])
        self.assertEqual(list(r.missed),[0,1,0,0])
        self.assertEqual(list(days.groupby(["signal","fill"]).size()),[2]*4)
        match=matched(ledgers)
        self.assertEqual(list(match.C_qty),[23,23])
        self.assertEqual(list(match.M_qty),[23,23])
        self.assertAlmostEqual(match.abs_buy_bp.iloc[0],1e4/101)
        self.assertEqual(list(match.abs_sell_bp),[0.,0.])


class JPX(unittest.TestCase):
    def write(self,path,month="202402",change=False):
        stamp = (datetime.strptime(month,"%Y%m") - datetime(1899,12,30)).days
        fields = ["Code"]+[name for name,_ in FEATURES.values()]
        if change:
            fields[-1]="Different order size"
        ss="<sst>"+"".join("<si><t>"+v+"</t></si>" for v in fields)+"</sst>"
        rows={4:{"C":stamp},6:{"B":"$0"},7:{k:f"${i+1}" for i,k in enumerate(FEATURES)}}
        for i,symbol in enumerate(TICKERS):
            rows[8+i]={"B":symbol,"G":11000,"L":.5,"S":900,"T":700,"V":1+i,"W":2+i}
        body=[]
        for i,rec in rows.items():
            body.append(f'<row r="{i}">')
            for k,v in rec.items():
                ref=str(v).startswith("$")
                attr=' t="s"' if ref else ""
                body.append(f'<c r="{k}{i}"{attr}><v>{str(v).lstrip("$")}</v></c>')
            body.append("</row>")
        with ZipFile(path,"w") as archive:
            archive.writestr("xl/sharedStrings.xml",ss)
            archive.writestr("xl/worksheets/sheet1.xml","<worksheet>"+"".join(body)+"</worksheet>")

    def test_notional_and_period_validation(self):
        with TemporaryDirectory() as out:
            f=Path(out)/"jpx_202402.xlsx"
            self.write(f)
            items=read_month(f)
            self.assertEqual([x["roundtrip_10m_bp"] for x in items],[3,5,7])
            self.write(f,change=True)
            with self.assertRaises(ValueError):
                read_month(f)
            self.write(f,month="202401")
            with self.assertRaises(ValueError):
                read_month(f)


if __name__=="__main__":
    unittest.main()
