from decimal import Decimal
from unittest import TestCase

from audit import fund_accounts as funds


class FundAccountTests(TestCase):
    def test_text_rows_ignore_dated_page_headers(self):
        blob = b"COMMON STOCKS    SHARES  VALUE\nABC ........   2,000  $81,000\nSEPTEMBER 30, 2006\nABC Class B...... 5,123 1,111,555\nTotal Common Stocks"
        self.assertEqual(
            list(funds.text_schedule(blob)), [(2000, 81000, None), (5123, 1111555, None)]
        )

    def test_html_positions_stop_at_total(self):
        doc = b"""<table><tr><td>A(a)</td><td>12,500</td><td>$</td><td>150,000</td></tr>
        <tr><td>B</td><td>12</td><td>144</td></tr>
        <tr><td>Total Common Stocks (Cost 1)</td><td>150,144</td></tr>
        <tr><td>ignored</td><td>90</td><td>990</td></tr></table>"""
        self.assertEqual(list(funds.html_schedule(doc)), [(12500, 150000, "A(a)"), (12, 144, "B")])
        with self.assertRaises(ValueError):
            list(funds.html_schedule(doc.replace(b"Total Common Stocks", b"unrecognized")))

    def test_no_blind_deduplication(self):
        rows = [(10, 20, "A"), (10, 20, "A")]
        kept, detail = funds.reconcile(rows, 40, 2019)
        self.assertEqual(kept, rows)
        self.assertEqual(detail["removed"], 0)
        with self.assertRaises(ValueError):
            funds.reconcile(rows, 20, 2019)

    def test_only_exact_known_block_and_full_reconciliation(self):
        repeat = [(i, 10 * i, n) for i, n in enumerate(funds.REPEATED_2019, 1)]
        rows = repeat + repeat + [(3, 10, "Z")]
        clean, info = funds.reconcile(rows, 70, 2019)
        self.assertEqual(clean, rows[3:])
        self.assertEqual(info, {"raw": 7, "removed": 3, "excess_dollars": 60})
        for year, total in [(2018, 70), (2019, 69), (2019, 71)]:
            with self.assertRaises(ValueError):
                funds.reconcile(rows, total, year)

    def test_threshold_rounding_and_quantile(self):
        sample = [(3, 100, "A")] * 19 + [(3, 1000, "B")]
        r = funds.lot_limits(sample)
        self.assertEqual(r["capital_for_95pct_rows_usd"], 1000)
        self.assertEqual(r["over_one_equal_slot"]["1000"], 1)
        self.assertEqual(r["rounding_sensitive_rows"]["1000"], 19)
        self.assertEqual(r["rounding_sensitive_rows"]["10000"], 1)

    def test_unique_labels_exclude_ambiguous_names(self):
        rows = [(1, 100, "X.Y., Inc.(a)"), (1, 199, "Xy inc"), (3, 300, "XY Inc Class A")]
        self.assertEqual(funds.unique(rows), {"xyincclassa": (3, 300)})
        self.assertNotEqual(funds.label("Issuer Class A(b)"), funds.label("Issuer Class B(b)"))

    def test_price_distribution_does_not_establish_identity(self):
        r = funds.compare_quotes(
            [(10, 100, "a"), (20, 300, "b")],
            [(5, Decimal(75), "a"), (6, Decimal(60), "b")],
        )
        self.assertEqual(r["named_residual_over_half_dollar"], 2)
        self.assertEqual(Decimal(r["sorted_max_abs_unit_price_gap_usd"]), Decimal(0))
        self.assertEqual(r["annual_quantity_above"], 2)

    def test_reported_per_unit_value_check(self):
        text = "NET ASSETS $ 10,027,300 NET ASSET VALUE PER UNIT $ 10.03 UNITS OUTSTANDING (UNLIMITED UNITS AUTHORIZED) 1,000,000"
        self.assertEqual(funds.units_and_assets(text), (1000000, 10027300))
        with self.assertRaises(ValueError):
            funds.units_and_assets(text.replace("10.03", "10.25"))
