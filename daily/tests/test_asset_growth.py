from datetime import datetime
from decimal import Decimal as D
from fractions import Fraction
from unittest import TestCase
from unittest.mock import patch

from audit import asset_frame as af
from audit import asset_growth as ag


def record(a=105, b=100, u=8, v=None, year=2019, cik=35):
    return {
        "adsh": f"{year}-{cik}",
        "accepted": datetime(year + 1, 2, 1),
        "cik": cik,
        "sic": 5500,
        af.ASSETS: a,
        "prior_" + af.ASSETS: b,
        af.LEASE: u,
        "prior_" + af.LEASE: v,
    }


def raw(**fields):
    return dict(
        {
            "adsh": "x",
            "tag": af.ASSETS,
            "ddate": "20191231",
            "version": "us-gaap/2019",
            "qtrs": "0",
            "segments": "",
            "coreg": "",
            "uom": "USD",
            "value": "1e8",
        },
        **fields,
    )


class Growth(TestCase):
    def test_two_precise_sides(self):
        x = ag.compare(record(v=6), record(a=110, year=2018))
        self.assertEqual(x["as_shown"], Fraction(1, 20))
        self.assertEqual(x["original"], Fraction(-1, 22))
        self.assertEqual(x["endpoint"], Fraction(-3, 100))
        self.assertEqual(x["symmetric"], Fraction(3, 94))
        self.assertEqual(x["revision"], Fraction(-1, 11))
        self.assertEqual(ag.stratum(2019, x), "endpoint_flip")
        self.assertIsNone(ag.stratum(2020, x))

    def test_no_prior_is_distinct_from_zero(self):
        x = ag.compare(record(), None)
        zero = ag.compare(record(v=0), None)
        self.assertEqual(zero["endpoint"], zero["symmetric"])
        self.assertIsNone(x["symmetric"])
        self.assertIsNone(x["original"])
        s = ag.summarize([x, zero])
        self.assertEqual(s["ending_only_positive_without_prior_line"]["observations"], 1)
        self.assertEqual(s["two_explicit_lines"]["up_to_down"], 1)
        self.assertEqual(ag.stratum(2020, zero), "both_flip")
        self.assertIsNone(ag.stratum(2020, x))

    def test_exact_ties_and_disallowed_medians(self):
        rows = [
            ag.compare(r, None)
            for r in (record(u=5), record(a=100, u=2), record(a=100, u=0), record(u=None))
        ]
        r = ag.differences(rows, "endpoint")
        self.assertEqual((r["observations"], r["flat_changed"], r["still_flat"]), (3, 2, 1))
        self.assertEqual(r["up_to_down"], 0)
        self.assertIsNone(ag.stratum(2019, rows[0]))
        self.assertEqual(ag.stratum(2019, rows[-1]), "no_usable_line")
        self.assertIsNone(ag.endpoints([])["median_lease_over_ending_assets_pct"])

    def test_endpoint_can_only_lower_and_symmetric_can_raise_growth(self):
        x = ag.compare(record(a=96, u=2, v=10), None)
        self.assertLess(x["endpoint"], x["as_shown"])
        self.assertEqual(ag.summarize([x])["two_explicit_lines"]["down_to_up"], 1)
        self.assertEqual(ag.stratum(2020, x), "both_flip")
        self.assertEqual(ag.stratum(2019, x), "endpoint_same")

    def test_nonpositive_or_impossible_is_not_a_usable_lease(self):
        for u, status in ((-4, "negative"), (105, "at_or_above_total"), (110, "at_or_above_total")):
            x = ag.compare(record(u=u), None)
            self.assertEqual(x["current_line"], status)
            self.assertIsNone(x["endpoint"])
        self.assertFalse(ag.valid(record(a=0)))
        self.assertFalse(ag.valid(record(b=None)))
        self.assertFalse(ag.valid(record(b=-1)))

    def test_repeated_filers_and_version_100bp_boundary(self):
        book = {year: {35: record(a=100, b=101, year=year)} for year in range(2017, 2021)}
        book[2019][40] = record(year=2019, cik=40)
        book[2019][41] = record(year=2019, cik=41, b=-2)
        d = ag.evaluate(book)
        stats = d["year"]["2019"]
        self.assertEqual(stats["comparable"], 2)
        self.assertEqual(stats["positive_ending_missing_comparative"], 1)
        self.assertEqual(d["common_filers_three_windows"]["2019"]["comparable"], 1)
        s = stats["using_earlier_original"]
        self.assertEqual(s["changed_value"], 1)
        self.assertEqual(s["comparative_difference_over_100bp_of_original"], 0)
        self.assertEqual(s["flat_changed"], 1)

    def test_prior_identity_and_time(self):
        with self.assertRaises(ValueError):
            ag.compare(record(), record(cik=1, year=2018))
        self.assertEqual(ag.compare(record(), record())["link"], "not_earlier")
        self.assertIsNone(ag.compare(record(), record(a=None, year=2018))["original"])

    def test_no_input_from_other_venues_or_reports(self):
        with patch.object(af, "checked") as fetch:
            with self.assertRaises(ValueError):
                af.files({"2018": {"url": "https://example.org/"}, "2021": {}}, True)
            fetch.assert_not_called()


class AnnualFrame(TestCase):
    def run_parse(self, rows):
        sel = {
            "x": {
                "cik": "1",
                "fy": "2019",
                "fye": "1231",
                "sic": "5300",
                "filed": "20200331",
                "accepted": "2020-03-31 16:00:00",
            }
        }
        return af.parse_facts(rows, sel, {("x", t, "us-gaap/2019") for t in af.TAGS}, 2019)

    def test_distinct_label_currency_and_context(self):
        items = [
            raw(),
            raw(ddate="20181231", value="99"),
            raw(tag=af.LEASE, value=""),
            raw(qtrs="4"),
            raw(version="us-gaap/2018"),
            raw(coreg="x"),
            raw(segments="a"),
            raw(uom="shares"),
            raw(uom="CAD"),
            raw(ddate="20190630"),
            raw(tag=af.LEASE, value="5"),
        ]
        info, d = self.run_parse(items)
        self.assertEqual(d[1][af.ASSETS], D(100000000))
        self.assertEqual(d[1]["prior_" + af.ASSETS], D(99))
        self.assertEqual(d[1][af.LEASE], D(5))
        self.assertEqual(info["blank_facts"][af.LEASE], 1)
        self.assertIsNone(d[1]["prior_" + af.LEASE])

    def test_non_finite_and_ambiguous(self):
        info, d = self.run_parse([raw(), raw()])
        self.assertEqual(info["amounts"][af.ASSETS], {"ambiguous": 1})
        self.assertIsNone(d[1][af.ASSETS])
        with self.assertRaises(ValueError):
            self.run_parse([raw(value="NaN")])
