from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from audit import cadence


class CalendarTests(TestCase):
    def test_iso_crossing_and_weekday_closures(self):
        for a, b, w, m in [
            ("2018-12-31", "2019-01-02", False, True),
            ("2019-04-18", "2019-04-22", True, False),
            ("2001-09-10", "2001-09-17", True, False),
            ("2012-10-26", "2012-10-31", True, False),
            ("2012-10-31", "2012-11-01", False, True),
            ("2019-05-31", "2019-06-03", True, True),
        ]:
            keys = cadence.time_keys(date.fromisoformat(a), date.fromisoformat(b))
            self.assertEqual(keys, {"week_end": w, "month_end": m, "daily": True})
        with self.assertRaises(ValueError):
            cadence.time_keys(date(2019, 1, 1), date(2019, 1, 1))

    def test_10_levels_and_11_return_intervals(self):
        marks = [i * 21 for i in range(13)]
        self.assertEqual(
            cadence.month_windows(marks),
            {
                "a_oldest_age_sessions": 189,
                "a_mean_age_sessions": 94.5,
                "b_formation_sessions": 231,
                "b_skip_sessions": 21,
            },
        )
        marks[-1] += 2
        w = cadence.month_windows(marks)
        self.assertEqual(w["a_mean_age_sessions"], 96.3)
        self.assertEqual(w["b_skip_sessions"], 23)
        self.assertEqual(w["b_formation_sessions"], 231)
        with self.assertRaises(ValueError):
            cadence.month_windows(marks[1:])
        with self.assertRaises(ValueError):
            cadence.month_windows(marks[:-1] + [marks[-2]])

    def test_retry_slots_exclude_next_review(self):
        # Sell at session 0. With lag 3, at most slots 3,4,5 before next review at 6.
        self.assertEqual(
            cadence.delay_counts([1, 2, 3, 4, 5, 6], 3),
            {"no_buy_slot": 3, "one_or_two_slots": 2, "at_least_three_slots": 1},
        )
        with self.assertRaises(ValueError):
            cadence.delay_counts([0], 1)

    def test_synthetic_calendar_no_future_dependency(self):
        start = date(1998, 1, 1)
        dates = [
            start + timedelta(days=i)
            for i in range((date(2002, 1, 1) - start).days)
            if (start + timedelta(days=i)).weekday() < 5
        ]
        actual = cadence.period(dates, set(), 2000, 2000)
        self.assertEqual(actual["schedule"]["month_end"]["observations"], 12)
        self.assertEqual(
            actual["schedule"]["month_end"]["first_last_signal_close"], ["1999-12-31", "2000-11-30"]
        )
        self.assertEqual(
            actual, cadence.period([d for d in dates if d.year < 2001], set(), 2000, 2000)
        )
        without_march = [d for d in dates if d.year != 2000 or d.month != 3]
        with self.assertRaises(ValueError):
            cadence.period(without_march, set(), 2000, 2000)

    def test_calendar_days_include_exactly_thirty(self):
        dates = [
            date.fromisoformat(x) for x in ("2018-12-31", "2019-01-02", "2019-02-01", "2019-03-04")
        ]
        t = cadence.schedule_summary(dates, set(), [1, 2, 3])
        self.assertEqual(t["potential_session_gaps_up_to_30_days"], 1)
        self.assertEqual(t["potential_session_gaps_in_days"], {"30": 1, "31": 1})

    def test_local_time_and_session_duplicates(self):
        with TemporaryDirectory() as work:
            p = Path(work) / "fake.csv"
            header = ",open,close\n"
            a = "1998-01-02T00:00:00Z,1998-01-02T14:30:00Z,1998-01-02T21:00:00Z\n"
            b = "2021-12-31T00:00:00Z,2021-12-31T14:30:00Z,2021-12-31T21:00:00Z\n"
            for rows in [
                a + a + b,
                a.replace("14:30", "13:30") + b,
                a + b.replace("21:00", "21:01"),
            ]:
                p.write_text(header + rows)
                with self.assertRaises(ValueError):
                    cadence.read_calendar(p)
