from datetime import date
from decimal import Decimal as D
from unittest import TestCase

from audit import asset_cases as ac
from audit import asset_dates as ad
from audit import asset_instances as xi
from audit.asset_frame import ASSETS, LEASE
from tests.test_asset_growth import record

OLD = date(2018, 12, 31)
END = date(2019, 12, 31)
NEXT = date(2019, 1, 1)


def trace_case(lease_date, prior="8", prior_amount=8, repeat=False):
    values = {ASSETS: "105", "prior_" + ASSETS: "100", LEASE: "12", "prior_" + LEASE: prior}
    facts = {
        ASSETS: [(END, D(105))],
        "prior_" + ASSETS: [(OLD, D(100))],
        LEASE: [(END, D(12))],
        "prior_" + LEASE: [(lease_date, D(prior_amount))],
    }
    if repeat:
        facts["prior_" + LEASE].append((NEXT, D(prior_amount)))
    return xi.trace(values, facts, END)


class Timing(TestCase):
    def test_rounding_bounds_and_calendar_year(self):
        for d in ("2018-12-16", "2018-12-31", "2019-01-01", "2019-01-15"):
            self.assertTrue(xi.in_label(date.fromisoformat(d), 2018))
        for d in ("2018-12-15", "2019-01-16", "2019-12-31"):
            self.assertFalse(xi.in_label(date.fromisoformat(d), 2018))

    def test_date_collision_parks_apparently_valid_pair(self):
        r = trace_case(NEXT)
        self.assertTrue(r["both_lines_valid_by_amount"])
        self.assertIsNone(r["paired_direction"])
        self.assertEqual(r["previous"]["lease_status"], "next_day")
        self.assertEqual(trace_case(date(2019, 1, 2))["previous"]["lease_status"], "other")

    def test_missing_and_zero_are_distinct(self):
        r = trace_case(OLD, prior=None)
        self.assertEqual(r["previous"]["lease_status"], "not_in_fsd")
        self.assertEqual(r["previous"]["nonblank_lease_dates_in_xml"], [str(OLD)])
        self.assertFalse(r["both_lines_valid_by_amount"])
        z = trace_case(OLD, prior="0", prior_amount=0)
        self.assertEqual(z["paired_direction"], {"with": "up", "without": "down"})
        self.assertNotEqual(trace_case(OLD)["paired_direction"], z["paired_direction"])

    def test_ambiguity_fails_closed(self):
        self.assertEqual(trace_case(OLD, repeat=True)["previous"]["lease_status"], "multiple_dates")
        self.assertEqual(trace_case(OLD, prior="7")["previous"]["lease_status"], "no_amount_match")
        self.assertFalse(
            trace_case(OLD, prior="201", prior_amount=201)["both_lines_valid_by_amount"]
        )
        self.assertEqual(xi.classify("0", [OLD], []), "no_unique_asset_date")

    def test_no_replacement_of_original_sample(self):
        old = {"2019-2": {"year": 2019}}
        pool = {i: record(cik=i, v=0) for i in range(1, 10)}
        sizes, cases = ac.select(pool, old, "test|")
        self.assertEqual((sizes["zero"], len(cases)), (8, 7))
        self.assertEqual(cases["2019-2"]["sample"], "original")
        self.assertEqual(sum(r["document"] for r in cases.values()), 3)
        self.assertEqual(ac.select(dict(reversed(list(pool.items()))), old, "test|")[1], cases)

    def test_identifiers(self):
        for acc, cik in (("bad", 2), ("0000000000-21-012345", 0), ("0000000000-21-012345", True)):
            with self.assertRaises(ValueError):
                ad.key(acc, cik)
