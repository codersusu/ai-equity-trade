import json
from decimal import Decimal as D
from unittest import TestCase
from xml.etree import ElementTree as ET

from audit import trend_fund as tr
from audit import trend_positions as tp
from audit.sources import REFERENCE, digest


class FundMechanicsTests(TestCase):
    def test_collateral_invested_not_cash(self):
        row = ET.fromstring(
            '<x><assetCat>STIV</assetCat><securityLending><cashCollateralCondition isCashCollateral="Y" cashCollateralVal="200"/></securityLending></x>'
        )
        self.assertEqual(tp.category(row, D(200)), "reinvested_cash_collateral")
        with self.assertRaisesRegex(ValueError, "collateral"):
            tp.category(row, D(201))

    def test_derivative_ambiguous(self):
        row = ET.fromstring("<x><assetCat>EC</assetCat><derivativeInfo/></x>")
        with self.assertRaisesRegex(ValueError, "derivative"):
            tp.category(row, D(200))

    def test_not_all_debt_is_treasury(self):
        row = ET.fromstring("<x><assetCat>DBT</assetCat><issuerCat>CORP</issuerCat></x>")
        with self.assertRaisesRegex(ValueError, "debt"):
            tp.category(row, D(200))

    def test_report_differences_not_forced_to_zero(self):
        result = tp.brokerage(D("15.25"), [D(15), D(1)], D(10000), D(15))
        self.assertFalse(result["agrees_with_named_to_half_dollar"])
        self.assertTrue(result["agrees_with_sai_to_half_dollar"])
        self.assertEqual(result["reported_bp_assets"], "15.250000")
        with self.assertRaises(ValueError):
            tp.brokerage(D(10), [D(10)], D(0), D(10))

    def test_interim_exceedance_not_negative_second_half(self):
        def row(first, second):
            return {"paid_or_received_magnitudes": {"buys": first, "sales": second}}

        comp = tr.compare_interim(row(800, None), row(500, 0))
        self.assertEqual(
            comp, {"interim_above_annual_usd": {"buys": 300}, "not_comparable": ["sales"]}
        )

    def test_do_not_silently_replace_earlier_column(self):
        with self.assertRaisesRegex(ValueError, "revised historical"):
            tr.merge_columns([{"2020": {"cost": 10}}, {"2020": {"cost": 11}}])
        self.assertEqual(
            tr.merge_columns([{"2020": 10}, {"2020": 10, "2021": 9}]), {"2020": 10, "2021": 9}
        )

    def test_unrelated_report_not_used_for_switches(self):
        wrong = "PTLC EXPOSURE CHANGES US Mid Cap ETF June 2, 2020 Equity"
        with self.assertRaisesRegex(ValueError, "exposure-change"):
            tr.switches(wrong, 2021)

    def test_registered_comparisons(self):
        a = json.loads(REFERENCE.read_bytes())["checks"]["large_cap_trend_fund"]
        self.assertEqual(a["spec_sha256"], digest(tr.PLAN))
        follow = a["interim_recheck"]
        self.assertEqual(
            follow["spec_sha256"], digest(tr.PLAN.with_name("trend_fund_recheck.json"))
        )
        self.assertEqual(len(a["nport"]), 9)
        self.assertEqual(sum(r["rows"] for r in a["nport"].values()), 4064)
        self.assertNotIn("common_equity", a["nport"]["2020-04-30"]["values"])
        self.assertEqual(
            [len(a["annual_reports"][str(y)]["changes_reported"]) for y in range(2016, 2022)],
            [4, 0, 0, 2, 2, 1],
        )
        self.assertEqual(
            follow["by_fiscal_year"]["2020"]["interim_above_annual_usd"],
            {"purchases_usd": 445232875},
        )
        self.assertEqual(a["disclosures"]["pt_nc2019"]["form"], "NT N-CEN")
        self.assertFalse(a["brokerage"]["2021"]["agrees_with_sai_to_half_dollar"])
        self.assertFalse(a["separate_trnd_check"]["payment_confirmed"])

    def test_positions_reconcile(self):
        a = json.loads(REFERENCE.read_bytes())["checks"]["large_cap_trend_fund"]
        for q in a["nport"].values():
            positions = sum(D(line["usd"]) for line in q["values"].values())
            self.assertEqual(
                positions + D(q["other_assets_usd"]) - D(q["liabilities_usd"]),
                D(q["net_assets_usd"]),
            )
            self.assertEqual(D(q["positions_pct_nav"]) + D(q["net_other_assets_pct_nav"]), 100)
