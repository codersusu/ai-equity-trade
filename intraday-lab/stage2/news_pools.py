"""Post-selection diagnostic: re-rank inside issuer and turnover strata.

Four fixed clocks × four alternative historical rosters. Rebuild the five
original matching controls before scoring any supplementary book. No name
or signal passes from this exercise into the registered account selection.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import earlier
from account import settle
from inputs import CACHE
from issuers import Identity, links_from_files, old_pool, reports_from_files
from ledger import CAL, CASES, WINDOWS, Observation, PrintPair, replay_days
from market import sessions
from panels import decisions, read_panel
from pools import FUNDS
from scoring import OUT, evaluate, infer, publish
from stock_rules import group_code

NAMES = ("N.up", "N.down", "N.break", "X.sec")
POOLS = ("member", "outside", "thin", "union")
CHECK = {(n, "original"): n for n in NAMES} | {("X.sec", "outside"): "X.ex"}
SEGMENTS = {"earlier": ("2012-01-01", "2014-12-31"),
            **{w: WINDOWS[w] for w in ["develop", "validate", "test"]}}
SIGNALS = "i symbol o0 c14 cap15 gap rv breakout rich liquidity cik sic sp accession".split()
PRINTS = "o16 v16 x385 v385 t385 o20 v20 x387 v387 t387".split()
KEYS = ["date", "symbol"]


def rank(table):
    """Yield every planned order and candidate counts without execution fields."""
    grid = table[SIGNALS]
    observed = grid.liquidity.notna() & grid.rich & grid.sic.gt(0) & grid.cik.gt(0)
    original = observed & grid.liquidity.ge(20e6)
    listings = {"original": original, "member": original & grid.sp,
                "outside": original & ~grid.sp, "thin": observed & ~original, "union": observed}
    volume = grid.rv.ge(2)
    news = volume & grid.accession.notna()
    up = news & grid.c14.gt(grid.o0)
    signals = {
        "N.up": up & grid.gap.between(.02, .20),
        "N.down": up & grid.gap.between(-.20, -.02),
        "N.break": news & grid.breakout,
        "X.sec": volume & grid.breakout}
    for name in NAMES:
        baseline = None
        for pool, gate in listings.items():
            items = grid[gate & signals[name]]
            ordered = items.sort_values(["i", "rv", "symbol"], ascending=[True, False, True])
            best = ordered.groupby("i", sort=False).head(3).copy()
            if pool == "original":
                baseline = best.index
            best["also_original"] = best.index.isin(baseline)
            if pool in ("member", "outside"):
                # Every old pick in a subset is still in its subset top 3.
                assert set(baseline[gate.loc[baseline]]).issubset(best.index)
            if pool == "thin":
                assert not best.also_original.any()
            if pool == "union":
                assert (best.also_original == best.liquidity.ge(20e6)).all()
            counts = dict(rule=name, pool=pool, eligible=int(gate.sum()), candidates=len(items),
                          orders=len(best), also_original=int(best.also_original.sum()),
                          active=int(best.i.nunique()), issuers=int(best.cik.nunique()))
            yield (name, pool), best, counts


def attach(choice, marks, name):
    """Preserve first choice even if a print is missing. Do not rank again."""
    t = choice.join(marks, how="left", validate="1:1")
    for x in t.itertuples():
        event = x.accession if name.startswith("N.") else ""
        p = earlier.Order(x.i, x.symbol, 15, 16, 385, x.c14, int(x.cap15), x.rv,
                          group_code(x.sic), event, x.liquidity)
        base = PrintPair(x.o16, x.v16, x.x385, x.v385, x.t385)
        late = PrintPair(x.o20, x.v20, x.x387, x.v387, x.t387)
        yield Observation(p, base, late)


def grids(old):
    """Historical morning features and a separate, never ranked, execution table."""
    if old:
        end = "2014-12-31"
        cal = sessions("2011-12-01", end)
        identity = Identity(earlier.links(end), earlier.filings(end))
    else:
        end = WINDOWS["test"][1]
        cal = CAL
        identity = Identity(links_from_files(end), reports_from_files(end))
    dates = cal.dates
    ordinary = dates.to_numpy("datetime64[D]").astype("i8")
    events = earlier.announcements(cal)
    history = earlier.members(dates)
    names = pd.Index(sorted((set(identity.symbols) | set(history.columns) | set(old_pool()))-set(FUNDS)))
    months = dates.to_period("M").astype(str)
    memory = [earlier.read(cal, months[0], "daily")]
    for month in months.unique()[1:]:
        ids = np.flatnonzero((months == month) & cal.full)
        memory = memory[-2:]+[earlier.read(cal, month, "daily")]
        past = pd.concat(memory, ignore_index=True)
        opening = earlier.read(cal, month, "opening")
        grid, a, b = earlier.morning(cal, month, ids, past, names, history, opening)
        docs = events.loc[events.i.isin(ids), ["i", "cik", "accession"]]
        mapped, sic = earlier.eligible(identity, names, ordinary[ids])
        g = grid.assign(cik=mapped[a, b], sic=sic[a, b])
        g = g.merge(docs, how="left", on=["i", "cik"], validate="m:1")
        yield cal, month, g[SIGNALS], g[PRINTS]


def build(old, on_grid=None):
    plans = {(n, p): [] for n in NAMES for p in ("original", *POOLS)}
    checks, tags = [], {}
    for cal, month, grid, marks in grids(old):
        if on_grid is not None:
            on_grid(old, cal, grid, marks)
        dates = cal.dates
        for pair, picked, stats in rank(grid):
            plans[pair].extend(attach(picked, marks, pair[0]))
            for z in picked.itertuples():
                key = (pair, dates[z.i], z.symbol)
                assert key not in tags
                tags[key] = (int(z.cik), int(z.sp), int(z.liquidity < 20e6), int(z.also_original))
            checks.append(dict(month=month, **stats))
        if month.endswith("-12"):
            print("Ranked through", month, flush=True)
    return cal, plans, pd.DataFrame(checks), tags


def settle_book(cal, w):
    lo, hi = SEGMENTS[w]
    days = cal.dates
    work = np.flatnonzero((days >= lo) & (days <= hi))
    due = {h: days.searchsorted([settle(d, h) for d in days]) for h in (True, False)}
    def cash(obs, scenario):
        return replay_days(obs, 3, scenario, days, work, due[scenario == "historical"])
    return cash


def originals(root, w):
    if w == "earlier":
        path = root/"test"
        daily = pd.read_csv(path/"earlier_daily.csv.gz", index_col="date", parse_dates=["date"],
                            float_precision="round_trip")
        daily.columns = daily.columns.str.replace("/0/", "/", regex=False)
        def read(name):
            t = pd.read_csv(path/f"earlier_{name}", keep_default_na=False, low_memory=False)
            return t[t.lag.eq(0)]
        return daily, read("trades.csv.gz"), read("missed.csv")
    path = root/("test" if w == "test" else "validate")/w
    daily = pd.read_csv(path/"daily.csv.gz", index_col="date", parse_dates=["date"], float_precision="round_trip")
    def read(name):
        return pd.read_csv(path/f"{name}.csv.gz", keep_default_na=False, low_memory=False)
    return daily, read("trades"), read("missed")


def check(source, root, w):
    cal, plans, _, _ = source
    daily, trades, misses = originals(root, w)
    cash = settle_book(cal, w)
    audit = []
    for key, name in CHECK.items():
        for case in CASES:
            book = cash(plans[key], case)
            expected = daily[f"{name}/{case}"]
            assert expected.index.equals(book.daily.index)
            np.testing.assert_allclose(expected, book.daily.ret, atol=1e-14, rtol=0., err_msg=f"{w}/{name}")
            if case == "base":
                for rows, got, fields in [(trades, book.trades, KEYS+["event", "qty"]),
                                          (misses, book.missed, KEYS+["reason"])]:
                    a = rows.loc[rows.rule.eq(name), fields].reset_index(drop=True)
                    b = got[fields].reset_index(drop=True).copy()
                    if len(b):
                        b["date"] = b.date.dt.strftime("%Y-%m-%d")
                    assert a.to_numpy().tolist() == b.to_numpy().tolist(), (w, name, fields)
                audit.append(dict(window=w, rule=name, days=len(expected), scenarios=len(CASES),
                                  filled=len(book.trades), missed=len(book.missed)))
    print("Exact control replays", w, len(audit), "books", len(CASES), "execution cases", flush=True)
    return audit


def main_audit(data, root):
    _, plans, _, _ = data
    models = {n: plans[pair] for pair, n in CHECK.items()}
    original = read_panel(CACHE/"runs/test/primary.parquet")
    comparison = {n: original[n] for n in models}
    end = WINDOWS["test"][1]
    pd.testing.assert_frame_equal(decisions(models, end), decisions(comparison, end))
    return [entry for w in ["develop", "validate", "test"] for entry in check(data, root, w)]


def label_rows(rows, pair, tags, window):
    frame = rows.assign(window=window, rule=pair[0], pool=pair[1])
    keys = [(pair, r.date, r.symbol) for r in rows.itertuples()]
    cols = ("cik", "member", "thin", "also_original")
    for j, k in enumerate(cols):
        frame[k] = [tags[z][j] for z in keys]
    return frame


def explain(before, after, y, x):
    """Mean daily arithmetic difference, no renormalization on active days."""
    a, b = [v.set_index(KEYS).contribution for v in (before, after)]
    common = a.index.intersection(b.index)
    entered, lost = b.index.difference(a.index), a.index.difference(b.index)
    k = 1e4/len(x)
    keep = (b.loc[common]-a.loc[common]).sum()*k
    add = b.loc[entered].sum()*k
    drop = -a.loc[lost].sum()*k
    change = (x-y).mean()*1e4
    np.testing.assert_allclose(keep+add+drop, change, rtol=0., atol=1e-8)
    return dict(paired=len(common), gained=len(entered), lost=len(lost), resized_bp=keep,
                new_bp=add, removed_bp=drop, difference_bp=change)


def run(root=OUT, on_grid=None):
    main = build(False, on_grid)
    checked = main_audit(main, root)
    old = build(True, on_grid)
    checked.extend(check(old, root, "earlier"))
    out = root/"test"
    publish(pd.DataFrame(checked), out/"rerank_controls.csv")
    publish(pd.concat([old[2], main[2]], ignore_index=True), out/"rerank_months.csv.gz")
    report, ledgers, failed, attribution, paths, tests = [], [], [], [], [], []
    for w in SEGMENTS:
        cal, plans, _, tags = old if w == "earlier" else main
        cash = settle_book(cal, w)
        daily, sample = {}, {}
        for n in NAMES:
            base = cash(plans[(n, "original")], "base")
            for pool in POOLS:
                pair = n, pool
                key = f"{n}/{pool}"
                labels = dict(window=w, rule=n, pool=pool)
                for case in CASES:
                    book = cash(plans[pair], case)
                    daily[f"{key}/{case}"] = book.daily.ret
                    report.append(dict(**labels, scenario=case, **evaluate(book)))
                    if case == "base":
                        fills = book.trades.drop(columns=["notional", "liquidity", "score"])
                        if len(fills):
                            ledgers.append(label_rows(fills, pair, tags, w))
                        if len(book.missed):
                            failed.append(label_rows(book.missed, pair, tags, w))
                        change = explain(base.trades, book.trades, base.daily.ret, book.daily.ret)
                        attribution.append(dict(**labels, **change))
                        sample[key] = book.daily.ret
                        sample[key+"/difference"] = book.daily.ret-base.daily.ret
        paths.append(pd.DataFrame(daily).reset_index(names="date").assign(window=w))
        if w in ("earlier", "test"):
            assert len(sample) == 32
            tests.append(infer(sample, "issuer_coverage").assign(window=w))
        print("Scored", w, len(daily), "paths", flush=True)
    publish(pd.concat(paths, ignore_index=True), out/"rerank_daily.csv.gz", precision="%.16g")
    publish(pd.DataFrame(report), out/"rerank_summary.csv", precision="%.14g")
    publish(pd.concat(ledgers, ignore_index=True), out/"rerank_trades.csv.gz", precision="%.13g")
    publish(pd.concat(failed, ignore_index=True), out/"rerank_missed.csv")
    publish(pd.DataFrame(attribution), out/"rerank_attribution.csv", precision="%.14g")
    publish(pd.concat(tests, ignore_index=True), out/"rerank_inference.csv", precision="%.14g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    run(**vars(cli.parse_args()))
