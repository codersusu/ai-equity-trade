"""Calendar claims cannot replace a credit timestamp."""

import json
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import TestCase

from audit import calendar_nav as c
from audit import sources


def days(start, end, missing):
    d = start
    result = []
    while d <= end:
        if d.weekday() < 5 and d not in missing:
            result.append(d)
        d += timedelta(days=1)
    return result


class CalendarNAV(TestCase):
    def test_schedule_with_exception_and_settlement_transition(self):
        dates = days(date(2008, 1, 1), date(2018, 3, 1), {date(2008, 3, 21)})
        self.assertEqual(
            c.scheduled(2008, 3, dates), (date(2008, 3, 20), date(2008, 3, 25), date(2008, 4, 30))
        )
        self.assertEqual(c.scheduled(2017, 6, dates)[1], date(2017, 6, 20))
        self.assertEqual(c.scheduled(2017, 9, dates)[1], date(2017, 9, 18))
        self.assertEqual(c.scheduled(2017, 12, dates)[2], date(2018, 1, 31))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            c.scheduled(2018, 3, dates)
        with self.assertRaisesRegex(ValueError, "month"):
            c.scheduled(2017, 10, dates)

    def test_no_later_numbers(self):
        self.assertRaisesRegex(ValueError, "scope", c.pretax, "ignored", 2012)
        row = (
            "Average Annual Total Returns (for periods ending December 31, 2008) "
            "Past One Year Past Five Years Past Ten Years SPDR Trust Return Before Taxes "
            "(1)(2) −30.10 % 2.26 % 9.40 % Return After Taxes 9.99 %"
        )
        self.assertEqual(c.pretax(row, 2008), [-3010, 226])
        with self.assertRaises(ValueError):
            c.pretax(row, 2007)

    def test_gaps_preserve_cash_and_annualization(self):
        x = c.gaps((D(100), D(120)), {}, ([], D(1)), D(1000), 2)
        self.assertEqual(x["error_bp"], 0)
        self.assertTrue(x["within_half_bp"])
        a = date(2010, 1, 29)
        y = c.gaps((D(100), D(120)), {a: D(60)}, ([(a, D(1))], D(0)), D(2100), 1)
        self.assertEqual(y["error_bp"], 100)
        self.assertFalse(y["within_wide_bounds"])

    def test_registered_counts_and_exceptions(self):
        rows = json.loads(sources.REFERENCE.read_bytes())["checks"]["spy_prospectus_reinvestment"]
        self.assertEqual(rows["plan_sha256"], sources.digest(c.PLAN))
        self.assertEqual(rows["schedule_only"]["matches_ex_record_pay"], [93, 93, 92])
        self.assertEqual(rows["schedule_only"]["exceptions"][0]["file"][0], "2006-06-16")
        self.assertEqual(
            [
                k
                for k, r in rows["dates"].items()
                if r["printed_year_end_nav_date"] != r["last_session"]
            ],
            ["2006", "2018"],
        )
        self.assertFalse(rows["dates"]["2009b"]["filed_before_reinvestment_day"])
        gaps = list(rows["pretax_differences"].values())
        self.assertEqual(len(gaps), 12)
        self.assertEqual(sum(r["contains_estimated_2006_date"] for r in gaps), 4)
        counts = [
            sum(r[m]["within_half_bp"] for r in gaps)
            for m in ("december_endpoint", "subsequent_january_diagnostic")
        ]
        self.assertEqual(counts, [9, 3])
