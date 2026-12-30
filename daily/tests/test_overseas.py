import json
from datetime import date, datetime, time, timedelta
from unittest import TestCase

from audit import overseas as o
from audit import sources
from audit.calendars import NY


class OpeningTests(TestCase):
    def test_strictly_after_close_but_inclusive_for_minimum_lead(self):
        close = datetime(2019, 4, 25, 16, tzinfo=NY)
        opens = [close, close + timedelta(hours=1), close + timedelta(days=1)]
        self.assertEqual(o.opportunity(close, opens, close, 0), (1, 1))
        self.assertEqual(o.opportunity(close, opens, close + timedelta(minutes=30), 30), (1, 1))
        self.assertEqual(o.opportunity(close, opens, close + timedelta(minutes=31), 30), (1, 2))
        with self.assertRaisesRegex(ValueError, "exhausted"):
            o.opportunity(close, opens, close + timedelta(days=1), 30)
        with self.assertRaisesRegex(ValueError, "timezone"):
            o.opportunity(close.replace(tzinfo=None), opens, close, 0)
        with self.assertRaisesRegex(ValueError, "cut"):
            o.opportunity(close, opens, close - timedelta(minutes=2), 10)

    def test_original_review_does_not_move_to_monday_in_retrospect(self):
        last = date(2001, 9, 10)
        boundary = o.period_guard(last, "week_end")
        self.assertEqual(boundary, datetime(2001, 9, 15, 0, tzinfo=NY))
        self.assertEqual(
            o.period_guard(date(2019, 8, 30), "month_end"), datetime(2019, 9, 1, 0, tzinfo=NY)
        )
        self.assertEqual(
            o.period_guard(date(2019, 12, 31), "month_end"), datetime(2020, 1, 1, 0, tzinfo=NY)
        )
        self.assertEqual(
            o.period_guard(date(2000, 2, 28), "month_end"), datetime(2000, 3, 1, 0, tzinfo=NY)
        )

    def test_no_extra_trades_for_a_shared_open(self):
        t = datetime(2019, 1, 1, tzinfo=NY)
        seq = [t, t + timedelta(hours=24), t + timedelta(hours=96)]
        r = o.summarize([(0, 2), (1, 2), (1, 1)], seq)
        self.assertEqual(r["miss_first"], 2)
        self.assertEqual(r["miss_more_than_one"], 1)
        self.assertEqual(r["distinct_feasible_opens"], 2)
        self.assertEqual(r["median_extra_hours_if_deferred"], 84)

    def test_guard_late_schedule_with_independent_calendar_logic(self):
        first = date(2000, 1, 3)
        for offset in range(7160):
            d = first + timedelta(days=offset)
            if d.weekday() > 4:
                continue
            saturday = d
            while saturday.weekday() != 5:
                saturday += timedelta(days=1)
            month = d
            while month.month == d.month:
                month += timedelta(days=1)
            self.assertEqual(o.period_guard(d, "week_end"), datetime.combine(saturday, time(), NY))
            self.assertEqual(o.period_guard(d, "month_end"), datetime.combine(month, time(), NY))

    def test_long_sample_is_clock_only(self):
        result = json.loads(sources.REFERENCE.read_bytes())["checks"]["overseas_review_clock"]
        self.assertEqual(result["us_close_last"], "2019-08-30")
        self.assertEqual(set(result["markets"]), set(sources.MICS))
        for market in result["markets"].values():
            for kind, n in (("daily", 4947), ("week_end", 1026), ("month_end", 236)):
                s = market[kind]
                self.assertEqual(s["us_reviews"], n)
                self.assertGreaterEqual(
                    s["period_guard"]["miss_first"], s["23:30_plus_30m"]["miss_first"]
                )
                self.assertEqual(s["17:30_plus_30m"]["miss_first"], 0)
        jp = result["markets"]["XTKS"]
        self.assertEqual(jp["daily"]["23:30_plus_30m"]["max_extra_hours_if_deferred"], 264)
        self.assertEqual(jp["week_end"]["late_clock_context"]["deferred_by_us_weekday"]["Fri"], 0)
