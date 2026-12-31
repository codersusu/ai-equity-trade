from decimal import Decimal as D
from unittest import TestCase

from audit import eps_frame as f
from audit import eps_vintages as v


def row(year=2019, cik=42, code="A", **updates):
    return {
        "form": "10-Q",
        "cik": str(cik),
        "period": f"{year}0630",
        "fy": str(year),
        "fye": "1231",
        "fp": "Q2",
        "nciks": "1",
        "filed": f"{year}0721",
        "prevrpt": "0",
        "accepted": f"{year}-07-21 17:20:00.0",
        "adsh": code,
        **updates,
    }


def label(**updates):
    return {
        "adsh": "A",
        "tag": f.EPS,
        "ddate": "20190630",
        "version": "us-gaap/2019",
        "uom": "USD",
        "qtrs": "1",
        "value": "1.0",
        "coreg": "",
        "segments": "",
        **updates,
    }


def example(ya=1, yb=1, yc=2, yd=2, cik=42):
    def one(y, before, current):
        d = f.submissions([row(y, cik, code=f"{cik}-{y}")], y)[1][cik]
        return {
            **d,
            "eps": D(current),
            "comparative_eps": D(before),
            "shares": D(100),
            "comparative_shares": D(100),
        }

    return one(2018, 0, ya), one(2019, yb, yc), one(2020, yd, 0)


class ArchiveTests(TestCase):
    def test_amendment_not_used_to_remove_original(self):
        funnel, book = f.submissions([row(prevrpt="1"), row(form="10-Q/A", code="B")], 2019)
        self.assertEqual(funnel["original_10q"], 1)
        self.assertEqual(book[42]["amended_flag"], 1)

    def test_exclude_duplicate_and_invalid_filings(self):
        rows = [
            row(),
            row(code="B"),
            row(cik=1, period="20190629"),
            row(cik=2, fp="Q1"),
            row(cik=3, fye="0630"),
            row(cik=4, fy="2018"),
            row(cik=5, nciks="2"),
            row(cik=6, filed="20191001"),
            row(cik=0),
        ]
        brief, book = f.submissions(rows, 2019)
        self.assertEqual(brief["multiple_issuers_excluded"], 1)
        self.assertFalse(book)

    def test_no_ytd_segment_or_basic(self):
        invalid = [
            label(**{field: other})
            for field, other in [
                ("qtrs", "2"),
                ("uom", "shares"),
                ("version", "gaap/2019"),
                ("coreg", "4"),
                ("segments", "A"),
                ("tag", "EarningsPerShareBasicAndDiluted"),
                ("ddate", "20170630"),
                ("value", ""),
                ("adsh", "B"),
            ]
        ]
        self.assertFalse(f.facts(invalid, {"A"}, 2019))
        with self.assertRaises(ValueError):
            f.facts([label(value="NaN")], {"A"}, 2019)

    def test_exact_zero_distinct_from_missing(self):
        _, data = f.submissions([row()], 2019)
        facts = f.facts(
            [
                label(),
                label(value="1.00"),
                label(ddate="20180630", value="0"),
                label(tag=f.SHARES, uom="shares", value="1000"),
            ],
            {"A"},
            2019,
        )
        status = f.combine(data, facts)
        self.assertEqual(data[42]["comparative_eps"], 0)
        self.assertEqual(status["comparative_eps"]["unique"], 1)
        self.assertEqual(data[42]["shares"], 1000)
        self.assertIsNone(data[42]["comparative_shares"])

    def test_conflicts_not_averaged(self):
        _, data = f.submissions([row()], 2019)
        stats = f.combine(data, f.facts([label(), label(value="1.01")], {"A"}, 2019))
        self.assertIsNone(data[42]["eps"])
        self.assertEqual(stats["eps"]["conflict"], 1)


class ComparisonTests(TestCase):
    def test_two_independent_axes(self):
        e = example(3, 1, 2, 0)
        self.assertEqual(v.inspect(*e[:2])["category"], "reversed")
        self.assertEqual(v.inspect(*e)["category"], "reversed")
        self.assertEqual(v.inspect(*e)["before"], "up")
        self.assertEqual(v.inspect(*e)["after"], "down")
        self.assertEqual(v.inspect(*e[:2])["before"], "down")

    def test_tie_changes_and_threshold_strict(self):
        e = example(0, "0.01", 0, -1)
        a = v.inspect(*e[:2])
        self.assertEqual(a["category"], "tie_changed")
        self.assertFalse(a["beyond_one_cent"])
        self.assertEqual(v.inspect(*e)["category"], "amount_only")
        self.assertEqual(v.inspect(*example()[:2])["category"], "unchanged")

    def test_share_diagnostics_separate(self):
        prior, now, later = example(2, 2, 0, -1)
        prior["shares"] = None
        later["comparative_shares"] = D(200)
        a = v.summary([v.inspect(prior, now), v.inspect(prior, now, later)])
        self.assertEqual(a["share_count_association"]["EPS_unchanged"]["not_comparable"], 1)
        self.assertEqual(a["share_count_association"]["EPS_changed"]["different"], 1)
        self.assertEqual(a["different_issuers"], 1)
        self.assertEqual(a["transitions"]["down"]["down"], 2)

    def test_no_future_or_nonchronological_match(self):
        p, c, d = example()
        c["accepted"] = p["accepted"]
        self.assertFalse(v.pairs({42: p}, {42: c})[1])
        d["comparative_eps"] = None
        self.assertFalse(v.triples([(p, c)], {42: d})[1])

    def test_leakage_review_keeps_priority(self):
        cases = [
            example(0, 1, 5, 7, cik=3),
            example(0, 1, 5, 1, cik=4),
            example(0, 1, 5, -1, cik=5),
        ]
        self.assertEqual(set(v.choose(cases, True)), {"reversed"})
        self.assertEqual(set(v.choose(cases[:2], True)), {"tie_changed"})
        self.assertFalse(v.choose([example()], True))

    def test_ties_in_group_resolved_by_pinned_rank(self):
        cases = [example(0, 1, 5, 7, cik=n)[:2] for n in (74, 93, 12)]
        self.assertEqual(v.choose(cases, False), v.choose(cases[::-1], False))
        v0 = v.choose(cases, False)["amount_only"]
        self.assertEqual(v0["rank"], min(map(v.rank, cases)))
        self.assertEqual(v0["count"], 3)

    def test_unmatched_current_stays_in_frame(self):
        prior, t, _ = example()
        _, now, _ = example(cik=46)
        brief, match = v.pairs({42: prior}, {42: t, 46: now})
        self.assertEqual((brief["unique_current"], brief["unique_previous"], len(match)), (2, 1, 1))
        self.assertEqual(v.summary([])["observations"], 0)
