import csv
import json
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit import probe_events as e
from audit import probe_prices as p
from audit import source_probe as s

DAY = date(2019, 7, 3)
OPEN = datetime(2019, 7, 3, 13, 30, tzinfo=UTC)
CLOSE = datetime(2019, 7, 3, 17, tzinfo=UTC)


def example(**extra):
    row = dict(
        zip(
            p.HEADER,
            (
                "SPY",
                str(DAY),
                "SPY",
                "REGULAR_RAW",
                "USD",
                "12.016",
                "13",
                "11",
                "12",
                "1355",
                "2019-07-03T17:05:00Z",
                "ARCX",
                "ARCX",
                "2019-07-03T13:30:01Z",
                "12.01",
                "740",
                "OPEN",
            ),
            strict=True,
        )
    )
    row.update(extra)
    return row


def csv_rows(*records):
    f = StringIO()
    writer = csv.DictWriter(f, fieldnames=p.HEADER)
    writer.writeheader()
    writer.writerows(records)
    f.seek(0)
    return f


def one(**extra):
    return p.screen({DAY: example(**extra)}, {DAY: (OPEN, CLOSE)}, {DAY: "SPY"})


class PriceTests(TestCase):
    def test_out_of_order_without_extra_dates(self):
        day = date(2019, 7, 5)
        symbols = {"SPY": {DAY: "SPY", day: "SPY"}}
        result = p.parse(csv_rows(example(date=str(day)), example()), symbols)
        self.assertEqual(set(result["SPY"]), {day, DAY})
        for rows in [
            [example(), example()],
            [example(date="2019-07-04")],
            [example(date="20190703")],
            [example(asset="ZZZ")],
            [example(date="2019-13-03")],
        ]:
            with self.assertRaises(ValueError):
                p.parse(csv_rows(*rows), symbols)
        with self.assertRaises(ValueError):
            p.parse(StringIO("symbol,date"), symbols)

    def test_price_shape_and_raw_basis(self):
        self.assertTrue(p.valid_bar(example()))
        for key, bad in (
            ("open", "nan"),
            ("high", "11"),
            ("low", "-1"),
            ("close", "1e4"),
            ("close", "Infinity"),
            ("close", "14.2"),
            ("low", "0"),
            ("shares", ""),
            ("shares", "0"),
            ("shares", "3.4"),
            ("basis", "ADJUSTED"),
            ("currency", "CAD"),
        ):
            z = one(**{key: bad})
            self.assertEqual(z["invalid_bars"], 1)
            self.assertEqual(z["missing_rows"], 0)
            self.assertFalse(z["full_sample_fields"])

    def test_through_early_close_and_new_york_cutoff(self):
        for stamp, status in (
            ("", "unknown"),
            ("2019-07-03T16:59:59Z", "before_scheduled_close"),
            ("2019-07-03T17:00:00Z", "in_range"),
            ("2019-07-04T03:30:00+00:00", "in_range"),
            ("2019-07-04T03:30:00.000001Z", "after_cutoff"),
            ("2019-07-03T14:00:00-04:00", "invalid"),
            ("2019-07-03T17:00:00", "invalid"),
            ("2019-02-31T17:00:00Z", "invalid"),
        ):
            self.assertEqual(p.availability(example(available_utc=stamp), DAY, CLOSE), status)
        self.assertEqual(one(available_utc="")["valid_shape_and_units"], 1)
        self.assertFalse(one(available_utc="")["full_sample_fields"])

    def test_auction_not_required_to_equal_daily_open(self):
        self.assertTrue(one()["full_sample_fields"])
        self.assertEqual(one()["auction_and_bar_open_differ"], 1)
        self.assertFalse(one(symbol="QQQQ")["full_sample_fields"])
        for mod, expected in [
            (dict.fromkeys(p.HEADER[11:], ""), "absent"),
            ({"primary_mic": ""}, "incomplete"),
            ({"auction_mic": "XNAS"}, "venue_mismatch"),
            ({"condition": " "}, "incomplete"),
            ({"auction_price": "NaN"}, "invalid"),
            ({"auction_shares": "0"}, "invalid"),
            ({"auction_utc": "2019-07-03T13:29:59Z"}, "invalid"),
            ({"auction_utc": "2019-07-03T17:00:01Z"}, "invalid"),
        ]:
            self.assertEqual(one(**mod)["auction"], {expected: 1})
            self.assertFalse(one(**mod)["full_sample_fields"])

    def test_holes_track_internal_days_and_trailing_missing_data(self):
        days = [DAY + timedelta(days=i) for i in [0, 2, 5, 6, 7]]
        self.assertEqual(
            p.holes(days, {days[0], days[3]}),
            [
                {"first": "2019-07-05", "last": "2019-07-08", "sessions": 2},
                {"first": "2019-07-10", "last": "2019-07-10", "sessions": 1},
            ],
        )
        self.assertEqual(p.screen({}, {DAY: (OPEN, CLOSE)}, {DAY: "SPY"})["missing_rows"], 1)

    def test_date_gaps_in_middle_of_window(self):
        dates = [date(2019, m, d) for m in range(1, 12) for d in (1, 9, 23)]
        x = p.reach(dates, set(dates) - {date(2019, 4, 9)})["walk_forward"]["month_end"]
        self.assertEqual(x["reviews"], 10)
        self.assertEqual(x["pair_present"], 10)
        self.assertEqual(x["not_listed_for_ten_ends"], 9)
        self.assertEqual(x["ten_ends_and_next"], 1)
        self.assertEqual(x["through_ten_ends_and_next"], 0)

    def test_window_counts_first_session_and_crosses_band_boundary(self):
        dates = [date(2011, 12, 30) - timedelta(days=i) for i in reversed(range(253))]
        dates.extend([date(2012, 1, 3), date(2012, 1, 4)])
        x = p.reach(dates, set(dates) - {dates[0]})
        self.assertEqual(x["development"]["daily"]["full_253_and_next"], 0)
        self.assertEqual(x["development"]["daily"]["not_listed_for_253"], 252)
        self.assertEqual(x["walk_forward"]["daily"]["full_253_and_next"], 1)
        self.assertEqual(p.reach(dates, set(dates))["development"]["daily"]["full_253_and_next"], 1)
        self.assertEqual(x["walk_forward"]["daily"]["reviews"], 1)
        self.assertNotIn("month_end", x["walk_forward"])

    def test_unavailable_fields_never_silently_grant_approval(self):
        negative = json.loads(s.RESULT.read_bytes())["sample_prices"]
        self.assertEqual(negative["SPY"]["missing_rows"], 191)
        self.assertEqual(negative["QQQ"]["missing_rows"], 1779)
        q = negative["QQQ"]["calendar_only"]["development"]["month_end"]
        self.assertEqual(
            (q["reviews"], q["pair_present"], q["ten_ends_and_next"], q["full_253_and_next"]),
            (144, 68, 59, 56),
        )
        self.assertTrue(all(not row["full_sample_fields"] for row in negative.values()))


class EventTests(TestCase):
    def test_no_duplicate_keys_wrong_types_or_unknown_fields(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            e.parse('{"a":{"first":"1","first":"2"}}')
        with self.assertRaisesRegex(ValueError, "duplicate"):
            e.parse('{"a":{},"a":{}}')
        with self.assertRaises(ValueError):
            e.parse("[]")
        for wrong in [{"b": {}}, {"a": {"other": "x"}}, {"a": {"first": 7}}, {"a": []}]:
            with self.assertRaises(ValueError):
                e.compare({"a": {"first": "7"}}, wrong)

    def test_exact_cents_unrounded_ratios_and_quarantine(self):
        expected = {
            e.REVIEW: {"payment_status": "QUARANTINED"},
            "MERGER": {"units_per_old": "0.5427", "fixed_cents": "625"},
        }
        got = {"MERGER": {"units_per_old": "0.542700", "fixed_cents": "6.25"}}
        result = e.compare(expected, got)
        self.assertEqual(
            result["counts"], {"complete": 0, "matches": 1, "missing": 1, "different": 1}
        )
        self.assertNotIn("6.25", json.dumps(result))
        self.assertTrue(result["cases"][e.REVIEW]["manual_payment_review"])
        self.assertFalse(e.matches("units_per_old", "0.542699", "0.5427"))
        self.assertFalse(e.matches("units_per_old", "5.427e-1", "0.5427"))
        self.assertFalse(e.compare(expected, expected)["approval"])
        self.assertTrue(e.compare(expected, expected)["cases"][e.REVIEW]["manual_payment_review"])

    def test_generate_blanks_without_data_or_requests(self):
        with patch.object(s, "inputs") as fetch:
            for name in ("events", "bars"):
                f = StringIO()
                with redirect_stdout(f):
                    s.main(["--template", name])
                if name == "events":
                    blank = e.parse(f.getvalue())
                    self.assertEqual(len(blank), 17)
                    self.assertTrue(
                        all(v is None for fields in blank.values() for v in fields.values())
                    )
                else:
                    self.assertEqual(tuple(next(csv.reader(StringIO(f.getvalue())))), p.HEADER)
            fetch.assert_not_called()

    def test_local_checks_and_fetch_are_mutually_exclusive(self):
        with patch.object(s, "inputs") as fetch, redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit):
                s.main(["--fetch", "--events", "local"])
            with self.assertRaises(SystemExit):
                s.main(["--events", "x", "--bars", "y"])
            with self.assertRaises(SystemExit):
                s.main(["--require"])
            fetch.assert_not_called()

    def test_malformed_input_and_incomplete_result_no_vendor_echo(self):
        saved = json.loads(s.RESULT.read_bytes())
        out = StringIO()
        with (
            TemporaryDirectory() as d,
            patch.object(s, "inputs", return_value=({}, saved["primary_sha256"])),
            patch.object(s, "facts", return_value={"a": {"field": "1"}}),
        ):
            f = Path(d) / "local"
            f.write_text('{"a":{"field":"DO_NOT_ECHO"}}')
            with self.assertRaises(SystemExit) as err, redirect_stdout(out):
                s.main(["--events", str(f), "--require"])
            self.assertEqual(err.exception.code, 1)
            self.assertNotIn("DO_NOT_ECHO", out.getvalue())
            self.assertFalse(json.loads(out.getvalue())["approval"])
            f.write_text('{"DO_NOT_ECHO":[]}')
            with self.assertRaises(SystemExit) as err, redirect_stderr(out):
                s.main(["--events", str(f)])
            self.assertEqual(err.exception.code, 2)
            self.assertNotIn("DO_NOT_ECHO", out.getvalue())
