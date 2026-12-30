import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from audit import holdings
from audit.sources import REFERENCE


class ReportingTests(unittest.TestCase):
    def test_correct_date_and_fund_required(self):
        # The fiscal year end and holding date are deliberately different.
        sample = """<root xmlns="urn:qa">
        <submissionType>NPORT-P</submissionType>
        <genInfo><regCik>02</regCik><seriesId>S1</seriesId>
        <repPdDate>2019-12-31</repPdDate><repPdEnd>2020-09-30</repPdEnd></genInfo>
        <invstOrSec><assetCat>EC</assetCat><payoffProfile>Long</payoffProfile></invstOrSec>
        <invstOrSec><assetCat>EC</assetCat><payoffProfile>Short</payoffProfile></invstOrSec>
        <invstOrSec><assetCat>DBT</assetCat><payoffProfile>Long</payoffProfile></invstOrSec>
        </root>"""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "filing.xml"
            p.write_text(sample)
            self.assertEqual(len(holdings.extract(p, 2, "S1", "2019-12-31")), 1)
            with self.assertRaises(ValueError):
                holdings.extract(p, 2, "S1", "2020-09-30")
            with self.assertRaises(ValueError):
                holdings.extract(p, 2, "S2", "2019-12-31")

    def test_missing_isin_and_collisions_are_not_counted_as_one(self):
        row = ET.fromstring(
            '<x><identifiers><isin value="ZZ1111000000"/></identifiers><pctVal>0.1</pctVal></x>'
        )
        missing = ET.fromstring("<x><cusip>000000000</cusip></x>")
        self.assertEqual(holdings.id_map([row, missing]), {"ZZ1111000000": Decimal("0.1")})
        with self.assertRaises(ValueError):
            holdings.id_map([row, row])

    def test_valuation_units(self):
        x = ET.fromstring(
            "<x><units>NS</units><curCd>USD</curCd><balance>8</balance><valUSD>400</valUSD></x>"
        )
        self.assertEqual(holdings.price(x), Decimal(50))
        x.find("curCd").text = "JPY"
        self.assertIsNone(holdings.price(x))
        x.find("curCd").text = "USD"
        x.find("balance").text = "0"
        self.assertIsNone(holdings.price(x))

    def test_one_slot_uses_the_stated_budget(self):
        out = holdings.lot_screen([Decimal("33.33"), Decimal("33.34"), Decimal(250)])
        self.assertEqual(out["over_one_equal_slot"], {"1000": 2, "10000": 0, "100000": 0})
        self.assertEqual(out["median_unused_slot_pct"]["1000"], "100.0000")
        with self.assertRaises(ValueError):
            holdings.lot_screen([Decimal(-1)])

    def test_fund_observation_dates_are_not_acceptance_dates(self):
        checks = json.loads(REFERENCE.read_bytes())["checks"]["fund_disclosures"]
        q = "2019-09-30"
        for label in ("spy", "voo", "vti"):
            event = checks["by_fund"][label][q]
            self.assertTrue(event["contains_celgene"])
            self.assertGreater(event["acceptance_lag_days"], 0)
            d = event["acceptance_minus_celgene_final_session_days"]
            self.assertTrue(d < 0 if label == "spy" else d > 0)
