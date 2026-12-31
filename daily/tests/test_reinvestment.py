"""Trust-level changes, holiday boundaries, coverage and rejection criteria."""

import json
import unittest
from copy import deepcopy
from decimal import Decimal as D

from audit import reinvestment as r


class TrustChecks(unittest.TestCase):
    def test_change_in_fund_units(self):
        observed = r.residues([1, 4, 5, 7, 8], {1: 200000, 4: 100013, 5: 150013, 8: 300100}, 4, 9)
        self.assertEqual(observed, {4: 13, 5: 0, 7: None, 8: None})
        # Same residue cannot distinguish increments one full basket apart.
        for n in (13, r.LOT + 13, 3 * r.LOT + 13):
            self.assertEqual(r.residues([1, 4], {1: 100000, 4: 100000 + n}, 4, 5)[4], 13)

    def test_offsets_and_missing_ex(self):
        dates = [1, 2, 3, 7, 9, 13, 14, 15, 16]
        ch = {2: 0, 3: 0, 7: 0, 9: 0, 13: 0, 14: 55}
        q = r.event_match(dates, ch, [(1, 2, 9)])["9"]
        self.assertEqual(q["offsets_with_residual"], [2])
        self.assertEqual(q["offsets_unavailable"], [3])
        self.assertIsNone(q["ex_residual"])
        self.assertEqual(q["record_residual"], 0)

    def test_value(self):
        check = r.dollars([(5, D("12.34")), (7, D("1.234"))], 70)
        self.assertEqual(D(check["marked_usd"]), D("70.338"))
        self.assertEqual(D(check["illustrative_half_unit_band_usd"]), D("0.5285"))
        self.assertTrue(check["inside_band"])
        self.assertFalse(r.dollars([(1, D("12.345"))], 14)["inside_band"])

    def test_disqualify(self):
        rows = json.loads(r.CONTROL.read_bytes())["sections"]
        result = r.verdict(rows)
        self.assertEqual(result["control_counts"]["1"], 11)
        self.assertEqual(result["control_counts"]["2"], 2)
        self.assertTrue(result["all_control_unit_totals_exact"])
        self.assertTrue(result["negative_clean"])
        self.assertFalse(result["can_check_target_date"])
        self.assertIsNone(result["unique_full_offset"])

    def test_no_override_with_good_years(self):
        full = json.loads(r.CONTROL.read_bytes())["sections"]
        clean = {k: deepcopy(full["2008"]) for k in ("2007", "2008", "2009")}
        clean["2011"] = full["2011"]
        self.assertTrue(r.verdict(clean)["can_check_target_date"])
        for k, change in [
            ("2011", {"unknown_changes": ["missing"]}),
            ("2011", {"nonzero_residues": {"x": 1}}),
            ("2009", {"minus_report_units": 1}),
            ("2007", {"unknown_changes": ["missing"]}),
            ("2008", {"nonzero_residues": {}}),
        ]:
            check = deepcopy(clean)
            check[k].update(change)
            self.assertFalse(r.verdict(check)["can_check_target_date"])

    def test_signal_is_not_a_payment(self):
        from datetime import date, timedelta

        from audit import reinvestment_target as t

        days = [date(2006, 6, 1) + timedelta(days=i) for i in range(80)]
        candidate = t.nav_check.ASSUMED
        n = days.index(candidate)
        nav = {d: D("2.00") for d in days}
        changes = dict.fromkeys(days, 0)
        changes[days[n + 1]] = 1
        controls = {"unique_full_offset": 1, "can_check_target_date": False}
        totals = {"units": 3, "usd": 6}
        for valid in (False, True):
            controls["can_check_target_date"] = valid
            z = t.evaluate(days, nav, changes, controls, totals)
            self.assertEqual(z["rule_date_supported_as_proxy"], valid)
            self.assertIsNone(z["verified_trust_payment_date"])
            self.assertIsNone(z["cash_available_at"])
        changes[days[n - 1]] = None
        self.assertFalse(
            t.evaluate(days, nav, changes, controls, totals)["rule_date_supported_as_proxy"]
        )
        result = json.loads(t.RESULTS.read_bytes())
        self.assertFalse(result["target"]["rule_date_supported_as_proxy"])
        self.assertEqual(result["controls_sha256"], r.digest(r.CONTROL))
        self.assertIsNone(result["target"]["cash_available_at"])
