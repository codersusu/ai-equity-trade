import json
from unittest import TestCase
from xml.etree import ElementTree as ET

from audit import holdings_accounting as acct
from audit import holdings_snapshots as snap
from audit.sources import digest


class Annual(TestCase):
    def test_numeric_columns_keep_dashes_and_parentheses(self):
        self.assertEqual(acct.amounts("Old (32,000 ) — $ 15", "Old", 3), [-32000, None, 15])
        with self.assertRaises(ValueError):
            acct.amounts("Old (32,000 ) — $ 15", "Old", 2)
        with self.assertRaises(ValueError):
            acct.amounts("Old (32,000 ) — $ 15", "New", 3)

    def test_rounding_envelope_is_outward(self):
        self.assertEqual(acct.implied_range(100, 50), [198, 203])
        for arg in ((-100, 50), (100, 0)):
            with self.assertRaises(ValueError):
                acct.implied_range(*arg)

    def test_never_include_in_kind_in_the_reported_numerator(self):
        item = acct.reconcile(
            50, "0.1", [300, 100], [500, 20], [30, -15, 15, 20], [90, -40, 50], [1]
        )
        self.assertEqual(item["shares"]["inferred_start"], 5)
        self.assertEqual(item["conditional_average_portfolio_usd"], [198, 203])

    def test_asset_and_unit_signs(self):
        for shares, money in [
            ([8, -2, 7, 9], [41, -20, 21]),
            ([8, -2, 6, 9], [41, -20, 22]),
            ([8, 2, 10, 99], [41, -20, 21]),
            ([8, -2, 6, 5], [41, -20, 21]),
        ]:
            with self.assertRaises(ValueError):
                acct.reconcile(10, "0.1", [2, 3], [40, 50], shares, money, [0])


def report(isin="US0378331005", lei="N/A", other=""):
    return ET.fromstring(f"""<xml><invstOrSec><name>Alpha  Inc</name><lei>{lei}</lei>
    <identifiers><isin value="{isin}"/></identifiers>
    <assetCat>EC</assetCat><payoffProfile>Long</payoffProfile></invstOrSec>
    <invstOrSec><assetCat>DE</assetCat><payoffProfile>N/A</payoffProfile></invstOrSec>{other}</xml>""")


class Disclosures(TestCase):
    def test_separates_non_equity(self):
        rows, others = snap.identities(report(), {"US0378331005": 1})
        self.assertEqual(others, {"DE/N/A": 1})
        self.assertEqual(list(rows.values()), [{"name": "ALPHA INC", "lei": None}])

    def test_bad_check_digit_and_unmatched_key(self):
        with self.assertRaises(ValueError):
            snap.identities(report("US0378331006"), {"US0378331006": 1})
        with self.assertRaises(ValueError):
            snap.identities(report(), {"wrong": 1})

    def test_panel_boundaries(self):
        frozen = json.loads(snap.REPORT.read_bytes())
        self.assertEqual(frozen["spec_sha256"], digest(snap.PLAN))
        self.assertEqual((len(frozen["sources"]), len(frozen["primary_sha256"])), (12, 22))
        for fund, value in (("amom", 346), ("mtum", 107)):
            info = frozen["funds"][fund]
            self.assertEqual(len(info["adjacent"]), 5)
            self.assertEqual(info["fiscal_year"]["dates"][-1], snap.ANNUAL[fund][2])
            self.assertEqual(info["annual"]["disclosed_turnover_pct"], value)
            self.assertEqual(len(info["amendments_checked"]), 2 if fund == "amom" else 0)
