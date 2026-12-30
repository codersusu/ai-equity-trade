"""Arithmetic tests for the published factor cross-check, including holdout boundaries."""

import json
import unittest
from decimal import Decimal as D

import numpy as np

from audit import factor_audit as f
from audit import sources


def block(fields=",Mom", v="  2.50"):
    yield "This file was created using the 202610 CRSP database."
    yield fields
    yield "199912   ,non-numeric earlier value"
    for m in f.months():
        yield f"{m}   ,{v}"
    raise AssertionError("the reader requested out-of-window observations")


class FactorAuditTests(unittest.TestCase):
    def test_calendar_and_exclusion_boundary(self):
        stamp, rows = f.read_block(block(), "US", "mom")
        self.assertEqual(stamp, "202610 CRSP")
        self.assertEqual((len(rows), min(rows), max(rows)), (144, 200001, 201112))
        self.assertEqual(rows[200904], (D(250),))
        self.assertEqual(rows[201112], (D(250),))

    def test_empty_wrong_missing_and_dates(self):
        with self.assertRaises(ValueError):
            f.read_block(iter([]), "US", "market")
        for bad in ["-999.00", "-99.99", "NaN", "Inf"]:
            with self.assertRaisesRegex(ValueError, "missing or nonfinite"):
                f.read_block(block(v=bad), "US", "mom")
        for hdr in [",WML", ",Mkt-RF,SMB,HML,RF", ",Mom,Extra"]:
            with self.assertRaisesRegex(ValueError, "series columns"):
                f.read_block(block(fields=hdr), "US", "mom")
        for replacement in ["201201", "200002", "199901", "200013"]:
            changed = (r.replace("200003", replacement) for r in block())
            with self.assertRaises(ValueError):
                f.read_block(changed, "US", "mom")

    def test_value_weight_only(self):
        text = ",".join(f.COLUMNS["cells"])
        with self.assertRaisesRegex(ValueError, "time or weighting"):
            f.read_block(block(fields=text), "US", "cells")
        data = block(fields=text, v="1,2,3,4,5,6")

        def lines():
            yield next(data)
            yield "Average Value Weighted Returns -- Monthly"
            yield from data

        _, cells = f.read_block(lines(), "US", "cells")
        self.assertEqual(cells[200001], (D(100), D(200), D(300), D(400), D(500), D(600)))
        with self.assertRaisesRegex(ValueError, "unknown file version"):
            f.read_block(block(), "Japan", "mom")

    def test_spread_not_large_long_return(self):
        cells = tuple(map(D, (-90, 0, 20, 20, 30, 10)))
        diff = f.difference(cells, (D(50),), tuple(map(D, (16, 0, 0, 4))))
        self.assertEqual(diff["W-M"], D(-5))
        self.assertEqual(diff["BW-M"], D(-10))
        self.assertEqual(diff["BW-BN"], D(-20))
        self.assertEqual(diff["M-L"], D(55))
        self.assertEqual(diff["W-L"], diff["posted"])
        self.assertEqual(f.summarize([diff])["posted_positive_BW_not_above_M"], 1)
        series = {m: diff for m in f.months()}
        self.assertTrue(f.inspect(series)["within_rounding"])
        series[200001] = {**diff, "posted": D("51.5")}
        self.assertTrue(f.inspect(series)["within_rounding"])
        series[201112] = {**diff, "posted": D(52)}
        self.assertEqual(f.inspect(series)["above_1_5bp"], 1)
        self.assertFalse(f.inspect(series)["within_rounding"])

    def test_hac_with_independent_convolution_identity(self):
        values = np.array([i**2 % 11 - i % 5 for i in range(144)], dtype=float)
        centered = values - values.mean()
        for lag in (0, 1, 6, 12):
            alt = (
                np.linalg.norm(np.convolve(centered, np.ones(lag + 1)))
                / np.sqrt(lag + 1)
                / len(values)
            )
            self.assertAlmostEqual(float(f.hac_se(list(map(D, values)), lag)), alt, places=13)
        with self.assertRaises(ValueError):
            f.hac_se([D(0)] * 12, 12)

    def test_report_does_not_change_configurations_or_dates(self):
        reference = json.loads(sources.REFERENCE.read_bytes())["checks"]["published_momentum"]
        self.assertEqual(reference["window"], [200001, 201112])
        self.assertEqual(reference["spec_sha256"], sources.digest(f.PLAN))
        self.assertEqual(set(reference["regions"]), set(f.REGIONS))
        for item in reference["regions"].values():
            self.assertEqual(item["full"]["months"], 144)
            self.assertEqual(item["above_1_5bp"], 0)
            self.assertLessEqual(item["absolute_max_deviation_bp"], 1.5)
            self.assertEqual(item["april_2009"]["months"], 1)
        self.assertEqual(reference["regions"]["US"]["full"]["posted_positive_BW_not_above_M"], 11)
