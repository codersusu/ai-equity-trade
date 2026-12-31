import io
import json
import unittest
from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D
from zipfile import ZipFile

from lxml import html

from audit import fund_horizons as h
from audit import horizon_filings as f
from audit import horizon_inputs as s
from audit import horizon_review as v
from audit import horizon_stats as t


def fact(x, precision=4):
    return s.Fact(D(x), precision, "20210228", 4)


class Selector(unittest.TestCase):
    def test_calendar_dates(self):
        for label in ["<b>December</b> 31st, 2020", "12/31/20", "Dec.&nbsp;31 2020", "12-31-2020"]:
            self.assertEqual(s.years_in_heading(label), {"2020"})
        self.assertEqual(s.years_in_heading("2010-12-30 1/31/20 112/31/20201"), set())
        self.assertEqual(s.years_in_heading("Dec 31, 2019 / Dec 31, 2020"), {"2019", "2020"})

    def test_measure_labels(self):
        for hit in ("S&P 500 Total Return Index", "SP_500_INDEX", "Standard and Poor's 500 Index"):
            self.assertTrue(s.index_label(hit))
        for miss in (
            "S&P 500 Growth",
            "Russell 1000",
            "S&P 500 2x",
            "S&P MidCap 400",
            "AfterTaxesOnDistributions",
            "NASDAQ 100",
        ):
            self.assertFalse(s.index_label(miss))

    def test_axes(self):
        dims = "LegalEntity=S;ProspectusShareClass=C;DocumentInformationDocument=D;"
        self.assertTrue(s.axes_ok(dims, "3", "S", "C", "D", ""))
        self.assertFalse(s.axes_ok(dims, "3", "S", "C", "", ""))
        self.assertFalse(s.axes_ok(dims + "More=X;", "4", "S", "C", "D", ""))
        self.assertFalse(s.axes_ok(dims, "2", "S", "C", "D", ""))
        self.assertFalse(s.axes_ok(dims, "3", "S", "C", "D", "SP500"))

    def test_row_units_and_priority(self):
        raw = io.BytesIO()
        labels = "adsh tag version ddate qtrs uom series class measure document otherdims iprx value dimn dcml"
        dims = "LegalEntity=S000000001;ProspectusShareClass=C000000002;"
        template = [
            "a",
            "AverageAnnualReturnYear10",
            "rr/2010",
            "20101231",
            "3",
            "pure",
            "S000000001",
            "C000000002",
            "",
            "",
            dims,
            "0",
            "7.27",
            "2",
            "4",
        ]
        rows = []
        for i, val in [(5, "pure"), (5, "usd"), (12, ""), (11, "1"), (10, "x"), (8, "AfterTaxes")]:
            row = template.copy()
            row[i] = val
            rows.append("\t".join(row))
        with ZipFile(raw, "w") as z:
            z.writestr("num.tsv", "\t".join(labels.split()) + "\n" + "\n".join(rows))
        key = ("a", "S000000001", "")
        with ZipFile(raw) as z:
            (counts, reasons), facts, _, _, _ = s.numeric_facts(
                z, {"a"}, {("a", key[1], template[7]): 1}, "2010"
            )
        self.assertEqual(counts["AverageAnnualReturnYear10"], 5)
        self.assertEqual(
            set(reasons),
            {"unit", "missing", "lower_priority_fact", "context_axes", "candidate_row"},
        )
        self.assertEqual(facts[key][template[7]][10][0].value, D("7.27"))

    def test_no_class_shopping_or_replacement(self):
        early = s.Submission("a", 1, datetime(2011, 2, 1), "20110201", "497", "x.xml")
        late = replace(early, acc="b", accepted=datetime(2011, 2, 2))
        a = ("a", "S", "")
        b = ("b", "S", "")
        xx = {
            a: {
                "Z": {1: [fact(".4")], 10: [fact(".5")]},
                "A": {1: [fact(".07")], 10: [fact(".3"), fact(".4")]},
            },
            b: {"A": {1: [fact(".3")], 10: [fact(".99")]}},
        }
        opts = {a: {1: [("Z", D(".02")), ("", D(".03"))], 5: [("", D(".01")), ("A", D(".02"))]}}
        stats, [r] = s.choose(
            "2010",
            {"a": early, "b": late},
            {a: {"2010"}, b: {"2010"}},
            xx,
            opts,
            {},
            {a: 2010, b: 2010},
        )
        self.assertEqual(stats["document_partition"]["eligible_doc"], 2)
        self.assertEqual(r.cl, "A")
        self.assertEqual(r.items, {1: fact(".07")})
        self.assertEqual(r.peers[10], [D(".5")])
        self.assertEqual(r.comparator, {1: D(".03")})
        self.assertEqual(t.summarize([r], 2010)["common_class"]["1"], {"n": 0})
        self.assertEqual(
            t.summarize([r], 2010)["ten_year_class_sensitivity"]["any_class"]["at_least_50pct"], 1
        )

    def test_bar_and_header_both_required(self):
        sub = s.Submission("a", 9, datetime(2021, 1, 1), "20210101", "497", "x.xml")
        k = ("a", "S", "")
        for dates, bar in [
            ({"2019"}, 2020),
            ({"2019", "2020"}, 2020),
            ({"2020"}, 2019),
            ({"2020"}, 2021),
        ]:
            with self.assertRaises(ValueError):
                s.choose(
                    "2020", {"a": sub}, {k: dates}, {k: {"C": {1: [fact(".1")]}}}, {}, {}, {k: bar}
                )


class Cases(unittest.TestCase):
    def test_nearest_rank_and_median(self):
        out = t.describe(list(map(D, range(1, 21))))
        self.assertEqual((out["median"], out["p95"], out["p99"]), ("10.5", "19", "20"))
        self.assertEqual(t.describe([D(".50"), D(".4999"), D(-1)])["at_least_50pct"], 1)
        self.assertEqual(t.describe([D(-1)])["at_or_below_minus_one"], 1)

    def test_bar_intervals(self):
        bars = [fact(".01")] * 10
        self.assertEqual(t.interval_check(bars, fact(".0101")), "overlap")
        self.assertEqual(t.interval_check(bars, fact(".0102")), "bars_lower")
        self.assertEqual(t.interval_check(bars, fact(".0098")), "bars_higher")
        self.assertEqual(t.interval_check(bars, fact(".01", 3)), "coarse_precision")
        self.assertEqual(t.interval_check(bars[:-1], fact(".01")), "missing")
        self.assertEqual(t.interval_check(bars, fact("-1")), "nonpositive_lower_wealth")

    def test_sec_links(self):
        idx = f.filing_index(1, "0000000001-11-000001")
        url = idx.rsplit("/", 1)[0] + "/prospectus.htm"
        body = '<table><tr><td>1</td><td>foo</td><td><a href="{}">Doc</a></td><td>497</td></tr></table>'
        self.assertEqual(f.primary_link(idx, html.fromstring(body.format(url))), url)
        for link in (
            "https://example.com/doc.htm",
            "../doc.htm",
            "doc.htm?x",
            "%2fother.htm",
            "read.xml",
        ):
            with self.assertRaises(ValueError):
                f.primary_link(idx, html.fromstring(body.format(link)))
        with self.assertRaises(ValueError):
            f.xml_link(idx, html.fromstring("<div/>"), "../input.xml")

    def test_legacy_number_needs_verified_row(self):
        key = "2021_high_five_2"
        coded = v.normalized("Return Before Taxes 29.24% 7.27% 7.66%")
        self.assertEqual(v.separate(key, coded), D(".0727"))
        for bad in (coded + coded, "7.27", coded.replace("before", "after")):
            with self.assertRaises(ValueError):
                v.separate(key, bad)

    def test_inline_scale_and_sign(self):
        key = "AverageAnnualReturnYear10"
        table = html.fromstring(
            "<table><tr><td>Before Tax</td><td>"
            '<ix:nonfraction name="rr:' + key + '" contextref="A" scale="-2" sign="-">'
            "5.10</ix:nonfraction>%</td></tr></table>"
        )
        cells = v.inline_tree(table)
        self.assertEqual(v.inline(cells, "A", key, False, 10)[0], D("-.051"))
        cells["A", key][0].set("scale", "0")
        with self.assertRaises(ValueError):
            v.inline(cells, "A", key, False, 10)

    def test_frozen_scope(self):
        result = json.loads(h.RESULTS.read_bytes())
        self.assertEqual(result["spec_digests"], h.protocols())
        self.assertEqual(len(result["sources"]), 95)
        checks = result["checks"]
        self.assertEqual(len(checks["filings"]), 22)
        self.assertEqual(len(checks["post_aggregate_diagnostic_roles"]), 10)
        self.assertEqual(len(checks["cases"]), 28)
        a = checks["archives_by_filing_year"]
        for y in ("2011", "2021"):
            group = a[y]["all"]
            self.assertEqual(group["available"]["1"]["n"], a[y]["selection"]["selected_series"])
            self.assertEqual(
                sum(group["matched_ten_year_bar_intervals"].values()), group["available"]["10"]["n"]
            )
            self.assertEqual(group["available"]["10"]["at_least_100pct"], 0)
        self.assertEqual(a["2021"]["all"]["available"]["5"]["max"], "7.2700")
        self.assertEqual(checks["cases"]["2021_high_five_2"]["printed_ratio"], "0.0727")
        self.assertEqual(checks["cases"]["2021_index_1_low"]["printed_label"], "Class W")
