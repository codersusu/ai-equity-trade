from decimal import Decimal as D
from unittest import TestCase

from audit import currency


class CurrencyTests(TestCase):
    def test_cross_rates_and_inverse_dollar(self):
        per_euro = {k: D(1) for k in currency.PER_EURO}
        per_euro.update(USD=D("1.25"), JPY=D("157.5"), CAD=D("1.5"))
        a = currency.as_per_dollar(per_euro)
        self.assertEqual(a["EUR"], D("0.8"))
        self.assertEqual(a["JPY"], D(126))
        self.assertEqual(a["CAD"], D("1.2"))
        self.assertNotIn("USD", a)
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                currency.as_per_dollar({**per_euro, "USD": D(bad)})

    def test_ecb_incomplete_or_duplicated_series(self):
        row = {
            "TIME_PERIOD": currency.FRIDAY,
            "KEY": "EXR.D.JPY.EUR.SP00.A",
            "CURRENCY": "JPY",
            "CURRENCY_DENOM": "EUR",
            "UNIT_MULT": "0",
            "OBS_STATUS": "A",
            "OBS_VALUE": "100",
        }
        for rows in ([row], [row, row], [{**row, "UNIT_MULT": "2"}]):
            with self.assertRaises(ValueError):
                currency.ecb(rows)

    def test_canadian_unit_and_calendar(self):
        rows = [{"d": d, "FXUSDCAD": {"v": "1.33"}} for d in currency.DATES]
        meta = {"unit": "Canadian dollars per US dollar"}
        doc = {"seriesDetail": {"FXUSDCAD": {"metadata": meta}}, "observations": rows}
        self.assertEqual(currency.boc(doc)[currency.FRIDAY], D("1.33"))
        rows.append(rows[0])
        with self.assertRaises(ValueError):
            currency.boc(doc)
        rows.pop()
        meta["unit"] = "USD per CAD"
        with self.assertRaises(ValueError):
            currency.boc(doc)

    def test_fixed_local_value_fewer_us_dollars_when_usd_stronger(self):
        a = currency.changes([D(40), D(31), D(71), D(390)], D(1), D(2))
        self.assertEqual(D(a["usd_value_change_bp"]), -5000)
        self.assertEqual([a[str(b)] for b in currency.BALANCES], [1, 1, 0])
        self.assertEqual(currency.changes([D(33)], D(1), D(".99"))["1000"], 0)
        with self.assertRaises(ValueError):
            currency.changes([D(25)], D(1), D(0))

    def test_fee_and_residual(self):
        first = currency.canadian([D("0.33"), D(33), D(34)], D(1))["1000"]
        self.assertEqual(first["one_to_99"], 1)
        self.assertEqual(first["at_least_100"], 1)
        self.assertEqual(first["none"], 1)
        self.assertEqual(first["positive_with_remainder_mod_100"], 1)
        self.assertEqual(first["median_commission_bp_when_positive"], "50.00")
        self.assertIsNone(
            currency.canadian([D("33.3")], D(1))["1000"]["median_commission_bp_when_positive"]
        )

    def test_fx_minimum_applied_per_conversion(self):
        self.assertEqual(
            currency.conversion_fees(10000),
            {
                "one_manual_usd": "2.00",
                "thirty_separate_manual_usd": "60.00",
                "automatic_equivalent_usd": "3.00",
            },
        )
        self.assertEqual(currency.conversion_fees(200000)["one_manual_usd"], "4.00")
