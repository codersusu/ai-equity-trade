from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from audit import calendars, spreads


class Clocks(TestCase):
    def setUp(self):
        self.us = {
            date(2019, 1, 2): (
                datetime(2019, 1, 2, 14, 30, tzinfo=UTC),
                datetime(2019, 1, 2, 21, tzinfo=UTC),
            ),
        }
        # The timestamp of the Sydney open is on the previous UTC date.
        self.local = {
            date(2019, 1, 3): (
                datetime(2019, 1, 2, 23, tzinfo=UTC),
                datetime(2019, 1, 3, 5, tzinfo=UTC),
            ),
        }

    def test_equal_deadline_allowed(self):
        cuts = calendars.compare(self.us, self.local)["assumed_data_cuts_et"]
        self.assertEqual(cuts["17:30"]["minimum_minutes_until_open"], 30)
        self.assertEqual(cuts["17:30"]["too_late_for_30m_lead"], 0)
        self.assertEqual(cuts["17:30"]["too_late_for_60m_lead"], 1)
        self.assertEqual(cuts["23:30"]["minimum_minutes_until_open"], -330)

    def test_holiday_remapping(self):
        self.us[date(2019, 1, 3)] = (
            datetime(2019, 1, 3, 14, 30, tzinfo=UTC),
            datetime(2019, 1, 3, 21, tzinfo=UTC),
        )
        with self.assertRaises(ValueError):
            calendars.compare(self.us, self.local)
        self.local = {
            date(2019, 1, 4): (
                datetime(2019, 1, 4, 0, tzinfo=UTC),
                datetime(2019, 1, 4, 6, tzinfo=UTC),
            )
        }
        r = calendars.compare(self.us, self.local)
        self.assertEqual(r["distinct_target_opens"], 1)
        self.assertEqual(r["us_only_labels"], 2)

    def test_missing_utc_and_truncated_window(self):
        header = ",open,close,break_start,break_end\n"
        row = "2019-01-02T00:00:00Z,2019-01-02T14:30:00Z,2019-01-02T21:00:00Z,,\n"
        end = row.replace("01-02", "09-03")
        with TemporaryDirectory() as d:
            f = Path(d) / "sched.csv"
            f.write_text(header + row + end)
            self.assertEqual(len(calendars.sessions(f)), 2)
            for bad in [row, row + row + end, row + end.replace("Z,", ",")]:
                f.write_text(header + bad)
                with self.assertRaises(ValueError):
                    calendars.sessions(f)


class RevisedRule(TestCase):
    def test_odd_lot_independent_of_fractional_and_round(self):
        header = (
            b"A|B|C|Symbol|LotSizeFlag|OrderSize|OrderType|CvrdOrderCnt|CvrdOrderQty|"
            b"CvrdOrderCnclQty|CvrdOrderExctdQty|CvrdOrderExctdAwayQty\n"
        )
        header = header[:-1] + b"|AvgEffctvSprdPct\n"
        records = [
            f"P|ARCX|202611|{s}|ODD|250|MXXNN|3|5|0|4|1|0.00009\n".encode()
            for s in spreads.EXAMPLES
        ]
        fractions = records[0].replace(b"ODD", b"FRACT")
        result = spreads.examples_odd(iter([header, fractions, *records]))
        self.assertEqual(result["SPY"]["full_bp"], "0.90000")
        self.assertEqual(result["SPY"]["shares_per_order"], "1.667")
        with self.assertRaises(ValueError):
            spreads.examples_odd(iter([header, *records, *records]))
        with self.assertRaises(ValueError):
            spreads.examples_odd(iter([header, fractions, *records[1:]]))

    def test_no_remote_fallback(self):
        with TemporaryDirectory() as directory, self.assertRaises(ValueError):
            spreads.authorized_local(Path(directory))
