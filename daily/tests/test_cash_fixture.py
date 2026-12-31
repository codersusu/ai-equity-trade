import json
from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as F
from unittest import TestCase

from audit import basket_budget as bb
from audit import cash_fixture as c
from audit.cash_identity import DAY, Sheet, capacity, charge, needed


class ArtificialCashTests(TestCase):
    def setUp(self):
        self.rows = c.states(1, F(0))
        self.held = self.rows["held"]

    def test_receipt_not_created_by_a_price(self):
        self.assertEqual(self.held.free, F("80.541"))
        self.assertEqual(self.held.units, 0)
        self.assertEqual(self.held.equity, 1000)
        with self.assertRaises(ValueError):
            self.held.receive(None)
        with self.assertRaises(ValueError):
            self.held.reserve(**c.BUY)
        self.assertEqual(self.held.free, F("80.541"))
        miss = c.terminal_examples()["confirmed_miss"]
        self.assertEqual((miss["free"], miss["fees"], miss["units"]), ("1000", "0", 0))

    def test_submitted_size_cannot_use_tomorrow(self):
        low = replace(c.ENTRY, unit_price=F(90), volume_ceiling=11)
        self.assertEqual(self.held.held.limit, 102)
        self.assertEqual(capacity(F(1000), F(90), 1), 11)
        self.assertEqual(self.held.receive(low).units, 9)
        self.assertEqual(self.held.receive(low).free, F("188.595"))
        with self.assertRaises(ValueError):
            self.held.receive(replace(low, units=11))
        with self.assertRaises(ValueError):
            Sheet().reserve(**dict(c.BUY, q=10))

    def test_missing_stale_or_late_clocks(self):
        adverse = [
            {"ready": None},
            {"close": 1100},
            {"ready": 1030},
            {"deadline": 1020},
            {"session": 990, "deadline": 985, "submitted": 980},
            {"session": DAY + 560},
            {"session": False},
            {"submitted": -1},
            {"q": True},
            {"q": 1.5},
            {"q": 0},
        ]
        for change in adverse:
            with self.subTest(change=change), self.assertRaises(ValueError):
                Sheet().reserve(**{**c.BUY, **change})

    def test_preassigned_receipt_checks(self):
        bad = [
            {"units": 10},
            {"units": F(2)},
            {"units": 0},
            {"units": False},
            {"unit_price": None},
            {"unit_price": F(102)},
            {"unit_price": F(103)},
            {"unit_price": F("95.001")},
            {"unit_price": F(0)},
            {"volume_ceiling": 8},
            {"volume_ceiling": None},
            {"confirmed": c.BUY["session"] - 1},
            {"confirmed": None},
            {"eligible": False},
            {"eligible": None},
            {"halted": True},
            {"halted": None},
        ]
        for change in bad:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.held.receive(replace(c.ENTRY, **change))
        with self.assertRaises(ValueError):
            self.held.receive(c.ENTRY).receive(c.ENTRY)

    def test_exact_capacity_monotonic_and_fee_bounds(self):
        for p in (F("1.07"), F("3.50"), F("97.50"), F(100), F("215.79")):
            for m in (1, 2):
                for q in (1, 2, 9, 10, 199, 200, 201, 999):
                    bound = needed(q, p, m)
                    self.assertEqual(capacity(bound, p, m), q)
                    self.assertEqual(capacity(bound - F(1, 10**6), p, m), q - 1)
                    self.assertEqual(needed(q, bb.limit(p), 1), bb.need(q, p, "protect_fixed"))
        self.assertEqual(capacity(F(0), F(102), 1), 0)
        self.assertEqual(charge(0, F(100), 1), 0)
        for args in ((F(-1), F(10), 1), (F(1000), 100.0, 1), (F(1000), F(100), 0)):
            with self.assertRaises(ValueError):
                capacity(*args)

    def test_partial_terminal_receipt(self):
        partial = self.held.receive(replace(c.ENTRY, units=6, volume_ceiling=6))
        self.assertEqual(
            (partial.units, partial.due("purchase"), partial.free, partial.reserved),
            (6, F("601.30"), F("398.7"), 0),
        )
        self.assertEqual(partial.equity, F("998.70"))
        self.assertEqual(partial.fees, F("1.30"))

    def test_outstanding_payable_never_free(self):
        a, b = self.rows["purchase"], self.rows["purchase_paid"]
        self.assertEqual(a.free, b.free)
        self.assertEqual(a.equity, b.equity)
        self.assertEqual(a.cash - b.cash, a.due("purchase"))
        for forged in ({"cash": F(0)}, {"units": -1}, {"units": F(11, 2)}, {"cash": 1000.0}):
            with self.assertRaises(ValueError):
                replace(a, **forged)
        with self.assertRaises(ValueError):
            a.split(2 * DAY + 550, F(2))
        with self.assertRaises(ValueError):
            a.distribution(2 * DAY + 560, F("0.50"), F(0))

    def test_split_and_ex_do_not_mint_value(self):
        a, b, e, s = (self.rows[k] for k in ("purchase_paid", "split", "ex", "sold"))
        self.assertEqual((a.units, a.mark, b.units, b.mark), (9, 100, 18, 50))
        self.assertEqual(a.equity, b.equity)
        self.assertEqual(b.equity, e.equity)
        self.assertEqual(e.due("dividend"), 9)
        self.assertEqual(e.free, b.free)
        self.assertEqual(s.due("dividend"), 9)
        self.assertEqual(s.units, 0)
        self.assertEqual(s.free, e.free)
        with self.assertRaises(ValueError):
            b.split(b.when + 1, F(2))
        with self.assertRaises(ValueError):
            a.split(a.when + 1, F(1, 2))
        with self.assertRaises(ValueError):
            self.held.split(c.BUY["submitted"] + 1, F(2))
        with self.assertRaises(ValueError):
            e.distribution(e.when + 1, F(".50"), F(0))

    def test_sale_cannot_exceed_quantity_or_eligibility(self):
        s = self.rows["ex"]
        for change in (
            {"units": 19},
            {"eligible": False},
            {"halted": True},
            {"volume_ceiling": 16},
            {"unit_price": F(0)},
            {"confirmed": 0},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                s.sale(replace(c.EXIT, **change), **c.SELL)
        for change in ({"authorized_units": 19}, {"ready": None}, {"session": c.SELL["deadline"]}):
            with self.assertRaises(ValueError):
                s.sale(c.EXIT, **{**c.SELL, **change})

    def test_confirmed_credits_only(self):
        sold = self.rows["sold"]
        ready = 5 * DAY + 600
        for amt, when, confirmation in [
            (F(9), None, ready),
            (F(9), ready, None),
            (F(9), ready + 2, ready),
            (F(9), sold.when - 1, sold.when),
            (F(10), ready, ready + 1),
            (F("6.30"), ready, ready + 1),
            (9.0, ready, ready + 1),
        ]:
            with self.assertRaises(ValueError):
                sold.settle("dividend", amount=amt, available=when, confirmed=confirmation)
        with self.assertRaises(ValueError):
            self.rows["both"].settle(
                "dividend", amount=F(9), available=6 * DAY, confirmed=6 * DAY + 1
            )

    def test_reconcile_using_independent_decimal_amounts(self):
        # Use the known minimum on every nonzero receipt here. These are small orders.
        def all_in(q, p, m):
            fee = D(0) if not q else min(D(1), D(q) * p / 100)
            return m * (fee + D(q) * p / 2000)

        out = c.audit()
        self.assertEqual(out, json.loads(c.RESULT.read_bytes()))
        for mult in (1, 2):
            for pct in (0, 30):
                rows = out["cases"][f"costs_{mult}x_withholding_{pct}pct"]
                held = 918 + all_in(9, D(102), mult)
                debit = 900 + all_in(9, D(100), mult)
                proceeds = 891 - all_in(18, D("49.50"), mult)
                div = 9 - D(pct) * 9 / 100
                free = 1000 - debit
                amounts = [
                    D(1000),
                    1000 - held,
                    free,
                    free,
                    free,
                    free,
                    free,
                    free + proceeds,
                    free + proceeds + div,
                    free + div,
                    free + div + proceeds,
                ]
                stages = [
                    "start",
                    "held",
                    "purchase",
                    "purchase_paid",
                    "split",
                    "ex",
                    "sold",
                    "sale_credit",
                    "both",
                    "reverse_dividend_first",
                    "reverse_both",
                ]
                for key, expected in zip(stages, amounts, strict=True):
                    row = rows[key]
                    self.assertEqual(D(row["free"]), expected)
                    if "units_that_fit_other_reference" in row:
                        p = D("99.45")
                        fits = max(n for n in range(12) if n * p + all_in(n, p, mult) <= expected)
                        self.assertEqual(row["units_that_fit_other_reference"], fits)
                        self.assertEqual(D(row["equity"]), free + proceeds + div)
                self.assertEqual(rows["both"], rows["reverse_both"])
                self.assertEqual(
                    rows["both"]["units_that_fit_other_reference"],
                    10 if mult == 1 and pct == 0 else 9,
                )
