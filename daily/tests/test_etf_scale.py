from datetime import date
from decimal import Decimal as D
from unittest import TestCase

from audit import etf_observations as eo
from audit import etf_scale as scale


class ReferenceDates(TestCase):
    def setUp(self):
        self.days = [date(2020, 2, n) for n in (13, 14, 18, 19, 20, 21, 24, 25)]
        self.names = {"spy": "A12345000", "splg": "B00010000"}

    def observation(self, index, name, price):
        return self.days[index], name, self.names[name], price

    def test_calendar_price_and_symbol_exclusions(self):
        labels = {self.days[i] for i in [1, 2, 3, 5, 6]}
        rows = [
            self.observation(1, "spy", D(2)),
            self.observation(1, "splg", D(3)),
            self.observation(2, "spy", D(5)),
            self.observation(3, "spy", None),
            self.observation(5, "spy", D(4)),
            self.observation(5, "spy", D(4)),
            self.observation(6, "splg", D(8)),
        ]
        info, px, strict = eo.map_references(labels, rows, self.days, self.days[:-2])
        self.assertEqual(px["SPY"], dict(zip(self.days[:2], (2, 5))))
        self.assertEqual(strict["SPY"], {self.days[0]})
        self.assertEqual(
            info["funds"]["SPY"]["status"],
            {
                "one_price": 2,
                "no_symbol": 1,
                "no_price": 1,
                "no_calendar_label": 1,
                "multiple_records": 1,
            },
        )
        self.assertEqual(strict["SPLG"], {self.days[0]})

    def test_unstable_identity(self):
        hits = [self.observation(1, k, D(1)) for k in self.names]
        hits.append((self.days[2], "splg", "C00000000", D(2)))
        for series in (hits, [], hits[:1]):
            with self.assertRaises(ValueError):
                eo.map_references(set(self.days), series, self.days, self.days)

    def test_non_session_label_is_not_assumed_to_be_an_execution(self):
        saturday = date(2020, 2, 15)
        labels = {saturday, self.days[2]}
        hits = [self.observation(2, k, D(3)) for k in self.names]
        hits.append((saturday, "splg", self.names["splg"], D(2)))
        info, px, strict = eo.map_references(labels, hits, self.days, self.days)
        self.assertEqual(info["multiple_settlement_labels"], 1)
        self.assertFalse(px["SPLG"])
        self.assertFalse(strict["SPY"])


class VolumeAndSize(TestCase):
    def test_units_and_nonintegral_values(self):
        def row(*values):
            return eo.activity_row(dict(zip(eo.FIELDS, values, strict=True)))

        self.assertEqual(row("2.0", "55", "0.003000000000001", "8.019"), (2, 55, 3, 8019))
        self.assertIsNone(row("2", "", "5", "7"))
        self.assertEqual(row("0", "0", "0", "0"), (0, 0, 0, 0))
        for args in [
            ("2", "1", "1", "2"),
            ("2", "3", "0.0004", "1"),
            ("2", "3", "1", "0"),
            ("2", "3", "-1", "1"),
        ]:
            with self.assertRaises(ValueError):
                row(*args)

    def test_ratio_of_totals_not_average_of_daily_ratios(self):
        r = scale.activity_stats({0: (2, 10, 5, 1000), 1: (3, 90, 35, 1000), 2: None}, range(4))
        self.assertEqual(r["aggregate_odd_by_messages_pct"], 5)
        self.assertEqual(r["aggregate_odd_by_shares_pct"], 2)
        self.assertEqual(r["no_record"], 1)
        self.assertEqual(r["incomplete"], 1)

    def test_exclude_observation_day_and_do_not_fill_gaps(self):
        v = dict.fromkeys(range(23), (1, 25, 8, 2000))
        v[20] = (2, 15, 53, 4000)
        expected = {20: D(2000), 21: D(2100), 22: D(2100)}
        self.assertEqual(scale.prior_volume(range(23), v), expected)
        v[1] = None
        self.assertEqual(scale.prior_volume(range(23), v), {22: D(2100)})
        s = scale.volume_scale({20: 2, 21: 3}, expected)
        self.assertEqual(s["over_one_thousandth"], 1)

    def test_sizing_matches_budget_and_zero_orders(self):
        px = {"SPY": {1: D(50), 2: D(60)}, "SPLG": {1: D(101), 2: D(60)}}
        no_history = {s: {} for s in eo.NAMES}
        result = scale.paired_size(px, px, no_history, [1, 2], 100, 100)
        self.assertEqual(result["closer_to_target"], {"equal": 1, "SPY": 1, "SPLG": 0})
        self.assertEqual(result["funds"]["SPLG"]["zero"], 1)
        self.assertEqual(result["funds"]["SPY"]["median_shares"], 1)
        self.assertEqual(result["funds"]["SPLG"]["relative_order_size"]["available"], 0)

    def test_exact_five_basis_points_and_empty(self):
        r = scale.discrepancy(
            {0: D("100.05"), 1: D("99.95")}, dict.fromkeys(range(2), D(100)), range(2)
        )
        self.assertEqual(r["at_least_5bp"], 2)
        self.assertEqual(r["median_absolute_bp"], 5)
        self.assertEqual(r["median_signed_bp"], 0)
        self.assertIsNone(scale.discrepancy({}, {}, [])["max_absolute_bp"])
