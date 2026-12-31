from datetime import date, timedelta
from io import BytesIO
from unittest import TestCase

from audit import funding_inputs as src
from audit import settlement_clock as sc


def weekdays(d, n):
    return [d + timedelta(days=h) for h in range(n) if (d + timedelta(days=h)).weekday() < 5]


class ClockTests(TestCase):
    def test_gap_censors_before_and_during_but_not_after(self):
        sessions = weekdays(date(2020, 5, 4), 22)
        gaps = sessions[5:7]
        labels = [t for t in sessions if t not in gaps]
        r = sc.tabulate(list(range(10)), sessions, labels, "T2", gaps)
        self.assertEqual(r["sale_in_gap"], 2)
        self.assertEqual(r["maturity_gap"], 2)
        self.assertEqual(r["date_comparable"], 6)
        self.assertEqual(r[sc.AFTER]["buy_gap"], 1)
        self.assertEqual(r[sc.PREOPEN]["buy_gap"], 0)
        self.assertEqual(sc.collisions(sessions, labels, gaps)["observed"], {})
        weekly = sc.tabulate([0, 5, 10], sessions, labels, "all", gaps)
        self.assertEqual(weekly[sc.AFTER]["anchor_gap"], 1)
        self.assertEqual(weekly[sc.AFTER]["anchor_end"], 1)
        self.assertEqual(weekly[sc.AFTER]["paired"], 0)

    def test_any_unexplained_calendar_change_fails(self):
        dates = set(weekdays(date(2021, 1, 4), 8))
        with self.assertRaisesRegex(ValueError, "unaccounted"):
            sc.verified_gaps(dates, dates)

    def test_trade_date_sets_lag_at_transition(self):
        dates = [date(2017, 9, j) for j in (1, 5, 6, 7, 8, 11, 12)]
        result = sc.collisions(dates, dates)
        for group in result.values():
            self.assertEqual(group, {"2017-09-07": ["2017-09-01", "2017-09-05"]})
        for d in dates[:2]:
            self.assertEqual(sc.settlement_day(d, dates), dates[3])

    def test_bank_holiday_keeps_original_lag(self):
        t = weekdays(date(2019, 10, 10), 14)
        # Thursday, Friday, Monday, Tuesday. No Monday label for this example.
        s = [d for d in t if d != t[2]]
        self.assertEqual(sc.settlement_day(t[0], s), t[3])
        self.assertEqual(sc.settlement_day(t[1], s), t[4])
        self.assertEqual(sc.settlement_day(t[2], s), t[4])
        self.assertEqual(sc.settlement_day(t[0], t), t[2])
        self.assertEqual(sc.opening_index(t[3], t, sc.PREOPEN), 3)
        self.assertEqual(sc.opening_index(t[3], t, sc.AFTER), 4)

    def test_clearing_during_trading_halt(self):
        s = weekdays(date(2018, 12, 3), 9)
        t = [u for u in s if u != date(2018, 12, 5)]
        d = sc.settlement_day(t[0], s)
        self.assertEqual(d, date(2018, 12, 5))
        self.assertEqual(sc.opening_index(d, t, sc.PREOPEN), 2)
        self.assertEqual(sc.opening_index(d, t, sc.AFTER), 2)

    def test_fixed_veterans_and_october_examples(self):
        t = weekdays(date(2017, 10, 1), 440)
        m = sc.guess(t)
        self.assertNotIn(date(2017, 10, 9), m)
        self.assertIn(date(2017, 11, 10), m)
        self.assertNotIn(date(2018, 11, 12), m)

    def test_terminal_anchor_and_trade_censored_separately(self):
        t = weekdays(date(2020, 5, 4), 12)
        a = sc.tabulate([0, 5], t, t, "T2")
        self.assertEqual(a["all"], 2)
        self.assertEqual(a[sc.AFTER]["no_next_anchor"], 1)
        self.assertEqual(a[sc.AFTER]["observed"], {"2": 1})
        self.assertEqual(a[sc.PREOPEN]["observed"], {"3": 1})
        b = sc.tabulate(list(range(10)), t, t, "T2")
        self.assertEqual(b["date_censored"], 2)
        self.assertEqual(b[sc.AFTER]["no_buy_date"], 1)
        self.assertEqual(b[sc.AFTER]["observed"], {"0": 7})
        self.assertEqual(b[sc.PREOPEN]["observed"], {"0": 8})

    def test_common_intervals_and_limited_attempts(self):
        t = weekdays(date(2016, 10, 3), 26)
        s = [v for v in t if v != t[5]]
        comp = sc.tabulate([0, 5, 10, 15], t, s, "T3")
        self.assertEqual(comp[sc.AFTER]["observed"], {"1": 3})
        self.assertEqual(sc.remaining(5, 5), 0)
        self.assertEqual(sc.remaining(2, 7), 3)
        self.assertEqual(sc.remaining(5, 3), 0)
        with self.assertRaises(ValueError):
            sc.remaining(None, 1)

    def test_anchored_on_day_before_holiday_shift(self):
        t = weekdays(date(2018, 10, 1), 20)
        s = [d for d in t if d != date(2018, 10, 8)]
        r = sc.tabulate([3, 6, 9, 13], t, s, "all")
        self.assertEqual(r["date_later"], 1)
        self.assertEqual(r[sc.PREOPEN]["transitions"]["1_to_0"], 1)
        self.assertEqual(r[sc.AFTER]["shift"]["1"], 1)


class FileTests(TestCase):
    def test_three_known_2013_member_names_only(self):
        for part in ("201305a", "201305b", "201306b"):
            self.assertIn(f"cnsfail{part}.txt", src.expected_members(part))
        self.assertIn("cnsfails201306a.txt", src.expected_members("201306a"))
        self.assertEqual(len(src.expected_members("2004q1")), 1)

    def test_extra_separator_still_reconciles(self):
        body = b"20210420|123456789|TST|4|text|more|2.14"
        trailer = b"Trailer record count 1\nTrailer total quantity of shares "
        for value in (b"4", b"5"):
            buf = BytesIO(b"\n".join((src.settlement.HEADER, body, trailer + value)))
            args = (buf, date(2021, 4, 15), date(2021, 4, 30))
            if value == b"4":
                totals, days, _ = src.member(*args)
                self.assertEqual(totals["extra_separator_rows"], 1)
                self.assertEqual(days, {date(2021, 4, 20)})
            else:
                with self.assertRaisesRegex(ValueError, "trailer"):
                    src.member(*args)

    def test_coverage_and_membership(self):
        urls = src.cns_urls()
        self.assertEqual(len(urls), 322)
        self.assertEqual(len(src.previous()[1]), 83)
        self.assertTrue(urls["2004q1"].endswith("fails-deliver-data/cnsp_sec_fails_2004q1.zip"))
        self.assertTrue(urls["201910a"].endswith("/cnsfails201910a_0.zip"))
        self.assertIn("node/add", urls["202004b"])
        self.assertNotIn("202201a", urls)

    def test_ordered_april_overlap_ignores_only_line_endings(self):
        row = b"20040401|X|ABC|123|x|."
        for sep in (b"\n", b"\r\n"):
            stream = BytesIO(
                sep.join(
                    (
                        src.settlement.HEADER,
                        row,
                        b"Trailer record count 1",
                        b"Trailer total quantity of shares 123",
                    )
                )
            )
            counts, days, shared = src.member(stream, date(2004, 3, 22), date(2004, 4, 1))
            self.assertEqual(shared, [row])
            self.assertEqual(days, {date(2004, 4, 1)})
            self.assertEqual(counts["rows"], 1)

    def test_never_impute_invalid_date_or_quantity(self):
        for body in (
            b"20200404|x|X|22|a|.",
            b"20200403|x|X|bad|a|.",
            b"20200403|x|X|22|a|.",
            b"20200403|x|X|22|a|b|.",
        ):
            with self.assertRaises(ValueError):
                src.member(
                    BytesIO(src.settlement.HEADER + b"\n" + body),
                    date(2020, 4, 1),
                    date(2020, 4, 14),
                )

    def test_known_missing_trailer_period(self):
        body = b"20080908|x|X|22|a|."
        x, ds, _ = src.member(
            BytesIO(src.settlement.HEADER + b"\n" + body), date(2008, 9, 1), date(2008, 9, 30)
        )
        self.assertEqual(x["without_trailer"], 1)
        self.assertEqual(ds, {date(2008, 9, 8)})
