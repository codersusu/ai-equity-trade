from datetime import date, datetime, time
from unittest import TestCase

from audit import reading_clock as rc
from audit.calendars import NY


class ReceiptTests(TestCase):
    def setUp(self):
        dates = [
            date.fromisoformat("2019-" + s)
            for s in ("07-25", "07-26", "07-29", "07-30", "07-31", "08-01", "08-02", "08-05")
        ]
        self.series = {t: rc.timeline(dates, time.fromisoformat(t)) for t in ("17:30", "23:30")}

    def test_receipt_at_cut_and_later(self):
        t = datetime(2019, 7, 25, 17, 30, tzinfo=NY)
        b = t.replace(second=1)
        order, d = rc.compare_pair(t, b, self.series)
        self.assertEqual(order["received"], "8k_first")
        self.assertEqual(order["17:30_daily"], "8k_first")
        self.assertEqual(order["23:30_daily"], "tie")
        self.assertEqual(order["17:30_week_end"], "tie")
        self.assertEqual(order["23:30_month_end"], "tie")
        self.assertEqual(d["17:30"]["daily"], ["2019-07-26", "2019-07-29"])
        self.assertEqual(d["17:30"]["month_end"], ["2019-08-01"] * 2)

    def test_no_synthetic_lead_when_clock_missing(self):
        t = datetime(2019, 7, 25, 17, 30, tzinfo=NY)
        order, _ = rc.compare_pair(None, t, self.series)
        self.assertEqual(set(order.values()), {"unknown"})
        with self.assertRaises(ValueError):
            rc.potential(self.series["17:30"]["daily"], t.replace(tzinfo=None))

    def test_10q_can_be_first(self):
        early = datetime(2019, 7, 25, 15, 0, tzinfo=NY)
        late = datetime(2019, 7, 29, 15, 0, tzinfo=NY)
        order, d = rc.compare_pair(late, early, self.series)
        self.assertEqual(order["received"], "10q_first")
        self.assertEqual(order["17:30_week_end"], "10q_first")
        self.assertEqual(d["17:30"]["week_end"], ["2019-08-05", "2019-07-29"])
        out = rc.summary([{"timing": order, "seconds_to_10q_from_8k": -10}])
        self.assertEqual(out["comparison"]["received"]["10q_first"], 1)

    def test_right_censoring(self):
        t = datetime(2019, 7, 31, 18, 0, tzinfo=NY)
        order, _ = rc.compare_pair(t, t, self.series)
        self.assertEqual(order["17:30_month_end"], "unknown")
        self.assertEqual(order["23:30_month_end"], "tie")
