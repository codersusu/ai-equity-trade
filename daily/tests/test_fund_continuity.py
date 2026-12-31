import unittest
from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D

from audit import continuity_inputs as ci
from audit import continuity_register as reg
from audit import fund_continuity as fc
from audit import horizon_inputs as hx

S = "S000000011"
C = "C000000023"
C2 = "C000000027"
CIK = 12


def fact(x):
    return hx.Fact(D(x), 4, "20201231", 40)


def item(cl=C, cik=CIK, ten="0.5"):
    return ci.Report(
        cik, S, cl, "f", "q", fact("0.11"), None if ten is None else fact(ten), ("abc", "a", "ab")
    )


def source(r, others=()):
    roster = ci.Roster()
    for x in (r, *others):
        roster.add(x.cik, x.series, x.cl)
    return ci.Archive(roster, roster, {z.key: z for z in (r, *others)}, {r.series: r})


class IdentityTest(unittest.TestCase):
    def test_scn_all_rows_and_multifiler_not_counted_twice(self):
        a, b = ci.Roster(), ci.Roster()
        for key in [(1, S, C), (2, S, C), (2, S, C), (1, S, C2), (3, S, ""), (8, "x", C2)]:
            a.add(*key)
        b.add(8, S, C)
        x = ci.compare(a, b)
        self.assertEqual(x["start"]["rows"], 6)
        self.assertEqual(x["start"]["series_with_several_registrants"], 1)
        self.assertEqual(x["start"]["pairs_with_several_registrants"], 1)
        self.assertEqual(x["start"]["invalid_class_given_series"], 1)
        self.assertEqual(x["start"]["invalid_series"], 1)
        self.assertEqual(x["same_series"], 1)
        self.assertEqual(x["same_pair_with_common_cik"], 0)
        self.assertEqual(x["pair_absent_series_present"], 1)
        b.add(1, S, C)
        self.assertEqual(ci.compare(a, b)["same_pair_with_common_cik"], 1)

    def test_no_later_substitution_when_ten_is_missing(self):
        a = hx.Submission("a", CIK, datetime(2021, 3, 1), "20210301", "497", "x")
        b = replace(a, acc="b", accepted=datetime(2021, 3, 2))
        trace = [
            (b, S, "", C, {1: fact("0.2"), 10: fact("0.55")}),
            (a, S, "z", C, {1: fact("0.1"), 10: fact("0.4")}),
            (a, S, "a", C, {1: fact("0.01")}),
        ]
        rows = ci.first_by_class(trace, {(x, S, C): ("", "", "") for x in ("a", "b")})
        self.assertEqual(len(rows), 1)
        r = rows[CIK, S, C]
        self.assertEqual((r.doc, r.one.value, r.ten), ("a", D("0.01"), None))
        self.assertEqual(fc.match(item(), source(r), True), "no_ten_in_first_dated")
        self.assertEqual(fc.match(item(), source(r), False), "matched")

    def test_a_missing_class_is_not_a_missing_series(self):
        old = item()
        b = source(item(C2))
        self.assertEqual(fc.match(old, b, True), "class_absent")
        self.assertEqual(fc.representative(old, b, True), "different_class")
        c = source(item(cik=987))
        self.assertEqual(fc.match(old, c, True), "registrant_mismatch")
        self.assertEqual(fc.representative(old, c, True), "different_cik")

    def test_first_failure_has_a_single_denominator(self):
        old = item()
        raw = ci.Roster()
        valid = ci.Roster()
        b = ci.Archive(raw, valid, {}, {})
        self.assertEqual(fc.match(old, b, True), "series_absent")
        raw.add(*old.key)
        self.assertEqual(fc.match(old, b, True), "no_eligible_scn")
        valid.add(*old.key)
        self.assertEqual(fc.match(old, b, True), "no_dated_one_year")

    def test_representative_cannot_overwrite_another_class(self):
        a = source(item(ten=None))
        b = source(item(C2, ten="0.9"), [item(ten="0.20")])
        r = fc.analyze(a, b)
        f = r["2010_one_to_2020_ten"]
        self.assertEqual(f["other_year_representative"], {"different_class": 1})
        self.assertEqual(f["strict_match_by_other_choice"], {"different_class": 1})
        self.assertEqual(f["bounds"]["50pct"]["known_hits"], 0)
        self.assertEqual(r["2020_ten_to_2010_one"]["status"], {"class_absent": 1})

    def test_bounds_and_missing_results(self):
        g = fc.missing_bounds(6, [item(), item(ten="1.0"), item(ten="-0.35")])
        self.assertEqual(g["50pct"], {"min_count": 2, "known_hits": 2, "max_count": 5})
        self.assertEqual(g["100pct"], {"min_count": 1, "known_hits": 1, "max_count": 4})
        self.assertEqual(fc.missing_bounds(3, [])["unknown"], 3)
        with self.assertRaises(ValueError):
            fc.missing_bounds(4, [item(ten=None)])

    def test_cutoffs_and_blank_labels(self):
        self.assertEqual(
            [fc.band(D(x)) for x in ("-0.1", "0", "0.1", "0.2", "0.5")],
            ["below_zero", "0_to_10", "10_to_20", "20_to_50", "50_plus"],
        )
        self.assertEqual(fc.label_change("", ""), "both_blank")
        self.assertEqual(fc.label_change("", "abc"), "blank_at_start")
        self.assertEqual(fc.label_change("abc", ""), "blank_at_end")
        self.assertEqual(ci.normalize("A &amp; B  X "), ci.normalize(" a & B x"))


def add(directory, r, ticker="AB"):
    directory.add(
        {"CIK Number": str(r.cik), "Series ID": r.series, "Class ID": r.cl, "Class Ticker": ticker}
    )


class DirectoryTest(unittest.TestCase):
    def test_exact_identity_with_missing_middle_year(self):
        x, y = reg.Registry(), reg.Registry()
        add(x, item())
        add(y, item(C2))
        info = reg.track([item()], {"a": x, "b": y, "c": x})
        self.assertEqual(info["exact_history"], {"101": 1})
        self.assertEqual(info["membership"]["b"], {"series_only": 1})
        self.assertEqual(info["ever_pair"], 1)

    def test_directory_has_no_fact_for_economic_continuity(self):
        x = reg.Registry()
        add(x, item(), "[NULL]")
        add(x, item(), "[NULL]")
        add(x, item(cik=987), "ab")
        add(x, item(cl="z"), "cd")
        self.assertEqual(reg.label_stage(item(), x), "one_wrong")
        self.assertEqual(reg.membership(item(), x), "all_three")
        self.assertEqual(reg.membership(item(cik=100), x), "pair_only")
        self.assertEqual(x.tally()["class_id_conflicts"], 1)
        self.assertEqual(x.tally()["rows"], 4)
        self.assertEqual(
            x.tally()["status"],
            {"valid": 2, "repeated": 1, "incomplete_id": 1, "blank_ticker_among_valid_rows": 2},
        )

    def test_ticker_multiple_wrong_blank_missing(self):
        x = reg.Registry()
        add(x, item(C2))
        self.assertEqual(reg.label_stage(item(), x), "one_wrong")
        add(x, item())
        self.assertEqual(reg.label_stage(item(), x), "multiple_including_id")
        self.assertEqual(reg.label_stage(item(cik=3), x), "multiple_excluding_id")
        self.assertEqual(reg.label_stage(replace(item(), labels=("a", "a", "")), x), "blank")
        self.assertEqual(
            reg.label_stage(replace(item(), labels=("a", "a", "xyz")), x), "not_in_directory"
        )
        z = reg.symbols([item(), item(C2)], x)
        self.assertEqual(z["unique_nonblank"], 0)
        self.assertEqual(z["distinct_nonblank"], 1)
        self.assertEqual(z["matched_links_before_resolving"], 4)
        self.assertEqual(z["distinct_ids_before_resolving"], 2)
        self.assertEqual(x.tally()["ticker_has_multiple_ids"], 1)
