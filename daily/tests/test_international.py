from decimal import Decimal
from unittest import TestCase
from xml.etree import ElementTree as ET

from audit import international as intl


def row():
    return ET.fromstring("""<invstOrSec>
    <currencyConditional curCd="JPY" exchangeRt="108.0000"/>
    <balance>2</balance><units>NS</units><valUSD>50</valUSD>
    <issuerCat>CORP</issuerCat><isRestrictedSec>N</isRestrictedSec>
    <invCountry>JP</invCountry><fairValLevel>1</fairValLevel>
    </invstOrSec>""")


class InternationalTests(TestCase):
    def test_usd_value_is_already_converted(self):
        item = row()
        self.assertEqual(intl.assess(item, "JPY"), ("used", Decimal(25)))
        self.assertEqual(intl.assess(item, "USD"), ("other_currency", None))
        ET.SubElement(item, "curCd").text = "USD"
        with self.assertRaises(ValueError):
            intl.denomination(item)

    def test_disclose_exclusions_and_domicile_without_dropping_foreign_issuers(self):
        foreign = row()
        foreign.find("invCountry").text = "GB"
        other = row()
        other.find("issuerCat").text = "OTHER"
        illiquid = row()
        illiquid.find("fairValLevel").text = "3"
        result = intl.coverage([row(), foreign, other, illiquid], "JP", "JPY")
        self.assertEqual(result["ec_long_rows"], 4)
        self.assertEqual(
            result["row_partition"],
            {"used": 2, "other_issuer_code": 1, "valuation_or_restriction": 1},
        )
        self.assertEqual(result["different_issuer_country_on_used_rows"], 1)

    def test_100_is_scenario_not_assumed_minimum(self):
        p = [Decimal(30), Decimal(34)]
        self.assertEqual(intl.budget_gaps(p, 1), {"1000": 1, "10000": 0, "100000": 0})
        self.assertEqual(intl.budget_gaps(p, 100), {"1000": 2, "10000": 2, "100000": 1})
        with self.assertRaises(ValueError):
            intl.budget_gaps(p, 0)

    def test_series_identity_needed_in_addition_to_ticker(self):
        rows = [
            {
                "Class Ticker": s,
                "Series ID": schema[1],
                "CIK Number": str(schema[0]),
                "Class ID": "C0001",
                "Series Name": "Example fund",
            }
            for s, schema in intl.COUNTRY_FUNDS.items()
        ]
        self.assertEqual(set(intl.series_lookup(rows)), set(intl.COUNTRY_FUNDS))
        for bad in (rows[1:], rows + [rows[0]], rows[:-1] + [{**rows[-1], "Series ID": "S000bad"}]):
            with self.assertRaises(ValueError):
                intl.series_lookup(bad)

    def test_filters_reject_restricted_or_zero_values(self):
        for tag, text in (
            ("balance", "0"),
            ("valUSD", "0"),
            ("issuerCat", "OTHER"),
            ("units", "PA"),
            ("isRestrictedSec", "Y"),
        ):
            item = row()
            item.find(tag).text = text
            self.assertIsNone(intl.assess(item, "JPY")[1])

    def test_inconsistent_fx_message(self):
        item = row()
        item.find("currencyConditional").set("exchangeRt", "0")
        with self.assertRaises(ValueError):
            intl.assess(item, "JPY")
