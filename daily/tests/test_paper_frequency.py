from decimal import Decimal as D
from pathlib import Path
from unittest import TestCase

from audit import paper_frequency as p

LINES = [
    p.LABELS[0] + " -1.00 2.00",
    p.LABELS[1] + " 1.00 7.00",
    p.LABELS[2] + " -0.02 0.30",
]


class LiteratureTests(TestCase):
    def test_column_not_position(self):
        day = p.extract(LINES, ["10", "20"])
        self.assertEqual(day["10"], (D(-1), D(1), D("-0.02")))
        self.assertEqual(p.comparison(day, dict(reversed(list(day.items()))))["sharpe"]["equal"], 2)

    def test_aggregate_and_ties_at_displayed_precision(self):
        day = p.extract(LINES, ["10", "20"])
        month = {"20": (D("2.12"), D(7), D("0.29"))}
        result = p.comparison(day, month)
        self.assertEqual(result["only_daily"], ["10"])
        self.assertEqual(result["annual_return_pp"]["monthly_above"], 1)
        self.assertEqual(result["annual_volatility_pp"]["equal"], 1)
        self.assertEqual(result["sharpe"]["monthly_below"], 1)
        month["10"] = (D("-1.01"), D("1.11"), D("0.00"))
        self.assertEqual(
            p.comparison(day, month)["annual_return_pp"]["delta_min_median_max"],
            [-0.01, 0.055, 0.12],
        )

    def test_no_invented_counterpart(self):
        with self.assertRaisesRegex(ValueError, "unmatched"):
            p.comparison({"5": (1, 2, 3)}, {"10": (1, 2, 3)})

    def test_reject_ambiguous_or_damaged_table(self):
        for names, lines in [
            (["A", "A"], LINES),
            (["A"], LINES),
            (["A", "B"], LINES[::-1]),
            (["A", "B"], [*LINES[:2], p.LABELS[2] + " -0.0 0.300"]),
        ]:
            with self.subTest(names=names, lines=lines), self.assertRaises(ValueError):
                p.extract(lines, names)

    def test_version_gate_before_parsing(self):
        with self.assertRaisesRegex(ValueError, "original accepted"):
            p.audit(Path(__file__))
