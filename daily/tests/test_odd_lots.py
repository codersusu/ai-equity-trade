"""No account, price tape or assumption of actual access to Japanese brokerage services."""

import json
from decimal import Decimal as D
from unittest import TestCase

from audit import odd_lots as o
from audit import sources


class OddLotTests(TestCase):
    def test_strictly_less_than_upper_break(self):
        points = {
            "99.9": 30,
            "100": 50,
            "200": 80,
            "499.9": 80,
            "500": 100,
            "700": 150,
            "999.99": 150,
            "1000": 300,
            "1499": 300,
            "1500": 400,
            "2000": 500,
            "3000": 700,
            "5000": 1000,
            "7000": 1500,
            "10000": 3000,
            "29999": 5000,
            "30000": 7000,
            "100000": 30000,
            "1500000": 400000,
            "10000000": 3000000,
            "49999999": 7000000,
            "50000000": 10000000,
        }
        for p, v in points.items():
            self.assertEqual(o.ordinary_width(D(p)), v)
        with self.assertRaises(ValueError):
            o.ordinary_width(0)

    def test_per_order_minimum_and_sale_cap(self):
        self.assertEqual(o.sale_fee(D(20)), 20)
        self.assertEqual(o.sale_fee(D(5500)), 52)
        self.assertEqual(o.sale_fee(D(10000)), 55)
        with self.assertRaises(ValueError):
            o.sale_fee(D(-2))

    def test_upper_reservation_and_cap_are_different(self):
        self.assertEqual(o.capacity(D(1000), D(1299) * 30), (1, 0, 0))
        self.assertEqual(o.capacity(D(1000), D(1300) * 30), (1, 1, 1000))
        self.assertEqual(o.capacity(D(1000), D(130000) * 30), (130, 100, 99000))
        with self.assertRaises(ValueError):
            o.capacity(0, 100)

    def test_totals_match_original_price_sample(self):
        jp = json.loads(sources.REFERENCE.read_bytes())["checks"]["tse_dec_2019"]
        s = jp["current_odd_lot_sensitivity"]
        n = s["price_count"]
        self.assertEqual(n, 3637)
        for k, r in s["by_usd"].items():
            self.assertEqual(
                r["one_share_at_reference_too_large"],
                jp["by_usd"][k]["lot_over_slot_if_one_share_allowed"],
            )
            self.assertEqual(
                r["positive_single_order_examples"] + r["one_share_with_reservation_too_large"], n
            )
            self.assertEqual(
                r["lost_to_reservation"],
                r["one_share_with_reservation_too_large"] - r["one_share_at_reference_too_large"],
            )
            self.assertLessEqual(
                r["would_need_whole_lot_route"], r["positive_single_order_examples"]
            )
        self.assertEqual(s["clock"]["daily"]["us_reviews"], 168)
        self.assertEqual(s["clock"]["month"]["us_reviews"], 8)
