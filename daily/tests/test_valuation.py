from decimal import Decimal
from unittest import TestCase
from xml.etree import ElementTree as ET

from audit import valuation as v


def detail(qty=2, value=0, kind="SH", extra="", votes=None):
    if votes is None:
        votes = qty
    return ET.fromstring(f"""<infoTable xmlns="urn:testing">
        <cusip>DEMOXX123</cusip><value>{value}</value>
        <shrsOrPrnAmt><sshPrnamt>{qty}</sshPrnamt><sshPrnamtType>{kind}</sshPrnamtType></shrsOrPrnAmt>
        {extra}
        <votingAuthority><Sole>{votes}</Sole><Shared>0</Shared><None>0</None></votingAuthority>
        </infoTable>""")


class PositionTests(TestCase):
    def test_positions_rounded_to_zero_are_still_shares(self):
        for dollars in (0, 1):
            self.assertEqual(
                v.position(detail(value=dollars)), (dollars, ("DEMOXX123", 2, dollars * 1000))
            )
        self.assertEqual(v.position(detail(0)), (0, None))

    def test_exclude_options_and_face_amounts_even_with_shared_key(self):
        for flag in ["Put", "Call"]:
            self.assertEqual(
                v.position(detail(value=1, extra=f"<putCall>{flag}</putCall>")), (1, None)
            )
        self.assertEqual(v.position(detail(value=2, kind="PRN")), (2, None))

    def test_malformed_line_or_shares_voting_mismatch(self):
        for bad in (detail(kind="SHR"), detail(votes=0), detail(qty=0, value=1)):
            with self.assertRaises(ValueError):
                v.position(bad)

    def test_exclude_placeholder_keys(self):
        for key in ["000000000", "N/A", None, "", "SHORT", "1284 0000"]:
            self.assertFalse(v.valid_key(key))
        self.assertTrue(v.valid_key("DEMOXX123"))


class IntervalTests(TestCase):
    def test_multiple_line_rounding_accumulates(self):
        wanted = Decimal(101)
        implied, radius, excess = v.bounds([(10, 1000), (10, 1000)], wanted)
        self.assertEqual((implied, radius, excess), (100, 50, 0))
        self.assertEqual(v.bounds([(10, 1000), (10, 1000)], Decimal("150.03"))[-1], Decimal("0.03"))

    def test_count_price_gaps_only_beyond_rounding(self):
        rows = {"one": [(100_000, 10_000_000)], "two": [(100_000, 10_000_000)], "three": [(1, 0)]}
        ref = {"one": Decimal("99.985"), "two": Decimal("99.9849"), "three": Decimal(100)}
        stat = v.compare(rows, ref)
        self.assertEqual(stat["difference_beyond_rounding_over_one_cent"], 1)
        self.assertEqual(stat["of_those_13f_higher"], 1)
        self.assertEqual(stat["rounding_radius_above_one_cent"], 1)
        self.assertEqual(stat["difference_beyond_rounding_over_one_pct"], 0)
        with self.assertRaises(ValueError):
            v.compare(rows, {"four": Decimal(10)})
