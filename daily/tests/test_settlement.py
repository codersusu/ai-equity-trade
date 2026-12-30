"""Synthetic archives and date checks. No investor-level settlement inference."""

from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from audit import settlement as s


def stream(row, count=1, total=7):
    return BytesIO(
        s.HEADER
        + b"\r\n"
        + row
        + b"\n"
        + f"Trailer record count {count}\nTrailer total quantity of shares {total}\n".encode(
            "ascii"
        )
    )


class ClockEvidenceTests(TestCase):
    def setUp(self):
        self.row = b"20110323|A00000000|QQQQ|7|SYNTHETIC|."
        self.bounds = s.span("201103b")

    def test_part_limits_and_leap_date(self):
        self.assertEqual(self.bounds, (date(2011, 3, 15), date(2011, 3, 31)))
        self.assertEqual(s.span("201202b")[1], date(2012, 2, 29))
        self.assertEqual(s.span("201103a")[1], date(2011, 3, 14))
        with self.assertRaises(ValueError):
            s.span("201103c")

    def test_missing_price_is_not_zero(self):
        counts, obs, syms = s.cns_member(stream(self.row), *self.bounds)
        day = date(2011, 3, 23)
        self.assertEqual(counts["rows"], 1)
        self.assertEqual(obs, {day})
        self.assertIsNone(syms[day][2])

    def test_incorrect_or_missing_trailer_stops_import(self):
        for f in [
            stream(self.row, 0),
            stream(self.row, total=8),
            BytesIO(s.HEADER + b"\n" + self.row + b"\n"),
        ]:
            with self.assertRaises(ValueError):
                s.cns_member(f, *self.bounds)

    def test_partition_weekend_and_non_numeric_quantity(self):
        for r in (
            self.row.replace(b"0323", b"0314"),
            self.row.replace(b"0323", b"0319"),
            self.row.replace(b"|7|", b"|x|"),
        ):
            with self.assertRaises(ValueError):
                s.cns_member(stream(r), *self.bounds)

    def test_historical_separator_counted_not_treated_as_quote(self):
        extra = b"20041230|B00000000|SYN|7|SYN|THETIC|."
        c, _, q = s.cns_member(stream(extra), *s.span("2004q4"))
        self.assertEqual(c["extra_separator_rows"], 1)
        self.assertFalse(q)
        with self.assertRaises(ValueError):
            s.cns_member(stream(extra.replace(b"|SYN|7", b"|QQQ|7")), *s.span("2004q4"))
        with self.assertRaises(ValueError):
            s.cns_member(stream(extra.replace(b"20041230", b"20110323")), *self.bounds)

    def test_duplicate_symbol_observation_or_wrong_member(self):
        with self.assertRaises(ValueError):
            s.cns_member(stream(self.row + b"\n" + self.row, 2, 14), *self.bounds)
        with TemporaryDirectory() as folder:
            p = Path(folder) / "archive.zip"
            with ZipFile(p, "w") as archive:
                archive.writestr("a.txt", stream(self.row).getvalue())
            with self.assertRaises(ValueError):
                s.read_cns(p, "201103b")

    def test_single_dated_label_does_not_merge_other_text(self):
        text = 'QQQQ Market Symbol: Test on X under the symbol "QQQ." CUSIP: B0000 A 111'
        self.assertEqual(s.filing_symbol(text), ("QQQ", "B0000A111"))
        for bad in (text.replace("Market Symbol:", "Narrative:"), text + " " + text):
            with self.assertRaises(ValueError):
                s.filing_symbol(bad)

    def test_distinct_calendars_can_have_the_same_count(self):
        a, b, c, d = [date(2019, 1, i) for i in [3, 4, 7, 8]]
        self.assertEqual(s.interval({a, b, d}, a, d), 2)
        self.assertEqual(s.interval({a, b, c}, a, d), 2)
        self.assertEqual(s.interval({a, b, c}, c, d), 0)
