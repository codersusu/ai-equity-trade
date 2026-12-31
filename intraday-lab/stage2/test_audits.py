"""Negative controls for staging, original filings, venue and statistics checks."""
import io
from itertools import combinations
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

import numpy as np
import pandas as pd

from cost_check import bucket
from daily_check import compact as compact_daily, FIELDS as DAILY_COLUMNS
from small_orders import update_spread
from size_attribution import stock_weights, breadth_weights
from document_check import form4, financial
from extension import breadth as hourly_breadth, FULL, UNIVERSE, pairs
from finra_check import scan, first, HEADER, START, CLOSE
from industry_match import closest, estimate
from ledger import CAL, CASES, Plan, PrintPair, Observation
from issuers import statement_availability, ownership_availability, next_trade, eps_history
from panels import read_panel, write_panel, decisions
from run_stage import check_validation, hashes
from scoring import admission
from stats import circular, holm
from verify_stage import adjust, resample


class IntegrityChecks(unittest.TestCase):
    def test_backdated_financials(self):
        a = pd.DataFrame(dict(filed=["20240308", "20240312"],
                 accepted=["2024-03-11 17:16:00.0", "2024-03-11 19:01:00.0"]))
        effective = statement_availability(a)
        days = next_trade(effective).i
        self.assertEqual(list(CAL.dates[days].strftime("%Y-%m-%d")), ["2024-03-12", "2024-03-13"])

    def test_backdated_owner_files(self):
        frame = pd.DataFrame(dict(ACCESSION_NUMBER=["c", "a", "b"], cik=[2, 1, 3],
                date=pd.to_datetime(["2024-06-13", "2024-06-13", "2024-06-17"])))
        review = pd.DataFrame(dict(accession=["b", "c"], cik=[3, 2],
                file_date=["2024-06-17", "2024-06-13"],
                accepted_et=["2024-06-14 16:00:00", "2024-06-14 15:00:00"]))
        f = ownership_availability(frame, review)
        d = next_trade(f).i
        self.assertEqual(list(CAL.dates[d].strftime("%Y-%m-%d")),
                         ["2024-06-17", "2024-06-14", "2024-06-18"])
        with self.assertRaises(ValueError):
            ownership_availability(frame, review.assign(cik=50))
        with self.assertRaises(ValueError):
            ownership_availability(frame, review.assign(accepted_et=""))
        withdrawn = review.assign(accepted_et="", review="http_404", sec_timestamp="")
        self.assertEqual(list(ownership_availability(frame, withdrawn).ACCESSION_NUMBER), ["a"])
        with self.assertRaises(ValueError):
            ownership_availability(frame.assign(usd=200000), withdrawn)

    def test_aged_out_eps_extreme(self):
        a = pd.DataFrame({"form": "10-Q", "cik": 1, "fp": "Q1", "period": np.arange(10),
             "accession": np.arange(10), "current": np.r_[1e13, np.arange(9)*.01], "year_ago": 1.,
             "date": pd.date_range("2020-01-01", periods=10)})
        self.assertAlmostEqual(eps_history(a).scale.iat[-1], np.std(np.arange(8)*.01, ddof=1))

    def test_subsets_by_exhaustive_enumeration(self):
        for n in range(1, 10):
            for m in range(0, n+1):
                for k in range(0, n+1):
                    stocks, funds = np.zeros(m), np.zeros(m+1)
                    draws = list(combinations(range(n), k))
                    for draw in draws:
                        inside = [i for i in draw if i < m]
                        stocks[inside[:3]] += 1.
                        funds[1+inside[0] if inside else 0] += 1.
                    np.testing.assert_allclose(stock_weights(n, k, m), stocks/len(draws))
                    np.testing.assert_allclose(breadth_weights(n, k, m), funds/len(draws))
        np.testing.assert_array_equal(stock_weights(2, 65, 2), [1., 1.])

    def test_digest_and_gzip_pin(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            folder = root/"validate"
            folder.mkdir()
            path = folder/"summary.csv"
            path.write_text("rule,net\nB.3,1\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                check_validation(root)
            (root/"validation.sha256").write_text(hashes(folder))
            self.assertEqual(check_validation(root).net.iat[0], 1)
            path.write_text("rule,net\nB.3,2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                check_validation(root)

    def test_decisions_survive_cache(self):
        old = CAL.dates.get_loc("2018-03-19")
        new = CAL.dates.get_loc("2024-02-02")
        pair = PrintPair(112., 1000., 113., 999., 385)
        def plan(i):
            return Observation(Plan(i, "ETF", 15, 16, 385, 110., 20), pair, pair)
        data = {"empty": [], "case": [plan(old), plan(new)]}
        with tempfile.TemporaryDirectory() as name:
            dest = Path(name)/"snapshot.parquet"
            write_panel(data, dest)
            actual = read_panel(dest)
        self.assertIn("empty", actual)
        before = {"empty": [], "case": [plan(old)]}
        early = decisions(actual, "2022-12-31")
        pd.testing.assert_frame_equal(early, decisions(before, "2022-12-31"))
        self.assertFalse(early.equals(decisions(actual, "2024-02-05")))

    def test_boundaries_and_partial_gates(self):
        names = [f"R.{i:02}" for i in range(42)]
        ok = dict(total_pct=1., cagr_pct=3., active=30, sharpe=1.,
                  positive_complete_years=2, ex_five_pct=1., ex_year_pct=1., unresolved=0)
        validation = pd.DataFrame([dict(rule=n, scenario="base", window="validate", **ok) for n in names])
        test = pd.DataFrame([dict(rule=n, scenario=c, **ok) for n in names for c in CASES])
        infer = pd.DataFrame({"rule": names, "p_holm": .049999})
        infer.loc[0, "p_holm"] = .05
        test.loc[(test.rule == names[1]) & (test.scenario == "late"), "unresolved"] = 1
        test.loc[(test.rule == names[2]) & (test.scenario == "stress_late"), "total_pct"] = 0.
        validation.loc[3, "total_pct"] = 0.
        out = admission(validation, test, infer)
        self.assertEqual(out.passed.tolist(), [0]*4+[1]*38)

    def test_independent_draw_counts(self):
        samples = np.random.default_rng(16).normal(scale=.01, size=(79, 3))
        samples[:, 0] = 0.
        samples[1:, 1] = 0.
        for span in (5, 20, 60):
            expected = [circular(x, span) for x in samples.T]
            p, (lo, hi) = resample(samples, span)
            np.testing.assert_array_equal(p, [x["p"] for x in expected])
            for k, arr in [("low_bp", lo), ("high_bp", hi)]:
                np.testing.assert_allclose(arr, [x[k] for x in expected], atol=1e-10)
            np.testing.assert_array_equal(adjust(p), holm(p))


class EvidenceChecks(unittest.TestCase):
    def test_eps_without_restated_values(self):
        r = SimpleNamespace(accession="file1", period="20240630", cik=3,
                            accepted="2024-08-03 15:06:01", filed="20240803", current=.21, year_ago=-.24)
        raw = '''{"cik": 3,"tag":"EarningsPerShareDiluted","units":{"USD/shares":[
        {"accn":"file1","form":"10-Q","val":0.21,"filed":"2024-08-03","start":"2024-04-01","end":"2024-06-30"},
        {"accn":"file1","form":"10-Q","val":-0.24,"filed":"2024-08-03","start":"2023-04-01","end":"2023-06-30"},
        {"accn":"file1","form":"10-Q","val":1,"filed":"2024-08-03","start":"2024-01-01","end":"2024-06-30"},
        {"accn":"file2","form":"10-Q","val":2,"filed":"2025-08-03","start":"2024-04-01","end":"2024-06-30"}]}}'''
        self.assertEqual(financial(raw, r)["value_ok"], 1)
        self.assertEqual(financial(raw.replace("0.21", "0.29"), r)["value_ok"], 0)

    def test_disclosure_threshold_rounding(self):
        r = SimpleNamespace(ticker="ABC", cik=34, date="2024-02-06", usd=100000)
        raw = b"""<ACCEPTANCE-DATETIME>20240206194510
        FILED AS OF DATE: 20240206
        <ownershipDocument><documentType>4</documentType>
        <issuer><issuerCik>000034</issuerCik><issuerTradingSymbol>ABC</issuerTradingSymbol></issuer>
        <reportingOwner><reportingOwnerRelationship><isOfficer>1</isOfficer>
        </reportingOwnerRelationship></reportingOwner>
        <nonDerivativeTable><nonDerivativeTransaction>
        <securityTitle><value>Common Stock</value></securityTitle>
        <transactionDate><value>2024-02-05</value></transactionDate>
        <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
        <transactionAmounts><transactionShares><value>5000</value></transactionShares>
        <transactionPricePerShare><value>19.999</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
        <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
        </nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""
        v, rounded, same, dated = form4(raw, r, rounding=True)
        self.assertTrue(same and dated and v < 100000 <= rounded)
        self.assertEqual(form4(raw, r)["value_ok"], 0)
        for suffix in [b"-05:00", b"+04:00", b"Z"]:
            tag = b"2024-02-05"
            self.assertEqual(form4(raw.replace(tag, tag+suffix), r), form4(raw, r))
        with self.assertRaises(ValueError):
            form4(raw.replace(b"2024-02-05", b"2024-02-05T05:30"), r)

    def test_unmatched_and_negative_605(self):
        dates = pd.date_range("2023-04-04", periods=2)
        daily = pd.DataFrame({"A/base": [.1, -.02]}, index=dates)
        legs = pd.DataFrame(dict(rule="A", date=dates.repeat(2), Symbol=["A", "A", "B", "B"],
                OrderSize=[1000, 1000, 5000, 5000], model_half_bp=2., usd=[2000, 2200, 9000, 8050]))
        ref = pd.DataFrame([dict(Symbol="A", type="market", OrderSize=1000, effective_bp=-.5)])
        ref = ref.set_index(["Symbol", "OrderSize", "type"])
        fills = pd.DataFrame(dict(date=dates, rule="A", commission=[1., 2.]))
        out = update_spread(legs, ref, fills, daily).iloc[0]
        self.assertEqual(out.effective_matches, 2)
        self.assertAlmostEqual(out.difference_usd, -.84)
        self.assertAlmostEqual(out.replaced_pct, 100*((1.1+.84/30000)*.98-1))
        self.assertAlmostEqual(out.also_waive_commission_pct,
                               100*((1.1+1.84/30000)*(.98+2/33000)-1))

    def test_605_buckets(self):
        sizes = np.array([1, 99, 100, 499, 500, 1999, 2000, 4999, 5000, 9999, 10000])
        np.testing.assert_array_equal(bucket(sizes), [0, 0, 21, 21, 22, 22, 23, 23, 24, 24, 0])

    def test_match_has_no_price_input(self):
        def row(symbol, cik, trade):
            return SimpleNamespace(symbol=symbol, known=cik, liquidity=trade, sic=3202)
        stock = row("Y", 7, 100)
        cohort = [row("X", 12, 100), row("C", 7, 101), row("F", 3, 110), row("A", 9, 110)]
        self.assertEqual(closest(stock, cohort, {"X", "Y"}).symbol, "A")
        self.assertIsNone(closest(stock, [row("D", 1, 200.01), row("B", 2, 49.9)], set()))
        dates = pd.date_range("2023-01-03", periods=40)
        day = pd.DataFrame(dict(date=dates[:24], move=2.))
        day.loc[len(day)] = [dates[0], 4.]
        n, center, low, high = estimate(day, "move", dates)
        self.assertEqual(n, 24)
        self.assertAlmostEqual(center, 2+1/24)
        self.assertLessEqual(low, center)
        self.assertGreaterEqual(high, center)

    def test_daily_ratios_and_missing_predecessor(self):
        dates = pd.Series(["2025-01-02", "2025-01-03", "2025-01-07"])
        data = pd.DataFrame(dict(zip(DAILY_COLUMNS, [dates, [100, 98, 97], [102, 106, 101],
                [99, 95, 94], [100, 100, 100], [98, 100, 100], [1, 1, 1]], strict=True)))
        d, n = compact_daily(data.copy(), "AAA")
        self.assertEqual(len(d), n)
        self.assertAlmostEqual(d.gap_day.iat[1], -.02)
        self.assertAlmostEqual(d.gap_adj.iat[1], 0.)
        self.assertTrue(np.isnan(d.gap_adj.iat[2]))
        dup = pd.concat([data, data.iloc[:1]])
        d, _ = compact_daily(dup, "AAA")
        self.assertEqual(len(d), 2)
        self.assertTrue(d.gap_day.isna().all())

    def test_independent_signal_gaps(self):
        frame = pd.DataFrame(.01, index=FULL, columns=UNIVERSE)
        frame.loc[FULL[0], "IWM"] = np.nan
        frame.loc[FULL[1], "IYT"] = np.nan
        frame.loc[FULL[1], "XLF"] = .04
        frame.loc[FULL[2], "SPY"] = -.01
        choice, valid = hourly_breadth(frame, "IYT")
        self.assertEqual(choice["B.12"][FULL[1]], "XLF")
        self.assertNotIn(FULL[1], choice["B.fit"])
        self.assertNotIn(FULL[2], choice["B.39"])
        self.assertFalse(valid.iloc[0])
        self.assertTrue(valid.iloc[1])
        self.assertEqual(pairs(choice["B.3"], choice["B.12"], FULL[:3])["same_picks"], 0)

    def test_trf_print_ties_and_footer(self):
        stamps = [("09:46:05", 102.), ("09:46:05", 100.), ("09:46:12", 99.),
                  ("09:47:01", 101.), ("15:56:03", 103.), ("16:00:00", 200.)]
        body = b"".join(f"N|ETF|20230103|{s}|S|20|{p}||\r\n".encode() for s, p in stamps)
        def src(count):
            f = io.BytesIO()
            with ZipFile(f, "w") as a:
                a.writestr("trf.txt", HEADER+b"\r\n"+body+str(count).encode()+b"\r\n")
            return f
        orders = pd.DataFrame([dict(date=pd.Timestamp("2023-01-03"), symbol="ETF", entry_min=16,
                                    exit_min=386)])
        with self.assertRaises(ValueError):
            scan(src(0), orders)
        data, stats = scan(src(len(stamps)), orders)
        self.assertEqual(stats["prints"], 5)
        tape = data[("ETF", "20230103")]
        self.assertEqual(first(tape, START+16*60), (101., 5, 40., 60.))
        self.assertEqual(first(tape, START+16*60+10), (99., 2, 20., 40.))
        self.assertTrue(np.isnan(first({CLOSE: [(5., 100)]}, CLOSE-1)[0]))


if __name__ == "__main__":
    unittest.main()
