import json
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from audit import factor_audit as mom
from audit import style_discrepancies as review
from audit import style_formats as fmt
from audit import styles_inputs as src
from audit.sources import digest


def rows(k="profit"):
    yield "This file was created using the 202610 Bloomberg database."
    if k == "ff5":
        yield "Mkt-RF SMB HML RMW CMA RF"
    else:
        yield "Average Value Weighted Returns -- Monthly"
        yield "   Small     Big"
        yield " Low   2  High  Low  2 High"
    yield "199901   999.9"
    for t in mom.months():
        yield f"{t} 1.05 -0.5 2.8 -10.0 0 1.0"
    raise AssertionError("end of development window ignored")


class TwinFormats(TestCase):
    def test_text_formats_stop(self):
        for k in ("ff5", "profit"):
            _, v = fmt.txt(rows(k), "Japan", k)
            self.assertEqual(list(v), mom.months())
            self.assertEqual(v[201112], (105, -50, 280, -1000, 0, 100))

    def test_bad_text_headers_and_fields(self):
        for old, new in (
            ("Monthly", "Annual"),
            ("Small", "Big"),
            ("High", "Low"),
            ("200412", "200411"),
            ("1.05", "-99.99"),
            ("2.8", "NaN"),
        ):
            with self.assertRaises(ValueError):
                fmt.txt((s.replace(old, new) for s in rows()), "Japan", "profit")

    def test_not_a_twin(self):
        with self.assertRaises(ValueError):
            fmt.txt(rows(), "US", "profit")

    def test_local_checks_precede_network(self):
        with TemporaryDirectory() as d:
            for url in (
                "https://example.org/a.zip",
                fmt.historical(2024)[1].replace("2024", "2023"),
            ):
                with self.assertRaisesRegex(ValueError, "unregistered archive"):
                    src.check({"url": url, "sha256": "a" * 64, "bytes": 100}, url, True, Path(d))

    def test_alt_headers_do_not_hide_vintage_changes(self):
        tag, data = fmt.txt(rows(), "Japan", "profit")
        other = dict(data)
        other[200812] = tuple(D(0) for _ in range(6))
        info = fmt.match((tag, data), ("202509 Bloomberg", other))
        self.assertEqual(
            info,
            {
                "same_provider_stamp": False,
                "txt_stamp": "202509 Bloomberg",
                "cells": 864,
                "different": 5,
                "max_abs_bp": 1000,
            },
        )


class Discrepancies(TestCase):
    def test_tied_worst_and_tolerance(self):
        a = {1: D(-1), 2: D(5), 3: D(0), 4: D(1)}
        b = {1: D(1), 2: D(3), 3: D(2), 4: D("2.5")}
        result = review.discrepancy(a, b, {1: [D(2)]}, D("1.5"))
        self.assertEqual(result["outside"], [1, 2, 3])
        self.assertEqual(result["worst"]["month"], 1)
        self.assertEqual(result["sign_changes_outside"], 2)
        self.assertEqual(result["strict_reversals_outside"], 1)

    def test_same_writes_no_worst_case(self):
        a = {1: D(25)}
        self.assertIsNone(review.discrepancy(a, a, {}, D(0))["worst"])

    def test_cached_versions(self):
        data = json.loads(fmt.RESULT.read_bytes())
        self.assertEqual(data["original_report_sha256"], digest(src.REPORT))
        self.assertEqual(data["spec_sha256"], digest(fmt.PLAN))
        formats = data["check_formats"]
        self.assertEqual(sum(r["cells"] for r in formats.values()), 7488)
        self.assertEqual(sum(r["different"] for r in formats.values()), 0)
        self.assertEqual(len(data["sources"]), 13)
        self.assertEqual(
            [
                len(data["us_same_release_comparisons"][str(y)]["market_ff5_minus_ff3"]["outside"])
                for y in fmt.YEARS
            ],
            [0, 0, 0, 23],
        )
