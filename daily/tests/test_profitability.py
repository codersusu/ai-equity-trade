"""Financial statement identity and hindsight checks. No prices or factor returns."""

from decimal import Decimal as D
from unittest import TestCase

from audit import profitability as gp


def record(a=10000, g=None, r=None, c=None, acc="a"):
    facts = {}
    for key, v in zip(("assets", "gross", "revenue", "cost"), (a, g, r, c), strict=True):
        if v is not None:
            facts[key] = [gp.Fact(key, "us-gaap/2018", D(v))]
    return gp.Record({"adsh": acc}, facts)


class ProfitFields(TestCase):
    def setUp(self):
        self.meta = {
            "cik": "1",
            "adsh": "x",
            "sic": "2599",
            "form": "10-K",
            "nciks": "1",
            "fp": "FY",
            "period": "20181231",
        }

    def test_denominator(self):
        frame = [self.meta, {**self.meta, "adsh": "y"}]
        for k, r in enumerate(
            [
                {"form": "10-K/A"},
                {"fp": "Q3"},
                {"nciks": "2"},
                {"sic": "6000"},
                {"sic": ""},
                {"sic": "7000"},
            ],
            2,
        ):
            frame.append({**self.meta, **r, "adsh": str(k), "cik": str(k)})
        found, counts = gp.filter_cohort(frame, gp.COHORT)
        self.assertEqual(list(found), ["7"])
        self.assertEqual(counts["original_10k"], 7)
        self.assertEqual(counts["excluded"]["repeated_cik_rows"], 2)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            gp.filter_cohort([self.meta] * 2, gp.COHORT)

    def test_facts_require_annual_period_matching_statement_and_context(self):
        mapping = {"Assets": "assets", "GrossProfit": "gross"}
        example = {
            "adsh": "x",
            "inpth": "0",
            "version": "us-gaap/2018",
            "stmt": "IS",
            "tag": "GrossProfit",
        }
        gross = {
            **example,
            "qtrs": "4",
            "ddate": "20181231",
            "uom": "USD",
            "value": "-4",
            "segments": "",
            "coreg": "",
        }
        assets = {**gross, "stmt": "BS", "tag": "Assets", "qtrs": "0", "value": "10"}
        keys = gp.map_statements([example, assets, example], {"x"}, mapping)
        self.assertFalse(
            gp.map_statements(
                [{**example, "stmt": "CI"}, {**assets, "inpth": "1"}, {**example, "version": "x"}],
                {"x"},
                mapping,
            )
        )
        rows = [gross, assets]
        for changes in (
            {"coreg": "ABC"},
            {"segments": "Region=China;"},
            {"ddate": "20171231"},
            {"uom": "EUR"},
            {"qtrs": "1"},
            {"version": "us-gaap/2019"},
        ):
            rows.append({**gross, **changes})
        entries = gp.collect(rows, {"x": self.meta}, mapping, keys)
        self.assertEqual(entries[1].direct, D(-4))
        with self.assertRaisesRegex(ValueError, "numeric key repeated"):
            gp.collect(rows + [gross], {"x": self.meta}, mapping, keys)

    def test_missing_is_not_zero_and_equal_values_do_not_remove_ambiguity(self):
        r = record(g=0, r=0)
        self.assertEqual(r.direct, 0)
        self.assertIsNone(r.candidate)
        r = record(g=0, r=0, c=0)
        self.assertTrue(r.exact)
        r.facts["cost"].append(gp.Fact("CostOfGoodsSold", "us-gaap/2018", D(0)))
        self.assertIsNone(r.candidate)
        self.assertFalse(r.exact)
        self.assertIsNone(record(a=-1, g=1).direct)
        self.assertIsNone(record(a=0, g=-2).direct)
        self.assertIsNone(record(a=None, r=1, c=2).candidate)

    def test_diagnostic_thresholds_and_precedence(self):
        start = record(g=-4, r=7, c=10)
        self.assertFalse(start.gap)  # exactly 1 bp
        self.assertTrue(record(g=-4, r=7, c=9).gap)
        end = record(g=96)
        self.assertFalse(gp.differs(start, end, 100))
        self.assertTrue(gp.differs(start, record(g="96.0001"), 100))
        self.assertEqual(gp.stratum(record(g=-2, r=1, c=3), record(g=99)), gp.GROUPS[0])
        self.assertEqual(gp.stratum(record(g=-2, r=2, c=6), end), gp.GROUPS[1])
        self.assertEqual(gp.stratum(record(r=1, c=9), None), gp.GROUPS[2])
        self.assertEqual(gp.stratum(record(g=5, r=6, c=1), None), gp.GROUPS[3])
        self.assertEqual(gp.stratum(record(), None), gp.GROUPS[4])

    def test_later_report_never_supplies_first_year(self):
        first = {1: record(g=9), 2: record(), 3: record(g=-1), 4: record(g=3)}
        second = {2: record(g=12), 3: record(g=0), 4: record(g=-3), 5: record(g=4)}
        result = gp.compare(first, second)
        self.assertEqual(result["unmatched_cik"], 1)
        self.assertEqual(result["later_only_direct_within_join"], 1)
        self.assertEqual(result["direct_in_both"], 2)
        self.assertEqual(result["different_sign_or_zero"], 2)
        self.assertEqual(result["opposite_sign"], 1)
        self.assertIsNone(first[2].direct)

    def test_blind_review_order(self):
        x = {k: record(acc=str(k)) for k in range(10)}
        c, a = gp.sample(x, {})
        d, b = gp.sample(dict(reversed(list(x.items()))), {})
        self.assertEqual(c, d)
        self.assertEqual(list(a), list(b))
        self.assertEqual(len(a), 3)
        hashes = [t["digest"] for t in a.values()]
        self.assertEqual(hashes, sorted(hashes))

    def test_signed_columns_and_ambiguous_headers(self):
        from lxml import html

        from audit import profit_review as review

        def row(*cells):
            return html.fromstring("<tr>" + "".join(f"<td>{t}</td>" for t in cells) + "</tr>")

        col = review.column(row("2019", "2018", "2017"))
        self.assertEqual(col, (1, 3))
        self.assertEqual(
            review.read_line(
                row("Gross profit", "$", "15", "(4,682", ")", "1"), col, "gross", 1000
            ),
            D(-4682000),
        )
        with self.assertRaisesRegex(ValueError, "amount"):
            review.read_line(row("Gross profit", "15", "—", "1"), col, "gross", 1000)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            review.column(row("2018", "2018"))
        with self.assertRaisesRegex(ValueError, "row label"):
            review.read_line(row("Cost", "15", "2", "1"), col, "gross", 1000)

    def test_published_selection_and_controls(self):
        import json

        from audit import profit_review, sources

        report = json.loads(sources.REFERENCE.read_bytes())["checks"]["gross_profit_data"]
        self.assertEqual(report["scope_sha256"], sources.digest(gp.PLAN))
        rows = report["files"]["edgar_fsd"]["aggregates"]
        self.assertEqual(rows["n"], 2451)
        self.assertEqual(rows["direct"], 991)
        self.assertEqual(rows["both"], 873)
        self.assertEqual(rows["exact"], 860)
        self.assertEqual(rows["candidate_only"], 438)
        self.assertEqual(rows["no_pair_despite_assets"], 998)
        self.assertEqual(report["comparison"]["direct_in_both"], 869)
        self.assertEqual(report["comparison"]["abs_change_over_100bp"], 54)
        for k, v in rows.items():
            self.assertEqual(v, sum(r[k] for r in report["by_sic"].values()))
        self.assertEqual(len(report["sample"]), 15)
        self.assertEqual(set(report["raw_review"]), set(profit_review.LAYOUT))
        self.assertEqual(sum(r["source_facts_matched"] for r in report["raw_review"].values()), 63)
        for k, amount in [
            ("gp_1023364_19", -9014000),
            ("gp_1346302_19", 2365000),
            ("gp_1587523_19", -400000),
        ]:
            self.assertEqual(D(report["raw_review"][k]["extra_line_effect_on_gross_usd"]), amount)
