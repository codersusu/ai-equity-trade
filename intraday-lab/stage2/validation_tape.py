"""Ex-post independent check of validation tails and unavailable exits.

Analyze *all* 36 validation months. Also check each unpriced development
exit (one additional month). Do not alter the frozen decisions, holdings,
outage labels, or the profit series under any circumstances. Local compact
caches contain derived discrepancies but no verbatim time and sales.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import time

import numpy as np
import pandas as pd

from finra_check import START, first, scan, request
from inputs import CACHE, HOME, sha
from ledger import costs, ETF_CLASS, PrintPair
from scoring import OUT, publish

FOLDER = CACHE/"validation_trf"
PIN = HOME/"validation_print_inputs.csv"
KEYS = ["window", "date", "rule", "symbol"]


def reference():
    samples = []
    for group in ("develop", "validate"):
        f = pd.read_parquet(CACHE/"runs"/"validate"/f"{group}_ledger.parquet")
        if group == "develop":
            f = f[f.outage == 1]
        samples.append(f.assign(window=group))
    data = pd.concat(samples, ignore_index=True)
    assert not data.duplicated(KEYS).any()
    assert data.loc[data.outage == 1, "exit_min"].eq(390).all()
    # Both original fill timestamps are used for priced round-trips. Where
    # the exit was imputed, check the *scheduled* minute for outside evidence.
    data["clock"] = np.where(data.outage == 1, data.exit_plan, data.exit_min)
    assert (data.clock < 390).all()
    return data


def evaluate(tape, frame):
    rows = []
    for r in frame.itertuples():
        prints = tape.get((r.symbol, r.date.strftime("%Y%m%d")), {})
        v, entry_wait, a12, a60 = first(prints, START+60*r.entry_min)
        w, exit_wait, b12, b60 = first(prints, START+60*r.clock)
        gross = (w/v-1)*10000
        other = exit_only = np.nan
        if np.isfinite(w):
            category = ETF_CLASS.get(r.symbol, "stock")
            settle = PrintPair(r.notional/r.qty, a60, w, b60, r.clock)
            debit, credit, _ = costs(r.qty, settle, "base", category)
            exit_only = credit-debit
            if np.isfinite(v):
                pair = PrintPair(v, a60, w, b60, r.clock)
                debit, credit, _ = costs(r.qty, pair, "base", category)
                other = credit-debit
        rows.append(dict(window=r.window, date=r.date, symbol=r.symbol, rule=r.rule,
                         exit_checked=r.clock, entry_lag=entry_wait, exit_lag=exit_wait,
                         enough12=int(min(a12, b12) >= r.qty), enough60=int(min(a60, b60) >= r.qty),
                         exit_qty_met=int(b60 >= r.qty), gross_delta_bp=gross-r.gross_bp,
                         replaced_usd=other, exit_only_usd=exit_only))
    return pd.DataFrame(rows)


def match_month(month, frame, download, resume):
    path = FOLDER/f"{month}.parquet"
    mark = FOLDER/f"{month}.csv"
    code = sha(Path(__file__))+sha(HOME/"finra_check.py")+sha(HOME/"ledger.py")
    panel = hashlib.sha256(frame.to_csv(index=False, float_format="%.16g").encode()).hexdigest()
    if resume and mark.exists():
        r = pd.read_csv(mark).iloc[0]
        if r.code == code and r.panel == panel and path.exists() and sha(path) == r.cache:
            return month
    start = time.monotonic()
    source, pin = request(month, download, PIN)
    tape, counts = scan(source, frame.assign(exit_min=frame.clock))
    details = evaluate(tape, frame)
    details.to_parquet(path, compression="zstd", index=False)
    pd.DataFrame([{**pin, **counts, "panel": panel, "code": code, "cache": sha(path)}]
                 ).to_csv(mark, index=False)
    print(month, counts, round(time.monotonic()-start, 1), flush=True)
    return month


def collect(out, download, workers, resume):
    base = reference()
    monthly = dict(tuple(base.groupby(base.date.dt.strftime("%Y-%m"))))
    assert len(monthly) == 37
    FOLDER.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(workers) as pool:
        jobs = [pool.submit(match_month, m, f, download, resume) for m, f in monthly.items()]
        assert [j.result() for j in jobs] == list(monthly)
    meta = pd.concat([pd.read_csv(FOLDER/f"{m}.csv") for m in monthly], ignore_index=True)
    pin = meta.iloc[:, :8]
    if PIN.exists():
        pd.testing.assert_frame_equal(pin, pd.read_csv(PIN))
    else:
        publish(pin, CACHE/PIN.name)
    detail = pd.concat([pd.read_parquet(FOLDER/f"{m}.parquet") for m in monthly], ignore_index=True)
    tab = base[KEYS+["pnl", "gross_bp", "outage", "contribution"]].merge(
        detail, on=KEYS, how="outer", validate="1:1", indicator=True)
    assert tab._merge.eq("both").all()
    tab = tab.drop(columns="_merge")
    report = []
    for (sample, rule), t in tab.groupby(["window", "rule"]):
        sets = {"all": t, "unpriced": t[t.outage.eq(1)]}
        if sample == "validate":
            sets.update(best5=t.nlargest(5, "contribution"), worst5=t.nsmallest(5, "contribution"))
        for subset, x in sets.items():
            if x.empty:
                continue
            seen = x[x.exit_lag.notna()]
            pair = x[x.gross_delta_bp.notna()]
            report.append(dict(
                window=sample, rule=rule, subset=subset, trips=len(x), exits=len(seen), paired=len(pair),
                qty60_both=x.enough60.sum(), qty60_exit=x.exit_qty_met.sum(),
                base_usd=x.pnl.sum(), matched_base_usd=pair.pnl.sum(min_count=1),
                alternative_usd=pair.replaced_usd.sum(min_count=1),
                replaced_exit_delta_usd=(seen.exit_only_usd-seen.pnl).sum(min_count=1),
                median_abs_bp=pair.gross_delta_bp.abs().median(),
                p90_abs_bp=pair.gross_delta_bp.abs().quantile(.9)))
    publish(pd.DataFrame(report), out/"validation_tape.csv")
    publish(tab, out/"validation_tape_trips.csv.gz")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2])
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    collect(**vars(cli.parse_args()))
