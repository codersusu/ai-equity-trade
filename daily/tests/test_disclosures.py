"""Historical data leakage probes with synthetic timestamps. No market history needed."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from audit import disclosures as d


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.close = datetime(2019, 3, 8, 16, tzinfo=ZoneInfo("America/New_York"))
        self.accept = self.close + timedelta(seconds=5)
        self.monday = datetime(2019, 3, 11, 13, 30, tzinfo=UTC)
        self.key = "issuer.Y0.USD.net_income.consolidated.basis_A"
        self.first = d.Observation(
            self.key,
            "original",
            10,
            self.accept,
            self.accept + timedelta(seconds=5),
            self.accept + timedelta(seconds=10),
            self.accept + timedelta(minutes=5),
        )

    def test_receipt_not_knowable_at_close_or_acceptance(self):
        for cutoff in (self.close, self.accept, self.first.ready - timedelta(microseconds=1)):
            self.assertIsNone(d.as_of([self.first], self.key, cutoff))
        self.assertEqual(d.as_of([self.first], self.key, self.first.ready), self.first)

    def test_delay_through_weekend_with_dst(self):
        self.assertEqual(self.monday.astimezone(self.close.tzinfo).hour, 9)
        for field in ("public", "received", "ready"):
            row = replace(self.first, **{field: self.monday + timedelta(seconds=1)})
            self.assertIsNone(d.as_of([row], self.key, self.monday))

    def test_missing_clocks_quarantine_naive_clocks_fail(self):
        for field in ("public", "received", "ready"):
            row = replace(self.first, **{field: None})
            self.assertIsNone(d.as_of([row], self.key, self.monday))
            row = replace(self.first, **{field: self.monday.replace(tzinfo=None)})
            with self.assertRaises(ValueError):
                d.as_of([row], self.key, self.monday)
        with self.assertRaises(ValueError):
            d.as_of([], self.key, self.monday.replace(tzinfo=None))

    def test_future_changes_preserve_snapshot_until_eligible(self):
        before = d.as_of([self.first], self.key, self.monday)
        after = self.monday + timedelta(days=1)
        for value in (0, 1000000, -900):
            newer = d.Observation(self.key, "revision", value, after, after, after, after)
            self.assertEqual(d.as_of([newer, self.first], self.key, self.monday), before)
            self.assertEqual(d.as_of([self.first, newer], self.key, after).value_usd, value)

    def test_late_arrival_of_prior_version_and_basis_change(self):
        last = self.monday + timedelta(days=1)
        late = replace(self.first, received=last, ready=last)
        corrected = d.Observation(
            self.key, "revision", 12, self.monday, self.monday, self.monday, self.monday
        )
        distinct = d.Observation(self.key + "2", "different_basis", 100, last, last, last, last)
        self.assertEqual(d.as_of([corrected, distinct, late], self.key, last), corrected)

    def test_tied_versions_must_be_resolved(self):
        other = replace(self.first, accession="other", value_usd=11)
        with self.assertRaises(ValueError):
            d.as_of([other, self.first], self.key, self.monday)


class BasisTests(unittest.TestCase):
    def setUp(self):
        def total(value):
            return {frozenset(): value, frozenset([d.EQUITY]): value}

        self.annual = [
            total(10),
            {
                **total(10),
                frozenset([d.SCENARIO, d.REVENUE]): 5,
                frozenset([d.SCENARIO, d.LEASE]): 0,
                frozenset([d.SCENARIO]): 15,
            },
            {**total(15), frozenset([d.OLD]): 10, frozenset([d.UPDATE, d.REVENUE]): 5},
        ]
        self.html = [10, 5, 0, 15]
        self.recast = [15, 10, 5]

    def test_accepts_matching_amounts_but_distinct_meanings(self):
        values = d.reconcile(self.annual, self.html, 10, self.recast)
        self.assertEqual(values["fy2017_expected_adjusted_usd"], 15)
        self.assertEqual(values["original_usd"], 10)

    def test_missing_dimension_mismatched_release_or_change_fails(self):
        for inputs in (
            (self.html, 15, self.recast),
            (self.html, 10, [15, 10, -5]),
            ([10, 0, 5, 15], 10, self.recast),
        ):
            with self.assertRaises(ValueError):
                d.reconcile(self.annual, *inputs)
        self.annual[1].pop(frozenset([d.SCENARIO, d.LEASE]))
        with self.assertRaises(ValueError):
            d.reconcile(self.annual, self.html, 10, self.recast)

    def test_annual_and_quarterly_tables_do_not_mix(self):
        pair = "<table><tr><td>{}</td></tr><tr><td>P</td><td>{}</td></tr></table>"
        with TemporaryDirectory() as folder:
            page = Path(folder) / "test.htm"
            page.write_text(pair.format("Q", "40") + pair.format("Year", "$1,000"))
            self.assertEqual(d.row_amounts(page, "Year", "P", [1]), [1000 * d.MILLION])
            page.write_text(page.read_text() + pair.format("Year", "1001"))
            with self.assertRaises(ValueError):
                d.row_amounts(page, "Year", "P", [1])
