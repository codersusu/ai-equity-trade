"""Guard the after-the-fact inventory review against common look-ahead errors."""
from types import SimpleNamespace
import unittest

import pandas as pd

from passive_io import parse, source
from passive import summary


class PassiveAudit(unittest.TestCase):
    def test_calendar(self):
        src = source()
        self.assertEqual(len(src[src.form.eq("NPORT-P")]), 81)
        self.assertEqual(src.period.eq("2022-12-30").sum(), 2)
        self.assertEqual(src.form.eq("NPORT-P/A").sum(), 1)

    def test_statement_period_and_position_counter(self):
        stub = """<edgarSubmission xmlns="http://www.sec.gov/edgar/nport">
            <headerData><submissionType>NPORT-P</submissionType></headerData>
            <formData><genInfo><seriesId>S000004310</seriesId><regCik>0001100663</regCik>
            <repPdEnd>2023-03-31</repPdEnd><repPdDate>2022-12-30</repPdDate></genInfo>
            <fundInfo><netAssets>300000</netAssets></fundInfo>
            <invstOrSecs><invstOrSec><assetCat>STIV</assetCat></invstOrSec>"""
        equity = """<invstOrSec><assetCat>EC</assetCat><payoffProfile>Long</payoffProfile>
            <identifiers><isin value="ZZ0123456789"/></identifiers>
            <units>NS</units><balance>500</balance><valUSD>1000</valUSD><curCd>USD</curCd>
            <name>Example Co</name><title>Common Stock</title></invstOrSec>"""
        data = (stub+300*equity+"</invstOrSecs></formData></edgarSubmission>").encode()
        record = SimpleNamespace(form="NPORT-P", fund="IVV", accession="sample",
                                 series="S000004310", period="2022-12-30")
        t, checks = parse(data, record)
        self.assertEqual((checks["rows"], checks["equity"]), (301, 300))
        self.assertEqual(t.line.iloc[0], 2)
        self.assertEqual(checks["period"], "2022-12-30")
        self.assertTrue(t.period.eq("2022-12-31").all())
        record.period = "2023-03-31"
        with self.assertRaises(AssertionError):
            parse(data, record)

    def test_rank_diagnostic_analyzes_partial_support(self):
        rows = [dict(side="drop", window="validate", priced=int(i < 12), offset=int(i < 2),
                     opposite_mid=int(i < 2), opposite_small=0, status="removed", large_L=1.,
                     net_usd=i-3, other_L=i-4., net_L=i-3., tail10_ratio=8-i, at1600_ratio=i,
                     signed_bp=i if i < 9 else None) for i in range(13)]
        out = summary(pd.DataFrame(rows))
        item = out[out.window.eq("validate") & out.side.eq("drop")].iloc[0]
        self.assertEqual((item.events, item.priced, item.offset, item.opposite_net), (13, 12, 2, 3))
        self.assertAlmostEqual(item.tail10_rho, -1.)
        self.assertAlmostEqual(item.at1600_rho, 1.)
        self.assertEqual(item.signed_n, 9)
        self.assertTrue(pd.isna(item.signed_rho))


    def test_calendar_offsets_and_duplicate_share_classes(self):
        from manager_check import dates, crosswalk
        self.assertEqual(dates("VOO", "2024-06-03"), ("2024-03-31", "2024-06-30"))
        self.assertEqual(dates("IVOO", "2024-06-03"), ("2024-05-31", "2024-08-31"))
        self.assertEqual(dates("VIOO", "2024-05-31"), ("2024-02-29", "2024-05-31"))
        t = pd.DataFrame([dict(fund="VOO", period="2024-06-30", security=i, domestic=d, shares=q)
                          for i, d, q in [("A", "B", 3.), ("A", "B", 1.), ("", "F", 5.)]])
        get = crosswalk(t)
        def number(i, d):
            return get("VOO", "2024-06-30", SimpleNamespace(security=i, domestic=d))
        self.assertEqual(number("A", "B"), (4., 0))
        self.assertEqual(number("X", "B"), (0., 0))
        self.assertEqual(number("Y", "F"), (5., 1))
