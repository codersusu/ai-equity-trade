from datetime import datetime
from decimal import Decimal as D
from unittest import TestCase
from xml.etree import ElementTree as ET

from audit import fund_benchmarks as fund
from audit import momentum_holdings as book


def row(key, ticker, name="Any Momentum ETF"):
    return {"Class ID": key, "Series Name": name, "Class Ticker": ticker}


class HistoryTests(TestCase):
    def test_duplicates_and_empty_ticker_are_not_dropped(self):
        rows = [row("C1", "S"), row("C2", "S"), row("C3", "[NULL]"), row("C4", "A", "Other ETF")]
        self.assertEqual(
            fund.counts(fund.select(rows)),
            {
                "class_records": 3,
                "with_ticker": 2,
                "distinct_ticker_strings": 1,
                "ticker_strings_on_multiple_records": ["S"],
            },
        )
        with self.assertRaises(ValueError):
            fund.select(rows + [rows[0]])

    def test_follow_past_classes_into_changed_mandates(self):
        initial = fund.select([row("C1", "M"), row("C2", "S"), row("C3", "[NULL]")])
        latest = {"C1": row("C1", "X", "Index hedging ETF"), "C4": row("C4", "S")}
        result = fund.classify(initial, latest)
        self.assertEqual(result["same_class_ticker_changed"], {"M": "X"})
        self.assertEqual(result["absent_original_classes"], 1)
        self.assertEqual(result["absent_but_label_elsewhere"], 1)

    def test_total_is_not_sum_of_top_10(self):
        v = fund.broker_stats(D(20), D(100000), [D(1)] * 10)
        self.assertEqual(v["commission_bp_of_average_net_assets"], "2.0000")
        self.assertEqual(v["reported_minus_named_usd"], "10.00")
        with self.assertRaises(ValueError):
            fund.broker_stats(D(1), D(1000), [D(10)] * 10)
        with self.assertRaises(ValueError):
            fund.broker_stats(D(30), D(1000), [D(10)])
        with self.assertRaises(ValueError):
            fund.broker_stats(D(1), D(0), [D(1)])

    def test_check_published_precision(self):
        v = fund.broker_stats(D(7), D(200), [D("7.45")])
        self.assertEqual(v["reported_minus_named_usd"], "-0.45")
        with self.assertRaises(ValueError):
            fund.broker_stats(D(7), D(200), [D("7.51")])


class PositionTests(TestCase):
    def test_common_weights_invariant_to_different_fund_sizes(self):
        a, b = {"x": D(25), "y": D(75)}, {"x": D(60), "z": D(140)}
        self.assertEqual(book.overlap(a, b), {"shared_isins": 1, "common_weight_pct": "25.0000"})
        self.assertEqual(book.overlap(a, {"b": D(1)})["common_weight_pct"], "0.0000")
        self.assertEqual(book.overlap(a, a)["common_weight_pct"], "100.0000")
        with self.assertRaises(ValueError):
            book.normalize({"x": D(0)})

    def test_use_values_not_mistyped_pct(self):
        a = {"X": (1, D(40), D(40)), "Y": (4, D(40), D("40.5"))}
        v = book.checks(a, D(100))
        self.assertEqual(v["reported_pct_sum"], "80.500000")
        self.assertEqual(v["pct_of_net_by_value"], "80.000000")
        self.assertEqual(v["rows_over_half_a_hundredth_pp"], 1)
        self.assertEqual(v["effective_number_of_securities"], "2.0000")
        self.assertEqual(v["top_pct_of_equity_values"]["1"], "50.0000")

    def test_unit_price_matches_required_before_pairing(self):
        a = {"X": (100, D(20), D(20))}
        b = {"X": (400, D(80), D(80))}
        self.assertEqual(book.reconcile_pairs(a, b)["identical_implied_unit_prices"], 1)
        for bad in [{"X": (300, D(80), D(80))}, {"Z": (400, D(80), D(80))}]:
            with self.assertRaises(ValueError):
                book.reconcile_pairs(a, bad)

    def test_wrong_units_versus_changed_positions(self):
        def doc(r1, r2, r3, stamp, qty):
            root = ET.fromstring(f"""<form><monthlyTotReturn rtn1="{r1}" rtn2="{r2}" rtn3="{r3}"/>
              <explntrNote noteItem="B.5.a" note="decimal rather than as a percentage"/></form>""")
            return {"A": (qty, D(2), D(100))}, D(2), root, datetime.fromisoformat(stamp)

        before = doc(".02", "-.03", ".01", "2020-05-01", 2)
        after = doc("2", "-3", "1", "2020-05-15", 2)
        result = book.amendment(before, after)
        self.assertEqual(result["fields_rescaled_by_100"], 3)
        self.assertEqual(result["days_after_original"], 14)
        for v in [
            doc("2", "-3", "1", "2020-05-15", 3),
            doc("2", "3", "1", "2020-05-15", 2),
            doc("2", "-3", "1", "2020-04-15", 2),
        ]:
            with self.assertRaises(ValueError):
                book.amendment(before, v)
        with self.assertRaises(ValueError):
            book.unit_check([D(0)] * 3, [D(0)] * 3)

    def test_annual_pairs_require_unique_quantities_and_report_residuals(self):
        a = [(11, 10), (22, 20)]
        b = [(22, D("20.51")), (11, D("10.50"))]
        self.assertEqual(book.compare_printed(a, b)["absolute_value_gap_over_half_dollar"], 1)
        with self.assertRaises(ValueError):
            book.compare_printed([a[0], a[0]], b)
        with self.assertRaises(ValueError):
            book.compare_printed(a, [b[0], b[0]])

    def test_qmom_alternate_id_not_cross_fund_matching(self):
        raw = """<invstOrSec><assetCat>EC</assetCat><payoffProfile>Long</payoffProfile>
           <units>NS</units><curCd>USD</curCd><isRestrictedSec>N</isRestrictedSec>
           <fairValLevel>1</fairValLevel><identifiers><other otherDesc="SEDOL" value="A000001"/>
           </identifiers><balance>5</balance><valUSD>50</valUSD><pctVal>0.5</pctVal>
           <cusip>N/A</cusip></invstOrSec>"""
        root = ET.fromstring("<root>" + raw + "</root>")
        self.assertEqual(book.rows_from(root, "qmom"), ({"A000001": (5, D(50), D(".5"))}, 1))
        with self.assertRaises(ValueError):
            book.rows_from(root, "mtum")
        with self.assertRaises(ValueError):
            book.rows_from(ET.fromstring("<root>" + raw + raw + "</root>"), "qmom")
