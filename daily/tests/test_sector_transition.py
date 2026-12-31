import json
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from lxml import html

from audit import sector_reports as r
from audit import sector_transition as s

START = ["COMMON STOCKS — 99.5%"]
COST = "(Cost $1,200)"
H = r.Holding


class ReportTests(TestCase):
    def test_normalization_keeps_class_reit_suffixes_and_punctuation(self):
        self.assertEqual(r.identity(" A   B. Class A REIT (a) (c)"), "a b. class a reit")
        self.assertEqual(r.identity("Company (A)"), "company (a)")
        self.assertNotEqual(r.identity("A. B"), r.identity("A B"))
        self.assertEqual(r.identity("A. B", True), r.identity("A B", True))
        self.assertNotEqual(r.identity("A Inc. Class A", True), r.identity("A Inc. Class C", True))

    def test_schedule_stops_at_total_not_header_or_next_asset(self):
        rows = [
            START,
            ["A — 5.2%"],
            ["Alpha Group"],
            ["Class A", "1,250", "$ 1,300"],
            ["1,300"],
            ["Beta", "57", "25"],
            ["TOTAL COMMON STOCKS"],
            [COST, "1,325"],
            ["Cash", "1", "1"],
        ]
        self.assertEqual(
            r.schedule(rows), [H("Alpha Group Class A", 1250, 1300), H("Beta", 57, 25)]
        )
        self.assertEqual(
            r.schedule([START, ["A", "8", "3"], ["TOTAL COMMON STOCKS" + COST, "3"]]),
            [H("A", 8, 3)],
        )

    def test_no_negative_fractional_unmatched_or_incomplete_book(self):
        end = ["TOTAL COMMON STOCKS " + COST, "11"]
        for line in [
            ["A", "1.5", "11"],
            ["A", "11", "10"],
            ["A", "0", "11"],
            ["A", "1", "-11"],
            ["A", "1", "11", "12"],
            ["A"],
            ["A — 100%"],
        ]:
            with self.assertRaises(ValueError):
                r.schedule([START, line, end])
        with self.assertRaisesRegex(ValueError, "missing common-stock total"):
            r.schedule([START, ["A", "1", "10"]])
        with self.assertRaises(ValueError):
            r.schedule([["COMMON STOCKS — 99.5%", "other"], ["A", "1", "11"], end])

    def test_heading_in_prior_block_and_wrong_period(self):
        page = html.fromstring(
            "<div><p>The Real Estate Select Sector SPDR Fund</p><p>Schedule of Investments June 30, 2016</p><div><table></table></div></div>"
        )
        table = page.xpath("//table")[0]
        self.assertEqual(r.heading(table, date(2016, 6, 30)), "XLRE")
        with self.assertRaises(ValueError):
            r.heading(table, date(2016, 9, 30))
        with self.assertRaises(ValueError):
            r.schedules(page, date(2016, 6, 30))

    def test_price_intersection_is_closed_and_not_an_id(self):
        data = {
            "XLF": [H("A", 1, 100), H("B", 1, 125)],
            "XLFS": [H("A (a)", 1, 101), H("C", 1, 125)],
        }
        metrics = r.pairs(data, 2016)
        self.assertEqual(metrics["multiple"], 1)
        self.assertEqual(metrics["incompatible_shared_price_intervals"], 0)
        self.assertEqual(metrics["different_key_cross_fund_line_pairs_with_intersecting_prices"], 1)
        data["XLRE"] = [H("A", 1, 102)]
        metrics = r.pairs(data, 2016)
        self.assertEqual(metrics["incompatible_shared_price_intervals"], 1)
        self.assertEqual(metrics["multiplicity"], {"1": 2, "3": 1})
        self.assertEqual(metrics["post_max_implied_gap_micro_usd"], 2_000_000)
        self.assertEqual(metrics["funds"]["XLF"]["covered_pct"], 44.444444)

    def test_min_overlap_distinct_from_coverage_and_zero_pairs_kept(self):
        data = {
            "XLF": [H("A", 9, 90), H("B", 1, 10)],
            "XLFS": [H("A", 1, 10), H("B", 9, 90)],
            "XLRE": [H("C", 1, 25)],
        }
        metrics = r.pairs(data, 2016)
        self.assertEqual((metrics["pairs"], metrics["positive_pairs"]), (3, 1))
        pair = metrics["positive_or_focal"]["XLF/XLFS"]
        self.assertEqual(pair["covered_pct"], {"XLF": 100, "XLFS": 100})
        self.assertEqual(pair["overlap_pct"], 20)
        self.assertEqual(metrics["positive_or_focal"]["XLFS/XLRE"]["matched"], 0)

    def test_ambiguous_names_fail_closed(self):
        with self.assertRaises(ValueError):
            r.pairs({"XLF": [H("Alpha", 1, 20), H("Alpha (a)", 2, 40)]}, 2016)
        with self.assertRaises(ValueError):
            r.pairs({"XLF": [H("Alpha", 1, 20), H("Alpha.", 2, 40)]}, 2016, True)


class TransitionTests(TestCase):
    def test_reject_changed_accession_before_fetch(self):
        self.assertEqual(len(s.addresses()), 40)
        src = {k: {"url": v} for k, v in s.addresses().items()}
        src["20160902"]["url"] = src["20160926"]["url"]
        with patch.object(s, "checked") as req, self.assertRaises(ValueError):
            s.inputs(src, True)
        req.assert_not_called()

    def test_in_kind_equal_numeral_never_implies_cash(self):
        text = "on September 16, 2016, XLF declared a special dividend to its shareholders. Shareholders of record on September 21, 2016 (Record Date) received a distribution of shares of XLRE. For each share of XLF held, an eligible shareholder received 0.139146 shares of XLRE. The special dividend was paid on September 22, 2016."
        header = ["", "TICKER", "CUSIP", "EX-DATE", "RECORD DATE", "PAYABLE DATE", "DIVIDEND ($)"]
        row = ["", "XLF", "", "09/19/2016", "09/21/2016", "09/22/2016", "0.139146"]
        v = s.entitlement(text, iter([header, row]))
        self.assertTrue(v["same_numeral"])
        self.assertEqual(
            v["theoretical_units"]["10"],
            {"entitlement": "1.391460", "integer_part": 1, "fraction": "0.391460"},
        )
        self.assertIsNone(v["spendable_cash"])
        self.assertIsNone(v["broker_receipt"])
        for annual, rows in [
            ("", [header, row]),
            (text, [header, row, row]),
            (text + text, [header, row]),
            (text, [header]),
        ]:
            with self.assertRaises(ValueError):
                s.entitlement(annual, iter(rows))

    def test_frozen_dates_and_prices_do_not_leak_into_identity(self):
        d = json.loads(s.RESULT.read_bytes())
        self.assertEqual(set(d["sources"]), set(s.addresses()))
        self.assertEqual({k: v["url"] for k, v in d["sources"].items()}, s.addresses())
        self.assertEqual(d["spec_sha256"], s.digest(s.PLAN))
        self.assertEqual(d["rules_sha256"], s.digest(s.RULES))
        m = [v["full_name"] for v in d["schedules"].values()]
        self.assertEqual([x["lines"] for x in m], [599, 568, 531, 506])
        self.assertEqual([x["distinct"] for x in m], [507, 505, 505, 506])
        self.assertEqual([x["multiple"] for x in m], [92, 63, 26, 0])
        self.assertEqual([x["incompatible_shared_price_intervals"] for x in m], [6, 3, 4, 0])
        self.assertTrue(all(x["pairs"] == 55 for x in m))
        self.assertEqual(d["schedules"]["2016-09-30"]["without_punctuation"]["multiple"], 64)
        self.assertEqual(sum(v["filed"] != v["accepted_et"][:10] for v in d["filings"].values()), 4)
