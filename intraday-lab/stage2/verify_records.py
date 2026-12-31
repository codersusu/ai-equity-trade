"""Reconcile date and trading-range diagnostics with earlier locked ledgers.

Independent of the strategy code and extraction caches. This checks published
facts and attribution; it is not a second manual reading of every document.
"""
import argparse
from collections import defaultdict, Counter
import csv
from datetime import date
import gzip
from math import fsum, isclose
from pathlib import Path
import re

import exchange_calendars as xc

BASE = Path(__file__).resolve().parent


def rows(p):
    reader = gzip.open if p.suffix == ".gz" else open
    with reader(p, "rt", encoding="utf-8") as src:
        return list(csv.DictReader(src))


def close(a, b):
    assert isclose(float(a), float(b), abs_tol=1.e-6, rel_tol=1.e-10), (a, b)


def nyse_calendar():
    cal = xc.get_calendar("XNYS", start="2014-12-01", end="2026-12-31")
    days = cal.sessions.strftime("%Y-%m-%d")
    return dict(zip(days[1:], days[:-1], strict=True))


def stratification(facts, labels):
    ordered = sorted(facts, key=lambda a: (facts[a]["detail_et"], a))
    different, same = [], []
    for a in ordered:
        f = facts[a]
        delay = (date.fromisoformat(f["detail_et"][:10])-date.fromisoformat(f["report_date"])).days
        assert delay == int(f["lag_days"]) and "2.02" in f["items"].split("|")
        (different if delay else same).append(a)
    assert (len(different), len(same)) == (148, 1933)
    sample = different+[same[int((i+.5)*1933/148)] for i in range(148)]
    assert len(sample) == len(set(sample)) == 296 and set(sample) == labels.keys()
    for i, a in enumerate(sample, 1):
        assert str(i) == facts[a]["review_id"] == labels[a]["review_id"]
    assert all(facts[a]["review_id"] == "0" for a in facts.keys()-labels.keys())


def audit_accepted(folder):
    facts = {r["accession"]: r for r in rows(BASE/"accepted_facts.csv.gz")}
    labels = {r["accession"]: r for r in rows(BASE/"accepted_labels.csv")}
    stratification(facts, labels)
    docs = rows(BASE/"accepted_documents.csv.gz")
    assert len(docs) == 592 and len({(d["review_id"], d["label"]) for d in docs}) == 592
    for d in docs:
        lab = labels[d["accession"]]
        assert d["review_id"] == lab["review_id"]
        col = {"form": "body_date", "attachment": "exhibit_date"}[d["label"]]
        if d["state"] == "present":
            assert int(d["bytes"]) > 0 and re.fullmatch("[0-9a-f]{64}", d["sha256"])
            assert "/"+d["accession"].replace("-", "")+"/" in d["url"]
        else:
            assert not lab[col] and not d["sha256"] and d["bytes"] == "0"
    prev = nyse_calendar()
    def key(r):
        return r["window"], r["rule"], r["date"], r["symbol"], r["accession"]
    locked = {}
    for batch in ("primary", "summer", "later"):
        for r in rows(folder/f"release_{batch}.csv.gz"):
            assert key(r) not in locked
            locked[key(r)] = r
    executions = rows(folder/"accepted_trades.csv.gz")
    assert len(executions) == len(locked) == 2173
    unique, money = {}, defaultdict(list)
    for r in executions:
        orig = locked.pop(key(r))
        a = r["accession"]
        f = facts[a]
        close(r["pnl"], orig["pnl"])
        assert r["prior_date"] == prev[r["date"]]
        for col in ("cik", "accession", "detail_et"):
            assert r[col] == orig[col] == f[col]
        assert r["items"] == f["items"] and r["report_date"] == f["report_date"]
        other = set(f["items"].split("|"))-{"2.02", "9.01"}
        tag = "other_items" if other else "results_only"
        day = f["detail_et"][:10]
        when = "after" if f["report_date"] > day else "before" if f["report_date"] < day else "same"
        assert tag == r["item_scope"] and when == r["report_relation"]
        groups = [("all", "all"), ("report", when), ("combination", when+"_"+tag)]
        if a in labels:
            b, e = labels[a]["body_date"], labels[a]["exhibit_date"]
            if b and e and b != e:
                signal, seen, mark = "conflict", "", "conflict"
            elif not b and not e:
                signal, seen, mark = "unknown", "", "unknown"
            else:
                seen = b or e
                signal = ("before_prior" if seen < r["prior_date"]
                          else "after_trade" if seen > r["date"] else "possible")
                mark = "both" if b and e else "body" if b else "exhibit"
            scope = "date_control" if when == "same" else "report_differs"
            assert (r["day_check"], r["published_day"], r["evidence"], r["stratum"]) == (signal, seen, mark, scope)
            assert unique.setdefault(a, (scope, when, tag, mark, signal)) == (scope, when, tag, mark, signal)
            groups.extend([(scope, "all"), (scope, signal)])
        else:
            assert r["day_check"] == "unsampled" and not r["published_day"]
        for family, group in groups:
            money[(r["window"], r["rule"], family, group)].append(orig)
    assert not locked and len(unique) == 296
    observed = rows(folder/"accepted_review.csv")
    assert Counter(unique.values()) == {
        tuple(r[col] for col in ["stratum", "report_relation", "item_scope", "evidence", "day_check"]):
        int(r["filings"]) for r in observed}
    summary = rows(folder/"accepted_summary.csv")
    assert len(summary) == 9*22
    for r in summary:
        k = tuple(r[col] for col in ["window", "rule", "family", "subset"])
        values = money.pop(k, [])
        daily = defaultdict(float)
        for v in values:
            daily[v["date"]] += float(v["pnl"])
        assert len(values) == int(r["filings"]) and len(daily) == int(r["dates"])
        close(fsum(daily.values()), r["pnl_usd"])
        if values:
            best = max(daily.values())
            close(daily[r["largest_day"]], best)
            close(best, r["largest_usd"])
            close(fsum(daily.values())-best, r["ex_day_usd"])
        else:
            assert not r["largest_day"] and not r["largest_usd"] and not r["ex_day_usd"]
    assert not money
    print("SEC report days, deterministic sample, trade dates and original dollar amounts checked")


def audit_tse(folder):
    sheets = {r["day"]: r for r in rows(BASE/"tse_sources.csv")}
    assert len(sheets) == 87 and sum(int(r["requested"]) for r in sheets.values()) == 709
    for d, meta in sheets.items():
        assert meta["url"].endswith("stq_"+d+".pdf") and meta["url"].startswith("https://www.jpx.co.jp/")
        assert int(meta["bytes"]) > 0 and re.fullmatch("[a-f0-9]{64}", meta["sha256"])
        assert int(meta["found"]) <= int(meta["requested"])
    def group(r):
        return tuple(r[c] for c in ["source", "window", "rule", "scenario"])
    def key(r):
        return group(r)+tuple(r[c] for c in ["date", "symbol", "rank"])
    original = {}
    for source in ("tokyo", "direct_jp"):
        for r in rows(folder/f"{source}_orders.csv.gz"):
            if r["scenario"] in ("base", "joint"):
                r["source"] = source
                assert key(r) not in original
                original[key(r)] = r
    marked = {key(r): r for r in rows(folder/"tse_marks.csv")}
    panel = rows(BASE/"tse_relations.csv.gz")
    assert len(panel) == len(original) == 1510
    results, dayfacts = defaultdict(list), {}
    for r in panel:
        raw = original.pop(key(r))
        for col in ["gap_kept", "entry_in", "exit_in"]:
            assert r[col] in ("", "0", "1")
        if not int(raw["filled"]):
            assert not r["entry_in"] and not r["exit_in"]
        d = r["date"].replace("-", "")
        assert d in sheets and 0 <= int(r["page"]) <= 210
        same = group(r)[:3]+tuple(r[c] for c in ["symbol", "date", "rank"])
        obs = tuple(r[c] for c in ("open_bp", "anchor_bp", "gap_kept", "page", "prior_page"))
        assert dayfacts.setdefault(same, obs) == obs
        if raw["unresolved"] == "1":
            m = marked.pop(key(r))
            close(m["pnl"], raw["pnl"])
            assert raw["exit_mark"] == m["exit_mark"] and m["filled"] == raw["filled"]
            assert r["entry_in"] == m["entry_in"] and r["exit_in"] == m["exit_in"]
        results[group(r)].append((r, raw))
    assert not original and not marked and len(dayfacts) == 755
    for s in rows(folder/"tse_summary.csv"):
        items = results.pop(group(s))
        assert len(items) == int(s["plans"])
        for f in ["open", "anchor"]:
            errors = [abs(float(r[f+"_bp"])) for r, _ in items if r[f+"_bp"]]
            assert len(errors) == int(s[f+"_known"]) and sum(e > 10 for e in errors) == int(s[f+"_10bp"])
        for field in ("page", "prior_page"):
            assert sum(int(r[field]) > 0 for r, _ in items) == int(s[field+"s"])
        assert sum(bool(r["gap_kept"]) for r, _ in items) == int(s["gaps"])
        assert sum(r["gap_kept"] == "0" for r, _ in items) == int(s["gap_lost"])
        daily, miss, flags = defaultdict(float), [], defaultdict(list)
        for r, raw in items:
            if not int(raw["filled"]):
                continue
            flags["entry"].append(r["entry_in"])
            if int(raw["unresolved"]):
                miss.append(float(raw["pnl"]))
                flags["mark"].append(r["exit_in"])
            else:
                daily[raw["date"]] += float(raw["pnl"])
                flags["exit"].append(r["exit_in"])
        for f in ["entry", "exit", "mark"]:
            assert flags[f].count("0") == int(s[f+"_out"])
            assert sum(bool(x) for x in flags[f]) == int(s[f+"_seen"])
        assert len(flags["entry"]) == int(s["trades"]) and len(miss) == int(s["unresolved"])
        close(fsum(miss), s["marked_yen"])
        close(fsum(daily.values()), s["confirmed_yen"])
        close(fsum(daily.values())+fsum(miss), s["pnl"])
        top = max(daily.values(), default=0.)
        close(top, s["best_day_yen"])
        close(fsum(daily.values())-top, s["ex_day_yen"])
    assert not results
    print("Tokyo price categories and yen amounts reconciled against 1510 order records")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=BASE/"results")
    cli.add_argument("--only", choices=["tse", "accepted"])
    args = cli.parse_args()
    if args.only != "tse":
        audit_accepted(args.out/"test")
    if args.only != "accepted":
        audit_tse(args.out/"test")
