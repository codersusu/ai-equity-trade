"""Synthetic fixtures only. No raw quote or execution files in git."""

from decimal import Decimal as D
from unittest import TestCase

from audit import japan, spreads


class JapanTests(TestCase):
    def test_flag_on_own_line(self):
        flag = "2\n確\n信用 100 1,000 (2) 1,100 (5) 855 (30) 903 (30) 100"
        self.assertEqual(japan.domestic_quote(flag), ("2", 30, D(90300), 1))

    def test_rights_break(self):
        rows = (
            "ex-subscription right\n"
            "Mothers 100 2,000 (2) 2,300 (4) 1,800 (8) 2,000 (26) 100\n"
            "Mothers 100 810 (27) 900 (30) 750 (27) 890 (30) 200"
        )
        self.assertEqual(japan.domestic_quote(rows), ("Mothers", 30, D(89000), 2))
        for bad in [
            rows.replace("ex-subscription right", ""),
            rows.replace("810 (27)", "810 (26)"),
        ]:
            with self.assertRaises(ValueError):
                japan.domestic_quote(bad)

    def test_bad_units_and_time(self):
        row = "1 貸借 100 123 (4) 123 (4) 105 (13) 117 (29)"
        self.assertEqual(japan.domestic_quote(row)[1], 29)
        for bad in [
            row.replace("100", "1"),
            row.replace("105", "145"),
            row.replace("(13)", "(30)"),
        ]:
            with self.assertRaises(ValueError):
                japan.domestic_quote(bad)

    def test_header_and_preferred(self):
        text = "1111　A\n1 100 30 (1)\n11115　B\n"
        self.assertEqual([x[0] for x in japan.blocks(text, 1)], ["1111", "11115"])
        with self.assertRaises(ValueError):
            list(japan.blocks(text, 2))

    def test_equal_slot_boundary(self):
        # $1k at 120 JPY/USD. A lot of exactly 4,000 yen fits.
        result = japan.affordability([D(4000), D(4001), D(121000)], D(120))["by_usd"]["1000"]
        self.assertEqual(result["lot_over_equal_slot"], 2)
        self.assertEqual(result["lot_over_entire_account"], 1)
        self.assertEqual(result["lot_over_slot_if_one_share_allowed"], 0)


class ArcaTests(TestCase):
    row = b"P|PARCAX|201912|XYZ|11|21|2|300|50|200|50|250|0|0|0|0|-0.014|0.02|0|||230||20|0.001|0.01\n"

    def test_size_and_type_exclusions(self):
        invalid = [self.row.replace(b"11|21", bucket) for bucket in (b"12|21", b"11|22")]
        self.assertEqual(
            spreads.read_records([*invalid, self.row], "201912"), {"XYZ": (2, D("0.02"))}
        )

    def test_bad_records_rejected(self):
        for bad in [
            self.row.replace(b"300", b"400"),
            self.row.replace(b"201912", b"202003"),
            self.row.replace(b"230", b"220"),
            self.row.replace(b"250", b"200"),
            self.row.replace(b"2|300", b"4|300"),
            self.row.strip() + b"|",
        ]:
            with self.assertRaises(ValueError):
                spreads.read_records([bad], "201912")
        with self.assertRaises(ValueError):
            spreads.read_records([self.row] * 2, "201912")

    def test_preserve_negative_effective_spreads(self):
        row = self.row.replace(b"0.02|", b"-0.02|")
        self.assertEqual(spreads.read_records([row], "201912")["XYZ"][1], D("-0.02"))
