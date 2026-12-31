"""Adversarial cases for share counts, registrant identity, FX and source controls."""

import json
import unittest
from datetime import date
from decimal import Decimal as D
from xml.etree import ElementTree as ET

from audit.fund_marks import allowed, protocols
from audit.mark_extract import canadian_identity, eligible
from audit.mark_inputs import (
    DATES,
    RESULTS,
    Canadian,
    Mark,
    Report,
    stamp,
    unique_reports,
)
from audit.mark_review import original_rows
from audit.mark_statistics import fx_check, middle, orientation
from audit.mark_units import match_schedule, number, weight_agrees

SAMPLE = """<root><netAssets>1000</netAssets><invstOrSec>
<name>Apple Inc.</name><cusip>A</cusip><units>NS</units>
<payoffProfile>Long</payoffProfile><assetCat>EC</assetCat><fairValLevel>1</fairValLevel>
<isRestrictedSec>N</isRestrictedSec><curCd>USD</curCd>
<valUSD>200.0</valUSD><balance>500</balance><pctVal>20.0</pctVal></invstOrSec></root>"""


def rec(cik=1, series="S000000001", d=DATES[0], form="NPORT-P"):
    return Report(d, date(2020, 2, 28), cik, series, form)


class MarkReviewTests(unittest.TestCase):
    def test_calendar_series_and_amendment_identity(self):
        forms = {
            "a": rec(),
            "b": rec(form="NPORT-P/A"),
            "c": rec(d=stamp("29-NOV-2019")),
            "d": rec(2),
            "e": rec(2),
            "f": rec(1, series=""),
            "g": rec(d=DATES[1]),
        }
        original, reason = unique_reports(forms)
        self.assertEqual(set(original), {"a", "g"})
        self.assertEqual(
            reason,
            {
                "eligible": 2,
                "amended": 1,
                "different_report_date": 1,
                "nonunique_original": 2,
                "unknown_cik_or_series": 1,
            },
        )

    def test_conflicting_keys_cannot_be_filled(self):
        bases = {
            "abc": Canadian("key", Mark(D(1), D(10)), "A"),
            "def": Canadian(None, Mark(D(1), D(10)), "B"),
        }

        def key(ids, second):
            return canadian_identity(set(ids), second, bases, {"key": "abc"})

        self.assertEqual(key(["abc"], "key"), ("both", "abc"))
        self.assertEqual(key(["def"], None), ("isin_only", "def"))
        self.assertEqual(key([], "key"), ("secondary_only", None))
        self.assertEqual(key(["def"], "key"), ("conflicting_identifiers", None))
        self.assertEqual(key(["abc"], "other"), ("conflicting_identifiers", None))
        self.assertEqual(key(["abc", "def"], "key"), ("multiple_isins", None))

    def test_holdings_need_valid_amounts_and_shares(self):
        row = {
            "CURRENCY_CODE": "USD",
            "PAYOFF_PROFILE": "Long",
            "UNIT": "NS",
            "IS_RESTRICTED_SECURITY": "N",
            "FAIR_VALUE_LEVEL": "1",
            "DERIVATIVE_CAT": "",
            "ASSET_CAT": "EC",
            "ISSUER_TYPE": "CORP",
            "BALANCE": "1",
            "CURRENCY_VALUE": "2",
        }
        self.assertEqual(eligible(row, True), ("used", Mark(D(1), D(2))))
        for k, bad in [
            ("FAIR_VALUE_LEVEL", "2"),
            ("CURRENCY_CODE", "EUR"),
            ("UNIT", "PA"),
            ("BALANCE", "0"),
            ("PAYOFF_PROFILE", "Short"),
            ("DERIVATIVE_CAT", "OPT"),
            ("IS_RESTRICTED_SECURITY", "Y"),
            ("CURRENCY_VALUE", ""),
        ]:
            self.assertIsNone(eligible({**row, k: bad}, False)[1])
        self.assertIsNone(eligible({**row, "ISSUER_TYPE": "RF"}, True)[1])

    def test_rate_classification_has_a_reject_option(self):
        r = D("1.25")
        self.assertEqual(orientation(None, r), ("missing", None))
        self.assertEqual(orientation(D("1.2625"), r), ("direct", D("1.2625")))
        self.assertEqual(orientation(D("0.8"), r), ("inverse", r))
        self.assertEqual(orientation(D(1), r), ("neither", None))
        self.assertEqual(orientation(D(1), D(1)), ("ambiguous", None))
        self.assertEqual(middle([D("-0.000001")]), "0.0000")

    def test_fx_sensitivity_never_uses_issuer_price_to_pick_a_direction(self):
        data = {
            (a, "issue", "CAD"): Mark(D(1), D(20), D(rate))
            for a, rate in zip("acdb", [".80", "1", ".80", ".80"], strict=True)
        }
        basis = {"issue": Canadian(None, Mark(D(1), D(20), D(".8")), "a")}
        out, chosen = fx_check(data, basis, {a: rec(i) for i, a in enumerate("abcd", 1)}, D("1.25"))
        self.assertEqual(chosen, {"a", "d"})
        self.assertEqual(out["rate_below_one_multiply"]["abs_over_bp"]["100"], 0)
        self.assertEqual(out["diagnostic_normalized_local_currency"]["abs_over_bp"]["100"], 1)
        self.assertNotIn("one_share_classification_changes", out["rate_below_one_divide"])
        self.assertEqual(data["a", "issue", "CAD"].rate, D(".8"))

    def test_matching_weights_cannot_validate_balances(self):
        root = ET.fromstring(SAMPLE)
        table = {"appleinc": (2, 200)}
        x = match_schedule(root, table, 500, 200, D(100))
        self.assertEqual(x["weights_within_print_precision"], 1)
        self.assertEqual(x["balance_equals_printed_shares"], 0)
        self.assertEqual(x["sum_balance_minus_printed_cost"], "0")
        for bad in [{}, {"other": (2, 200)}, {**table, "extra": (3, 10)}]:
            with self.assertRaises(ValueError):
                match_schedule(root, bad, 500, 200, D(100))
        self.assertTrue(weight_agrees(D("200.5"), D(1000), D("20.0")))
        self.assertFalse(weight_agrees(D("200.6"), D(1000), D("20.0")))
        with self.assertRaises(ValueError):
            number("20,19")

    def test_original_units_and_currency_must_equal_extract(self):
        ref = {("aapl", "USD"): Mark(D(500), D(200))}
        self.assertEqual(
            original_rows(ET.fromstring(SAMPLE), ref, {"A": "aapl"}),
            {("aapl", "USD"): "Apple Inc."},
        )
        for before, after in [
            ("USD<", "CAD<"),
            ("NS<", "PA<"),
            ("500<", "200<"),
            ("Long<", "Short<"),
        ]:
            with self.assertRaises(ValueError):
                original_rows(ET.fromstring(SAMPLE.replace(before, after)), ref, {"A": "aapl"})

    def test_frozen_optional_manifest_does_not_redirect(self):
        manifest = json.loads(RESULTS.read_bytes())
        self.assertEqual(manifest["spec_digests"], protocols())
        rows = manifest["checks"]["source_filings"]
        approved = allowed(rows, {a: rec(r["cik"]) for a, r in rows.items()})
        self.assertEqual(approved, {k: m["url"] for k, m in manifest["sources"].items()})
        self.assertEqual(len(approved), 21)
