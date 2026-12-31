"""Calendar, instrument, denomination and rounding checks with small synthetic examples."""

import json
import unittest
from datetime import date
from decimal import Decimal as D
from io import BytesIO

from audit.archive_closes import (
    CLOCK,
    clock_summary,
    match,
    member,
    price_groups,
    screen,
)
from audit.archive_sources import extra_cns, snapshots
from audit.settlement import HEADER
from audit.sources import REFERENCE, digest
from audit.vintage_prices import FOLLOWUP, PLAN, at_least_5bp, fields, schedule_counts


class VintageTests(unittest.TestCase):
    def setUp(self):
        self.dates = list(
            map(date.fromisoformat, ["2007-12-28", "2007-12-31", "2008-01-02", "2008-01-03"])
        )
        self.a, self.b, self.c, self.d = self.dates
        self.row = (D(100), D(101), D(99), D(100), 100)
        self.pin = dict.fromkeys(self.dates, self.row)

    def test_inclusive_bp_strict_cents(self):
        self.assertTrue(at_least_5bp(D("99.95"), D(100)))
        self.assertFalse(at_least_5bp(D("99.95001"), D(100)))
        r = fields({self.b: (D("100.01"), D(101), D(99), D("100.05"), 99)}, self.pin)
        self.assertEqual(r["open"]["gt_1c"], 0)
        self.assertEqual(r["close"]["ge_5bp"], 1)
        self.assertEqual(r["different"]["volume"], 1)
        self.assertEqual(r["close"]["first_max_date"], str(self.b))

    def test_scale_and_missing(self):
        self.assertEqual(fields({}, self.pin), {"overlap": 0})
        with self.assertRaises(ValueError):
            fields({self.a: (D(50), D(90), D(50), D(100), 20)}, self.pin)

    def test_iso_week_and_month_are_different(self):
        old = self.pin.copy()
        old[self.b] = (*self.row[:3], D("100.2"), 99)
        old[self.c] = (D("100.05"), *self.row[1:])
        x = schedule_counts(self.dates, old, self.pin)
        # 31 December 2007 is in ISO week 1 of 2008.
        self.assertEqual(x["day"]["pairs"], 3)
        self.assertEqual(x["week"]["pairs"], 1)
        self.assertEqual(x["week"]["either_ge_5bp"], 0)
        for k in ("close", "open", "either"):
            self.assertEqual(x["month"][k + "_ge_5bp"], 1)

    def test_no_bridging_across_missing_bars(self):
        old = self.pin.copy()
        del old[self.b]
        test = schedule_counts(self.dates, old, self.pin)
        self.assertEqual(test["day"]["incomplete"], 2)
        self.assertEqual(test["month"]["both_incomplete"], 0)
        test = schedule_counts(self.dates, old, old)
        self.assertEqual(test["month"]["both_incomplete"], 1)
        self.assertEqual(test["month"]["either_ge_5bp"], 0)

    def test_no_carried_or_imputed_price(self):
        first, last = date(2007, 12, 1), date(2007, 12, 31)
        record = HEADER + b"\r\n20071231|123456789|QQQQ|99|test|.\r\n"
        tail = b"Trailer record count 1\r\nTrailer total quantity of shares 99\r\n\x1a"
        data, days, selected = member(BytesIO(record + tail), first, last)
        self.assertEqual(data["records"], 1)
        self.assertEqual(days, {self.b})
        self.assertIsNone(selected[0][-1])
        for bad in (record, record + tail.replace(b" 99", b" 98"), record + tail + b"\n" + record):
            with self.assertRaises(ValueError):
                member(BytesIO(bad), first, last)

    def test_known_no_trailer_period(self):
        record = HEADER + b"\n20080929|123456789|QQQQ|99|test|2.50\r\n\r\n"
        data, _, selected = member(BytesIO(record), date(2008, 9, 1), date(2008, 9, 30))
        self.assertEqual(data["without_trailer"], 1)
        self.assertEqual(selected[0][3], D("2.50"))
        with self.assertRaises(ValueError):
            member(BytesIO(record + record), date(2008, 9, 1), date(2008, 9, 30))

    def test_duplicate_reference_date_excluded(self):
        selected = [
            (self.b, "qqqq", "X", None),
            (date(2008, 1, 1), "qqqq", "X", D(2)),
            (self.c, "qqqq", "X", D(2)),
            (self.d, "qqqq", "X", D(3)),
        ]
        samples, report = screen(selected, self.dates, set(self.dates), {"qqqq"}, {"X": "key"})
        self.assertEqual(samples, {self.c: D(3)})
        self.assertEqual(report["counts"]["ambiguous_prior_dates"], 1)
        self.assertEqual(report["counts"]["label_not_xnys"], 1)

    def test_separate_price_and_settlement_dates(self):
        prices = {self.a: D(100), self.b: D("100.01"), self.c: D("99.95")}
        labels = {self.a: self.b, self.b: self.c, self.c: self.d}
        parts = price_groups(prices, self.dates, labels, self.b, self.c)
        self.assertEqual(parts["through_quote_cut"], [self.a, self.b])
        self.assertEqual(parts["from_threshold_change"], [self.b, self.c])
        self.assertEqual(parts["month_end"], [self.b])
        metrics = clock_summary(parts["through_quote_cut"], prices, self.pin, self.pin)
        self.assertEqual(metrics["median_abs_bp"], 0.5)
        self.assertEqual(
            match(prices, dict.fromkeys(prices, D(100)))["within_one_cent_inclusive"], 2
        )

    def test_plan_and_aggregate_counts(self):
        data = json.loads(REFERENCE.read_bytes())["checks"]["archived_prices"]
        self.assertEqual(data["plan_sha256"], digest(PLAN))
        self.assertEqual(data["followup_sha256"], digest(FOLLOWUP))
        self.assertEqual(data["cns"]["spy_clock"]["plan_sha256"], digest(CLOCK))
        self.assertEqual(len(snapshots()), 29)
        self.assertEqual(len(extra_cns()), 58)
        for name in ("spy", "qqq"):
            r = data["cns"][name]["counts"]
            self.assertEqual(r["unique_prior_dates"] + r["no_label_for_session"], 1588)
        for rev, clock in data["cns"]["spy_clock"]["by_version"].items():
            for groups in (
                ("after_quote_cut", "through_quote_cut"),
                ("before_threshold_change", "from_threshold_change"),
                ("month_end", "other_days"),
                tuple(k for k in clock if k.startswith("year_")),
            ):
                aggregate = data["cns"]["spy"]["daily_closes"][rev]
                self.assertEqual(sum(clock[k]["exact"] for k in groups), aggregate["exact"])
                self.assertEqual(sum(clock[k]["n"] for k in groups), aggregate["paired"])
