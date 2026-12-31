"""Missing exits: tape evidence and potential close-to-next-open exposure.

Report gap risk separately. A daily ratio involving a future open cannot
serve as a fill or a contemporaneous signal. No change to any cash ledger.
"""
import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from bars import MONTHLY, calendar
import daily_check
from finra_check import request, scan
from inputs import CACHE, HOME, sha
from ledger import CAL
from pools import GROUPS, all_daily
from scoring import OUT, publish
from validation_tape import evaluate, KEYS

FIELDS = ["exit_lag", "exit_qty_met", "exit_only_usd"]
USED = ["develop", "validate", "test"]


def unconfirmed(windows):
    frames = []
    for w in windows:
        path = "test" if w == "test" else "validate"
        table = pd.read_parquet(CACHE/"runs"/path/(w+"_ledger.parquet"))
        subset = table[table.outage.eq(1)].copy()
        assert subset.exit_min.eq(390).all()
        frames.append(subset.assign(window=w))
    trips = pd.concat(frames, ignore_index=True)
    trips["i"] = CAL.dates.get_indexer(trips.date)
    trips["clock"] = trips.exit_plan
    trips["month"] = trips.date.dt.strftime("%Y-%m")
    assert not trips.duplicated(KEYS).any() and trips.i.ge(0).all()
    return trips


def fund_gaps(daily, dates):
    out = {}
    for symbol, data in daily.items():
        aligned = data.reindex(dates)
        out[symbol] = ((aligned.open+aligned.dividend)/aligned.close.shift()-1.).shift(-1)
    return pd.DataFrame(out, index=dates)


def exposure(t):
    daily = all_daily()
    gaps = fund_gaps(daily, CAL.dates)
    checks = []
    for month, rows in t.groupby("month"):
        table = pd.read_parquet(MONTHLY/f"{month}-funds.parquet", columns=["symbol", "day", "minute"])
        live = table[table.symbol.isin(GROUPS["core"])]
        last = live.groupby(["day", "symbol"]).minute.max().unstack()
        last = last.reindex(index=range(len(calendar(month).dates)), columns=GROUPS["core"]).fillna(-1)
        last.index = calendar(month).dates
        ref = daily_check.window([rows.i.min()+1, min(len(CAL.dates)-1, rows.i.max()+1)])
        index = ref.set_index(["i", "symbol"]).gap_adj
        for r in rows.itertuples():
            if r.symbol in daily:
                value = gaps.at[r.date, r.symbol]
            else:
                value = index.get((r.i+1, r.symbol), np.nan)
            checks.append(dict(window=r.window, rule=r.rule, date=r.date, symbol=r.symbol,
                core_missing=int((last.loc[r.date] < r.exit_plan).sum()),
                next_session=CAL.dates[r.i+1] if r.i+1 < len(CAL.dates) else pd.NaT,
                estimated_gap_pct=value*100., gap_usd=(r.notional+r.gross)*value))
    return pd.DataFrame(checks)


def outside_test(t, download=False, resume=False):
    """The main print check excludes missing exits. Scan only those months again."""
    folder = CACHE/"exit_checks"
    folder.mkdir(exist_ok=True, parents=True)
    frames = []
    code = [sha(HOME/f) for f in ("exit_risk.py", "validation_tape.py", "finra_check.py", "ledger.py")]
    for m, g in t[t.window.eq("test")].groupby("month"):
        ref = pd.read_csv(HOME/"print_inputs.csv").set_index("file")
        fingerprint = ref.loc[f"FNYXsh{m.replace('-', '')}.zip", "sha256"]
        deps = "".join(code)+fingerprint+g.to_csv(index=False, float_format="%.16g")
        ident = hashlib.sha256(deps.encode()).hexdigest()
        path, meta = folder/(m+".parquet"), folder/(m+".sha256")
        if not (resume and path.exists() and meta.exists() and meta.read_text() == ident+sha(path)):
            file, pin = request(m, download)
            tape, counts = scan(file, g.assign(exit_min=g.clock))
            assert pin["sha256"] == fingerprint and counts["rows"] == ref.at[pin["file"], "rows"]
            data = evaluate(tape, g)[KEYS+FIELDS]
            data.to_parquet(path, index=False)
            meta.write_text(ident+sha(path))
        frames.append(pd.read_parquet(path))
        print(m, "unconfirmed", len(g), flush=True)
    return frames


def summarize(merged):
    out = []
    for (w, rule), t in merged.groupby(["window", "rule"]):
        gap = t.estimated_gap_pct
        delta = t.exit_only_usd-t.pnl
        out.append(dict(window=w, rule=rule, unconfirmed=len(t), dates=t.date.nunique(),
                    core_all_missing=t.core_missing.eq(3).sum(), other_exit=t.exit_lag.notna().sum(),
                    sufficient=t.exit_qty_met.sum(), repriced_delta_usd=delta.sum(min_count=1),
                    gap_observations=gap.notna().sum(), gap_lt_minus_2=gap.lt(-2.).sum(),
                    low_pct=gap.min(), high_pct=gap.max(), median_absolute_pct=gap.abs().dropna().median(),
                    most_negative_usd=t.gap_usd.min(), most_positive_usd=t.gap_usd.max()))
    return pd.DataFrame(out)


def run(root=OUT, download=False, resume=False):
    source = unconfirmed(USED)
    checks = exposure(source)
    early = pd.read_csv(root/"validation_tape_trips.csv.gz", parse_dates=["date"], keep_default_na=False,
                        na_values=[""])
    parts = [early.loc[early.outage.eq(1), KEYS+FIELDS], *outside_test(source, download, resume)]
    outside = pd.concat(parts, ignore_index=True)
    report = source[KEYS+["pnl", "exit_plan"]].merge(checks, on=KEYS, how="left", validate="1:1")
    report = report.merge(outside, on=KEYS, how="outer", validate="1:1", indicator=True)
    assert report._merge.eq("both").all() and len(report) == len(source)
    report = report.drop(columns="_merge").sort_values(["date", "rule", "symbol"])
    assert report.exit_lag.notna().equals(report.exit_only_usd.notna())
    publish(report, root/"test"/"unconfirmed_exits.csv", precision="%.12g")
    publish(summarize(report), root/"test"/"exit_risk.csv", precision="%.12g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    run(**vars(cli.parse_args()))
