from datetime import date, timedelta
from decimal import Decimal as D
from io import BytesIO
from unittest import TestCase

from audit import panel_coverage as coverage
from audit import panel_inputs as p


class Counts(TestCase):
    def setUp(self):
        self.days = [date(2020, 1, 1) + timedelta(days=i) for i in range(60)]
        self.early = date(2019, 3, 29)
        self.recent = self.days[36]

    def test_duplicates_in_last_day_count_once(self):
        def row(day, name, n):
            v = ["0"] * len(p.identity.HEADER)
            v[:3] = day.strftime("%Y%m%d"), "Stock", name
            v[16] = str(n)
            return v

        cells = [p.identity.HEADER] + [row(day, "A", 1) for day in self.days[5:]]
        cells.extend([row(day, "B", 1) for day in self.days[6:]])
        cells.extend([row(day, "C", 1) for day in self.days[:-1]])
        cells += [row(self.days[-1], "B", 1), row(self.days[-1], "A", 0)]
        panel, dup, amounts = p.active_symbols(iter(cells), self.days)
        self.assertEqual(list(panel), ["A"])
        self.assertEqual(dup, {"A", "B"})
        self.assertEqual(amounts["positive_final_day"], 2)
        self.assertEqual(amounts["of_these_duplicate_stock_day"], 1)

    def test_joint_days_and_separate_endpoints(self):
        active = {"A": set(self.days[5:])}
        data = [(t, "123456789", "A", D(2)) for t in (self.early, *self.days[5:])]

        def check(stamps):
            return coverage.symbol_coverage(
                active, set(), p.records(stamps, active), self.days, self.early, self.recent
            )

        d = check(data)
        self.assertEqual(d["strict"]["at_least_55_joint_with_final_and_both_endpoints"], 1)
        self.assertEqual(d["loose"]["median_price_days"], 55)
        self.assertEqual(check(data[1:])["loose"]["both_older_endpoints"], 0)
        edit = data[:1] + [(self.days[0], "123456789", "A", D(3))] + data[2:]
        s = check(edit)
        self.assertEqual(s["loose"]["at_least_55"], 1)
        self.assertEqual(s["loose"]["at_least_55_joint"], 0)

    def test_symbol_changes_are_not_silently_admitted(self):
        active = {"X": set(self.days)}
        assignments = [(d, "A12345678", "X", D(1)) for d in self.days]
        for extra in (
            (self.days[0], "A12345678", "X", D(1)),
            (self.early, "B12345678", "X", D(1)),
            (self.early, "A12345678", "OLD", D(1)),
        ):
            r = coverage.symbol_coverage(
                active,
                set(),
                p.records([*assignments, extra], active),
                self.days,
                self.early,
                self.recent,
            )
            self.assertEqual(r["loose"]["all_60_joint"], 1)
            self.assertEqual(r["strict"]["keys"], 0)
            self.assertIsNone(r["strict"]["max_joint_days"])

    def test_reported_values_require_unique_reference(self):
        closing = {
            "a": [D("4.01")],
            "b": [D("4.0101")],
            "c": [D(4), D(4)],
            "d": [None],
            "e": [D(4)],
        }
        amounts = dict.fromkeys(closing, D(4))
        amounts["e"] = None
        self.assertEqual(
            coverage.mark_comparison(closing, amounts),
            {"one_closing_reference": 3, "usable_mark_and_reference": 2, "within_one_cent": 1},
        )

    def test_price_dates_and_absence(self):
        days = [date(2020, 2, d) for d in (14, 18, 19)]
        body = (
            p.settlement.HEADER
            + b"\n20200218|012345678|Fake|100|sample|.\n20200218|987654321|test|55|other|12.40\n"
        )
        tail = b"Trailer record count 2\nTrailer total quantity of shares 155\n"
        a = list(p.cns_rows(BytesIO(body + tail), "202002b", days, {days[0]}))
        self.assertEqual([r[2] for r in a], ["Fake", "test"])
        self.assertIsNone(a[0][-1])
        self.assertEqual(a[1][-1], D("12.4"))
        self.assertEqual(a[1][0], days[0])
        with self.assertRaises(ValueError):
            list(p.cns_rows(BytesIO(body), "202002b", days, {days[0]}))

    def test_index_months_are_not_fixed_days(self):
        start = date(2018, 12, 1)
        clock = [t for i in range(430) if (t := start + timedelta(days=i)).weekday() < 5]
        days, early, late = p.window(clock, "2019_q4")
        self.assertEqual(
            (days[-1], early, late), (date(2019, 12, 31), date(2018, 12, 31), date(2019, 11, 29))
        )
        self.assertEqual(len(days), 60)
