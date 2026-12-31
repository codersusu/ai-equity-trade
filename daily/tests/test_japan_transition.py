import json
from dataclasses import replace
from datetime import date
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit import japan_transition as t
from audit import japan_units as u

OLD = "1 貸借 100 495.00 (3) 525.00 (25) 490.00 (20) 500.00 (25) 512.00"
NEW = "1 貸借 100 4,980.00 (26) 5,200.00 (26) 4,960.00 (27) 5,101.00 (28) 5,050.50"
EXAMPLE = "1111　例　普通株式\nSample\n株式併合\nstock merge\n" + OLD + "\n" + NEW
EVENT = u.Change("（株）例", u.FINAL, date(2018, 9, 26), 1000, 100, Fraction(10))


class UnitChanges(TestCase):
    def test_exact_factors_and_direction(self):
        self.assertEqual(u.factor("同時に、株式併合（2.5株→1株）を実施"), Fraction(5, 2))
        self.assertEqual(u.factor("同時に、株式分割(1株→1.3株)を実施"), Fraction(10, 13))
        self.assertEqual(u.factor("- "), 1)
        for text in (
            "",
            "無",
            "同時に、株式分割(10株→1株)を実施",
            "同時に、株式併合(10株→0株)を実施",
            "同時に、株式併合(1株→10株)を実施",
        ):
            with self.assertRaises(ValueError):
                u.factor(text)

    def test_sheet_semantics(self):
        row = ["（株）例", 1111.0, 43374.0, 43369.0, "1000→100", "同時に、株式併合(10株→1株)を実施"]
        self.assertEqual(u.parse(row), ("1111", EVENT))
        for index, bad in (
            (1, 1111.1),
            (2, 43375),
            (3, 43374),
            (3, 43369.1),
            (4, "1000→1000"),
            (5, "-"),
        ):
            with self.assertRaises(ValueError):
                u.parse(row[:index] + [bad] + row[index + 1 :])

    def test_lot_ratio_can_rise(self):
        variants = [replace(EVENT, old_for_one_new=Fraction(x)) for x in (10, 5, 1, 100)]
        r = u.distribution(variants)
        self.assertEqual(
            (r["unchanged"], r["lower"], r["higher"], r["exactly_one_tenth"]), (1, 2, 1, 1)
        )
        with self.assertRaises(ValueError):
            u.distribution([replace(EVENT, old=500)])

    def test_two_prices_and_one_printed_unit(self):
        rows = t.prices(EXAMPLE)
        self.assertEqual((rows[0].unit, rows[1].unit), (100, 100))
        self.assertEqual(t.matched(EVENT, EXAMPLE, rows), ("matches", 500))
        r = t.budgets([(EVENT, rows[0].close)])
        self.assertEqual(r["100000"]["false_affordable"], 1)
        self.assertEqual(r["500000"]["old_lot_within"], 1)
        self.assertEqual(r["500000"]["rescaled_new_lot_within"], 1)
        self.assertEqual(r["500000"]["newly_within"], 0)
        self.assertEqual(
            t.budgets([(replace(EVENT, old_for_one_new=Fraction(2)), Fraction(500))])["100000"][
                "newly_within"
            ],
            1,
        )
        self.assertEqual(
            t.budgets([(EVENT, Fraction(50001, 100))])["500000"]["false_affordable"], 1
        )

    def test_missing_or_damaged_quotes(self):
        for text in [
            EXAMPLE.replace("株式併合", ""),
            NEW + "\n" + OLD,
            EXAMPLE.replace("(25)", "(24)"),
            EXAMPLE.replace("525.00", "499.00"),
            EXAMPLE.replace("500.00 (25)", "500.00"),
            EXAMPLE.replace("4,980.00 (26)", "4,980.00 (25)"),
            EXAMPLE.replace("貸借 100", "貸借 10"),
        ]:
            with self.assertRaises(ValueError):
                t.prices(text)
        with self.assertRaises(ValueError):
            t.matched(replace(EVENT, trading=date(2018, 9, 27)), EXAMPLE, t.prices(EXAMPLE))
        with self.assertRaises(ValueError):
            t.match({"1111": EVENT}, {})
        with self.assertRaises(ValueError):
            t.domestic([("1111", EXAMPLE)] * 2)

    def test_filter_foreign_1000_and_professional(self):
        pairs = [
            ("1111", EXAMPLE),
            ("2222", "2222　例２\n1外 貸借 1,000 ..."),
            ("3333", "3333　例３\nTPM\n整\n100 -"),
            ("4444", "4444　例４　出資証券\n100"),
            ("55551", "55551　例５\nPreferred Stock"),
        ]
        quotes, r = t.domestic(pairs)
        self.assertEqual(list(quotes), ["1111"])
        self.assertEqual(sum(r["excluded"].values()), 4)

    def test_truncated_names_distinguished(self):
        self.assertEqual(t.name_match("（株）テスト", "テスト　普通株"), "truncated_class")
        self.assertEqual(
            t.name_match("株式会社ＡＢＣＤＥＦＧＨＩＪＫ", "ABCDEFGHIJ"), "truncated_name"
        )
        for a, b in (("ABC", "AB"), ("ABCDEFGHIJK", "ABCDEFGHIY"), ("ABC", "ABCD")):
            with self.assertRaises(ValueError):
                t.name_match(a, b)

    def test_delisted_21st_or_later_need_not_have_an_october_record(self):
        old = OLD.replace("貸借 100", "貸借 1,000")
        record = t.prices(old)
        cur = replace(EVENT, trading=u.FINAL, old_for_one_new=Fraction(1))
        w = {
            "1111": ("1111 例\nSample\n" + old, record),
            "2222": ("2222 例２\nCompany\n整\n" + old, record),
            "3333": ("3333 例３\nExit\n上場廃止(2018/09/26)\n" + old, record),
        }
        dates = [
            ["Sep. 26, 2018", "", "3333"],
            ["Oct. 12, 2018", "Company", "2222", "", "cash-out"],
        ]
        self.assertEqual(t.exits(dates, w, {"1111": cur})["residual_1000"], 1)
        with self.assertRaises(ValueError):
            t.exits(dates[:1], w, {"1111": cur})
        with self.assertRaises(ValueError):
            t.exits([["Sep. 25, 2018", "", "3333"], dates[1]], w, {"1111": cur})

    def test_year_bound_downloads_and_strict_offline_cache(self):
        option = b'<option value="archives-11.html">2018</option>'
        self.assertEqual(t.archive(option), t.JPX + "archives-11.html")
        for v in (
            option * 2,
            option.replace(b"2018", b"2019"),
            option.replace(b"archives-", b"https://example.org/archives-"),
        ):
            with self.assertRaises(ValueError):
                t.archive(v)
        with TemporaryDirectory() as d, patch.object(t, "read_public") as rd:
            sources = json.loads(t.RESULT.read_bytes())["sources"]
            with self.assertRaises(ValueError):
                t.inputs(sources, False, Path(d))
            sources["list"]["url"] = "https://example.org"
            with self.assertRaises(ValueError):
                t.inputs(sources, True, Path(d))
            rd.assert_not_called()

    def test_prespecified_summary_and_exclusions(self):
        obj = json.loads(t.RESULT.read_bytes())
        self.assertEqual(t.digest(t.PLAN), obj["spec_sha256"])
        data = obj["effective_october_1"]
        self.assertEqual(data["matched_codes"], 133)
        self.assertEqual(data["unverified_first_date_after_september"], 23)
        self.assertEqual(obj["delistings"]["of_these_matches_residual"], 1)
        for col, expected in [
            ("false_affordable", [86, 37, 8]),
            ("rescaled_new_lot_within", [29, 94, 124]),
        ]:
            self.assertEqual([data["budget_jpy"][str(x)][col] for x in t.BUDGETS], expected)
