from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as F
from unittest import TestCase

from audit import sector_inputs as i
from audit import sector_links as l
from audit import sector_snapshot as s

FIRST = "ZZ1234567895"
SECOND = "ZZ9999000002"
LOCAL = "ABCDEFGHI"
ALIAS = "JKLMN2345"


def stake(code=FIRST, key=LOCAL, amt=100, pct=50):
    return i.Holding(code, key, D(10), D(amt), D(pct))


def entry(idx, sym="AA", key=LOCAL):
    return i.Investor(f"r{idx}", idx, key, frozenset({sym}) if sym else frozenset(), D(1), D(10))


class SectorMappingTests(TestCase):
    def test_isin_check_digit_and_structure(self):
        for key in (FIRST, SECOND, "ZZ12345678X5"):
            self.assertTrue(l.valid_isin(key))
        for bad in (None, FIRST[:-1], "ZZ1234567890", "zz1234567895", "ZZ12345678X4"):
            self.assertFalse(l.valid_isin(bad))

    def test_incomplete_original_keys_never_vanish(self):
        values = [stake(), stake(SECOND, None, 200)]
        sectors = {"A": [values[0]], "B": [values[1]]}
        local = l.match(sectors, values, False)
        self.assertEqual(local["paired"], 1)
        self.assertFalse(local["complete_partition"])
        self.assertTrue(l.match(sectors, values, True)["complete_partition"])

    def test_local_key_conflict_and_repeated_isin_both_fail(self):
        vals = [stake(), stake(SECOND, ALIAS)]
        wrong = [stake(), stake(SECOND, LOCAL)]
        x = l.match({"A": wrong}, vals, True)
        self.assertEqual(x["conflicts_with_valid_local"], 1)
        self.assertEqual(x["local_referring_to_multiple_isins"], 1)
        self.assertFalse(x["complete_partition"])
        y = l.match({"A": [stake()], "B": [stake()]}, vals, True)
        self.assertEqual(y["funds"]["rows_on_repeated_ids"], 2)
        self.assertEqual(y["paired"], 0)

    def test_marks_and_reported_weight_errors_are_separate(self):
        wrong = stake(amt=120, pct=59)
        h = l.reconcile([wrong], D(200))
        self.assertEqual(h["above_005_pp"], 1)
        r = l.match({"A": [stake()]}, [wrong], True)
        self.assertEqual(r["pair_different_marks"], 1)
        self.assertEqual(l.reconcile([stake(pct="49.995")], D(200))["above_005_pp"], 0)
        with self.assertRaises(ValueError):
            l.reconcile([wrong], D(0))

    def test_manager_quorum_and_no_repurposed_key(self):
        a, b = {"T": {LOCAL}}, {"T": {ALIAS}}
        self.assertEqual(i.agree([a, {}], ["T"])[0], {})
        self.assertEqual(i.agree([a, a, b], ["T"])[0], {})
        self.assertEqual(i.agree([a, a, {}], ["T"])[0], {LOCAL: "T"})
        bad = {"T": {LOCAL}, "Q": {LOCAL}}
        with self.assertRaises(ValueError):
            i.agree([bad, bad], ["T", "Q"])

    def test_ticker_two_thirds_and_no_tie_break(self):
        rows = [entry(1), entry(2), entry(3, key=ALIAS)]
        self.assertEqual(l.modal_key(rows)[0], LOCAL)
        self.assertIsNone(l.modal_key(rows + [entry(4, key=ALIAS)])[0])
        rows.extend([entry(5, key=None)])
        self.assertIsNone(l.modal_key(rows)[0])
        self.assertIsNone(l.modal_key([])[0])

    def test_filing_does_not_change_ticker_sample(self):
        raw = [entry(1), entry(2), entry(3, None), entry(4, "AA ")]
        managers = [{LOCAL: [(1000, 10000)]}]
        d, p = l.fund_marks({"AA"}, raw, {LOCAL: "AA"}, managers)
        self.assertEqual(p["ticker"], {})
        self.assertEqual(p["filing"], {"AA": F(10)})
        self.assertEqual(d["AA"]["filing"]["excluded"], {"conflicting_ticker": 1})
        self.assertEqual(d["AA"]["ticker"]["registrants"], 2)

    def test_repeated_and_conflicting_rows(self):
        managers = [{LOCAL: [(1000, 10000)]}]
        raw = [entry(1), entry(1), entry(2), entry(3)]
        d, p = l.fund_marks({"AA"}, raw, {LOCAL: "AA"}, managers)
        self.assertEqual(d["AA"]["filing"]["excluded"], {"repeated_in_report": 2})
        self.assertFalse(p["filing"])
        d, p = l.fund_marks({"AA"}, raw + [entry(4, key=ALIAS)], {LOCAL: "AA"}, managers)
        self.assertTrue(d["AA"]["different_ticker_and_filing_keys"])
        self.assertFalse(p["filing"])

    def test_report_count_is_not_number_of_registrants(self):
        raw = [entry(1), entry(2), replace(entry(3), cik=2)]
        k, d = l.compare_marks(raw, LOCAL, [{LOCAL: [(300, 3000)]}])
        self.assertIsNone(k)
        self.assertEqual(d["series"], 3)
        self.assertEqual(d["registrants"], 2)

    def test_13f_rounding_allowance_then_one_cent(self):
        data = [entry(n) for n in range(3)]
        for amount, want in [(100500, 1), (100600, 1), (100601, 0)]:
            p, r = l.compare_marks(data, LOCAL, [{LOCAL: [(10000, amount)]}])
            self.assertEqual(r["inside_13f_plus_cent"], want)
            self.assertEqual(r["inside_13f"], int(amount == 100500))
            self.assertEqual(p is not None, bool(want))


class SectorExposures(TestCase):
    def test_same_constituents_different_weights(self):
        sleeves = {"A": {"x": F(1)}, "B": {"y": F(1)}}
        market = {"x": F(3, 4), "y": F(1, 4)}
        flat = s.flatten(sleeves, s.uniform(tuple(sleeves)))
        d = s.describe(flat, market)
        self.assertEqual(d["effective_classes"], 2)
        self.assertEqual(d["active_share_vs_spy_pct"], 25)
        self.assertEqual(d["largest_pct"], 50)
        self.assertEqual(d["top_five_pct"], 100)

    def test_combine_only_disjoint_normalized_sleeves(self):
        with self.assertRaises(ValueError):
            s.flatten({"A": {"x": F(1)}, "B": {"x": F(1)}}, s.uniform("AB"))
        with self.assertRaises(ValueError):
            s.flatten({"A": {"x": F(1, 2)}}, s.uniform("A"))
        with self.assertRaises(ValueError):
            s.uniform(["A", "A"])

    def test_small_account_largest_weight_relative_to_cash(self):
        d = s.budget(["A", "B"], {"A": F(60), "B": F(40)}, {"A": F(1), "B": F(1, 10)}, 100)
        self.assertEqual(d["slots"], 1)
        self.assertEqual(d["notional_pct"], 40)
        self.assertEqual(d["largest_class_of_capital_pct"], 4)
        self.assertEqual(d["cost_bp_capital"], 42)

    def test_unavailable_triple_cannot_be_substituted(self):
        sleeves = {k: {k: F(1)} for k in "ABC"}
        result = s.implementation(sleeves, {"X": F(1)}, [tuple("ABC")], {"A": F(10), "B": F(20)})
        for d in result.values():
            self.assertIsNone(d["spy"])
            self.assertIsNone(d["equal_sectors"])
            self.assertIsNone(d["equal_triples"])
            self.assertEqual(d["triples_with_marks"], 0)
