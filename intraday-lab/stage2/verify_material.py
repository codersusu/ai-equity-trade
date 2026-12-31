"""Recheck index pages and recipient selection without price or simulator imports."""
import argparse
from datetime import datetime
import json
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read
from verify_stage import adjust, resample

KEY = ["date", "symbol"]
DOC = ["cik", "accession"]
POOL = ("original", "thin", "union")
RULE = ("C.public", "X.sec", "N.break")


def decisions(t, rows):
    meta = json.loads((HOME/"material_meta.json").read_text())
    assert len(meta["sha256"]) == len(meta["filings_uncompressed_sha256"]) == 64
    assert meta["first"] <= t.previous.min() and meta["last"] >= t.date.max()
    files, pages = [read(HOME/f"material_{s}.csv.gz") for s in ("files", "index")]
    assert len(files) == len(pages) == len(rows[DOC].drop_duplicates())
    docs = files.merge(pages, on=DOC, how="inner", validate="1:1")
    assert len(docs) == len(files)
    # Use document dates and ticker-day pairs from the public index, not
    # the simulator's assigned categories. Recheck the second boundary.
    lookup = {}
    for d in docs.itertuples():
        base = f"https://www.sec.gov/Archives/edgar/data/{d.cik}/{d.accession.replace('-', '')}/{d.accession}-index.htm"
        assert d.url in (base, base+"l")
        assert {"2.02", "7.01", "8.01"}.intersection(d.items.split("|"))
        lookup.setdefault((d.cik, d.filed), []).append(d)
    confirmed = {}
    for r in t.itertuples():
        cases = []
        if r.previous_full:
            for day in (r.previous, r.date):
                cases.extend(lookup.get((r.cik, day), []))
        if not any("2.02" not in f.items.split("|") for f in cases):
            cases = []
        yes, veto, verified = [], 0, 0
        for f in cases:
            ident = (r.date, r.cik, f.accession)
            compete = "2.02" not in f.items.split("|")
            clear = bool(f.exact_id and f.issuer_present and
                         pd.notna(f.detail_et) and f.items == f.index_items)
            if pd.notna(f.detail_et):
                stamp = datetime.fromisoformat(f.detail_et)
                overnight = (datetime.fromisoformat(r.previous+" 16:00:00") <= stamp <=
                             datetime.fromisoformat(r.date+" 09:15:00"))
            else:
                overnight = False
            if compete and overnight:
                yes.append((f.detail_et, f.accession))
            veto += int(not compete and overnight)
            verified += int(clear)
            confirmed[ident] = [compete, clear, overnight, overnight and not compete, overnight and compete]
        assert (r.documents, r.checked, r.earnings, r.other) == (len(cases), verified, veto, len(yes))
        if not r.previous_full:
            expect = "short_prior"
        elif not cases:
            expect = "no_eligible_form"
        elif verified != len(cases):
            expect = "unverified"
        elif veto or pd.notna(r.results):
            expect = "earnings"
        elif not yes:
            expect = "outside_clock"
        else:
            expect = "qualifies"
        assert r.status == expect
        if expect == "qualifies":
            assert r.accession == min(yes)[1]
        else:
            assert pd.isna(r.accession)
    assert len(rows) == len(confirmed)
    for x in rows.itertuples():
        assert [x.potential, x.confirmed, x.overnight, x.veto, x.match] == confirmed.pop(
            (x.date, x.cik, x.accession))
    assert not confirmed


def book(pair, design, trades, series, grid, years):
    name, pool = pair
    g = design
    if name == "N.break":
        g = g[g.results.notna()]
    elif name == "C.public":
        g = g[g.status.eq("qualifies")]
    if pool != "union":
        g = g[g.band.eq("low" if pool == "thin" else "regular")]
    g = g.sort_values(["date", "position"])
    selected = g[g.groupby("date").cumcount().lt(3)].set_index(KEY).sort_index()
    actual = trades.set_index(KEY).sort_index()
    assert len(selected) == len(actual)
    assert grid.signals.eq(len(selected)).all() and grid.days.eq(len(series)).all()
    assert grid.trades.add(grid.missed).eq(len(selected)).all()
    assert grid.room.eq(selected.room.sum()).all()
    if len(actual):
        assert selected.index.equals(actual.index)
        for k in ("cik", "status", "position"):
            assert selected[k].equals(actual[k])
        if name != "X.sec":
            event = "results" if name == "N.break" else "accession"
            assert actual.event.eq(selected[event]).all()
    path = series[f"{name}/{pool}/base"]
    pnl = trades.groupby("date").pnl.sum().reindex(series.index, fill_value=0)
    start = 30000.+pnl.cumsum().shift(1, fill_value=0.)
    agree(path, pnl/start, 1e-10)
    r = grid.loc["base"]
    ok = trades[trades.qty.gt(0)]
    assert r.trades == len(ok) and r.issuers == ok.cik.nunique() and r.active == ok.date.nunique()
    assert r.unresolved == ok.outage.sum()
    agree([ok.gross.sum(), ok.costs.sum(), ok.pnl.sum()], [r.gross_usd, r.costs_usd, r.net_usd])
    if len(ok):
        net = (ok.pnl/start.loc[ok.date].to_numpy()).groupby(ok.cik).sum()
        assert r.lead_cik == (net.idxmax() if net.max() > 0 else 0)
    no_lead = ok[ok.cik.ne(r.lead_cik)].groupby("date").pnl.sum()
    agree(((1+no_lead.reindex(series.index, fill_value=0)/start).prod()-1)*100, r.ex_cik_pct)
    for case, row in grid.iterrows():
        returns = series[f"{name}/{pool}/{case}"]
        assert returns.notna().all()
        wealth = np.r_[1., np.cumprod(1.+returns.to_numpy())]
        factor = 100. if case == "10k" else 300.
        removed = np.prod(1+np.sort(returns.to_numpy())[:-5])-1
        agree([100*(wealth[-1]-1), 100*removed, 100*(wealth/np.maximum.accumulate(wealth)-1).min(),
               row.net_usd/factor, row.net_usd],
              [row.total_pct, row.ex_five_pct, row.max_dd_pct, row.total_pct, row.gross_usd-row.costs_usd])
    assert set(years.year) == set(series.index.str[:4].astype(int))
    for k in years.itertuples():
        sub = path[path.index.str[:4] == str(k.year)]
        executed = ok[ok.date.str[:4].eq(str(k.year))]
        assert (k.trades, k.active, k.days) == (len(executed), executed.date.nunique(), len(sub))
        agree([k.total_pct, k.net_usd], [100*((1+sub).prod()-1), executed.pnl.sum()])


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    home = root/"test"
    t, observations, daily, rates, annual, trades, inference, split = [
        read(home/("material_"+f)) for f in ("eligibility.csv.gz", "decisions.csv.gz", "daily.csv.gz",
             "summary.csv", "years.csv", "orders.csv.gz", "inference.csv", "attribution.csv")]
    assert not t.duplicated(KEY).any() and not t.duplicated(["date", "cik"]).any()
    assert (t.cik > 0).all() and (t.sic > 0).all() and len(t) == 33327
    assert not trades.duplicated(["rule", "pool", *KEY]).any()
    assert trades.qty.ge(0).all() and trades.qty.gt(0).equals(trades.reason.eq("filled"))
    agree(trades.gross-trades.costs, trades.pnl)
    known = read(home/"capacity_candidates.csv.gz")
    cols = ["window", *KEY, "band", "position", "room"]
    a = known.loc[known.rule.eq("X.sec") & known.band.ne("unknown"), cols]
    assert len(a) == len(t) == len(t.merge(a, on=cols, how="inner", validate="1:1"))
    decisions(t, observations)
    assert len(rates) == 306 and not rates.duplicated(["window", "pool", "rule", "scenario"]).any()
    assert len(inference) == 18 and len(annual) == 17*9 and len(split) == 12
    assert len(daily) == 3703 and daily.date.is_unique
    primary = read(home/"capacity_daily.csv.gz").set_index("date")
    rerank = read(home/"rerank_daily.csv.gz").set_index("date")
    recent = read(home/"resolution_daily.csv.gz").set_index("date")
    for w in ["earlier", "develop", "validate", "test", "summer", "later"]:
        x = t[t.window.eq(w)]
        data = daily[daily.window.eq(w)].set_index("date")
        compare = {}
        for p in POOL:
            target = data[f"C.public/{p}/base"]
            compare[f"C.public/{p}"] = target
            for name in RULE:
                def part(frame):
                    return frame[frame.window.eq(w) & frame.rule.eq(name) & frame.pool.eq(p)]
                schedules = part(trades)
                score = part(rates).set_index("scenario")
                assert len(score) == (5 if w in ("summer", "later") else 6)
                book((name, p), x, schedules, data, score, part(annual))
                if name != "C.public":
                    k = f"{name}/{p}/base"
                    actual = data[k]
                    if p == "original":
                        old = primary[k]
                    elif w in ("summer", "later"):
                        old = recent[f"5/5/{k}"]
                    else:
                        old = rerank[k]
                    agree(actual, old.loc[actual.index], 1e-12)
                    compare[f"C.public/{p}/minus_{name}"] = target-actual
                if name == "X.sec" and p == "thin":
                    for entry in split[split.window.eq(w)].itertuples():
                        hit = schedules.status.eq("qualifies")
                        y = schedules[hit if entry.group == "qualifies" else ~hit]
                        assert len(y) == entry.selected and y.qty.gt(0).sum() == entry.trades
                        agree(y.pnl.sum(), entry.net_usd)
        if w in ("earlier", "test"):
            z = inference[inference.window.eq(w)].set_index("rule")
            assert set(z.index) == set(compare) and z.index.is_unique
            arr = pd.DataFrame(compare)[z.index].to_numpy()
            agree(z.daily_bp, arr.mean(axis=0)*1e4)
            for block, label in ((20, "p"), (5, "p5"), (60, "p60")):
                pvalue, interval = resample(arr, block)
                agree(z[label], pvalue)
                agree(z[label+"_holm"], adjust(pvalue))
                if block == 20:
                    agree(interval.T, z[["low_bp", "high_bp"]])
    print("Other releases verified for", len(t), "candidates and", len(rates), "return series")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
