from datetime import date
from unittest import TestCase

from audit import filings, identity


def sample(d, security="Stock", symbol="ABC", ranks=True, counts=10):
    rank = "1.0" if ranks else ""
    return [d, security, symbol, rank, rank, "1.0", rank] + [str(counts)] * 12


class SecurityKeyTests(TestCase):
    def setUp(self):
        self.days = ["20191001", "20191002", "20191003"]
        self.rows = [identity.HEADER]
        for i, d in enumerate(self.days):
            self.rows.extend([sample(d, "ETF", "XYZ"), sample(d, symbol="TRUE", counts=0)])
            self.rows.append(sample(d, symbol=["OLD", "MID", "NEW"][i]))

    def run_panel(self):
        return identity.coverage(iter(self.rows), self.days)

    def test_midquarter_lifecycle_and_valid_text_ticker(self):
        rows, collisions, _ = self.run_panel()
        self.assertFalse(collisions)
        self.assertEqual(rows["Stock"]["distinct_tickers"], 4)
        self.assertEqual(rows["Stock"]["zero_in_both_trade_counts"], 3)
        for key in (
            "first_but_not_last",
            "last_but_not_first",
            "neither_endpoint",
            "present_all_sessions",
            "present_at_both_ends",
        ):
            self.assertEqual(rows["Stock"][key], 1)
        self.assertEqual(rows["ETF"]["present_all_sessions"], 1)

    def test_only_matching_trades_and_empty_ranks_may_share_key(self):
        extra = sample(self.days[1], symbol="MID", ranks=False)
        self.rows.insert(6, extra)
        rows, collisions, _ = self.run_panel()
        self.assertEqual(collisions, {(self.days[1], "Stock", "MID")})
        self.assertEqual(rows["Stock"]["ticker_sessions"], 6)
        self.assertEqual(rows["Stock"]["rows"], 7)
        extra[-1] = "99"
        with self.assertRaises(ValueError):
            self.run_panel()

    def test_missing_session_or_type_is_not_no_activity(self):
        self.rows.pop(4)
        with self.assertRaises(ValueError):
            self.run_panel()

    def test_repeated_full_row_halts_instead_of_silent_drop(self):
        self.rows.append(self.rows[-1])
        with self.assertRaises(ValueError):
            self.run_panel()

    def test_reject_out_of_order_or_malformed(self):
        self.rows.extend([sample(self.days[0])])
        with self.assertRaises(ValueError):
            self.run_panel()
        self.rows[-1] = sample(self.days[-1], symbol="XYZ", counts=-1)
        with self.assertRaises(ValueError):
            self.run_panel()


class NoticeTests(TestCase):
    def test_two_registrants_one_exchange_filing(self):
        acc = "0000000009-19-000321"
        lines = [f"{c}|X|25-NSE|2019-10-04|edgar/data/{c}/{acc}.txt" for c in (3, 7)]
        master, _ = filings.parse_master(lines, forms=("25-NSE", "25", "25-NSE/A"))
        master["25"] = {"0000000004-19-000322": {(7, date(2019, 10, 12))}}
        diag, roles = identity.notices(master, {3: "Exchange"})
        self.assertEqual((diag["rows_25_nse"], diag["accessions_25_nse"]), (2, 1))
        self.assertEqual(diag["ciks_in_both"], 1)
        self.assertEqual(diag["accession_prefix_differs_from_exchange_cik"], [acc])
        self.assertEqual(roles[acc], (3, 7))
        for exchanges in ({}, {9: "Not identified"}, {3: "A", 7: "B"}):
            with self.assertRaises(ValueError):
                identity.notices(master, exchanges)
