"""After-the-fact fund inventory checks for identified index changes.

The quarterly sources are published late, sometimes well after the event.
No selection, sizing, next-day model or instructions use these changes.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from ledger import CAL
from passive_io import HOME, KEYS, SERIES, STAMP, event_spans, read_book
from scoring import OUT, publish
from stock_rules import day_records


def inventory(t):
    mapfile = pd.read_csv(HOME/"fund_links.csv", keep_default_na=False)
    span = event_spans()
    pd.testing.assert_frame_equal(mapfile[span.columns], span)
    positions = t[t.form.eq("NPORT-P")]
    rows = positions.set_index(["fund", "period", "line"], verify_integrity=True)
    by_id = positions[positions.security.ne("")].set_index(["fund", "period", "security"], verify_integrity=True)
    shares = by_id.shares.to_dict()
    prices = (by_id.usd/by_id.shares.where(by_id.shares > 0)).to_dict()
    result = []
    for r in mapfile.itertuples():
        link = rows.loc[(r.link_fund, r.link_period, r.position)]
        assert link.title == r.title and link.security and link.shares > 0
        key = link.security
        side = 1 if r.side == "add" else -1
        windows = [("primary", r.before, r.after)]
        if r.after == r.flow_date:
            windows.append(("boundary", r.after, STAMP[STAMP.get_loc(r.after)+1]))
        for clock, left, right in windows:
            pre = {k: shares.get((k, left, key), 0.) for k in SERIES}
            post = {k: shares.get((k, right, key), 0.) for k in SERIES}
            change = {k: side*(post[k]-pre[k]) for k in SERIES}
            ref = right if side == 1 else left
            px = prices.get(("IVV", ref, key), np.nan)
            has, now = pre["IVV"] > 0, post["IVV"] > 0
            transfers = change["IJH"]+change["IJR"]
            state = "added" if now and not has else ("removed" if has and not now else
                                                     "retained" if now else "absent")
            result.append(dict(source_row=r.source_row, side=r.side, symbol=r.symbol, date=r.flow_date,
                check=clock, prior=left, end=right, status=state, priced=int(np.isfinite(px) and px > 0),
                opposite_mid=int(change["IJH"] < 0), opposite_small=int(change["IJR"] < 0),
                offset=int(transfers < 0), large_usd=px*change["IVV"],
                other_usd=px*transfers, net_usd=px*(change["IVV"]+transfers)))
    return pd.DataFrame(result)


def revision(t):
    change = t[t.form.eq("NPORT-P/A")]
    old = t[t.fund.eq("IVV") & t.period.eq("2025-09-30") & t.form.eq("NPORT-P")]
    cols = ["security", "shares", "usd"]
    f = old[cols].merge(change[cols], on="security", how="outer", suffixes=("_a", "_b"),
                        indicator=True, validate="1:1")
    assert f.security.ne("").all()
    g = f[f._merge.eq("both")]
    return pd.DataFrame([dict(original=len(old), amended=len(change), shared=len(g),
           shares_changed=int(g.shares_a.ne(g.shares_b).sum()), value_changed=int(g.usd_a.ne(g.usd_b).sum()))])


def prior_liquidity(events):
    # Use 20 earlier full sessions and require 16 with >= 300 valid bars.
    # No current-day turnover, event returns or future holdings in L.
    lookup = {}
    for month, rows in events.groupby(events.date.str[:7], sort=True):
        first = CAL.dates.get_loc(rows.date.min())
        last = CAL.dates.get_loc(rows.date.max())
        a = np.flatnonzero(CAL.full[:first])[-20]
        periods = CAL.dates[a:last+1].to_period("M").unique()
        source = pd.concat([day_records(str(p)) for p in periods], ignore_index=True)
        s = source[source.symbol.isin(rows.symbol) & source.minutes.ge(300)]
        dv = s.pivot(index="i", columns="symbol", values="dollars")
        ids = np.flatnonzero(CAL.full)
        for day, symbol in rows[["date", "symbol"]].itertuples(index=False, name=None):
            left = ids[ids < CAL.dates.get_loc(day)][-20:]
            assert len(left) == 20
            daily = dv.reindex(columns=[symbol], index=left)[symbol].dropna()
            lookup[(day, symbol)] = daily.median() if len(daily) >= 16 else np.nan
    return lookup


def summary(data):
    rows = []
    for period in ["develop", "validate", "test", "all"]:
        pool = data if period == "all" else data[data.window.eq(period)]
        for side in ["add", "drop"]:
            z = pool[pool.side.eq(side)]
            ok = z[z.priced.eq(1)]
            row = dict(window=period, side=side, events=len(z), priced=len(ok),
                direction=int(z.status.eq("added" if side == "add" else "removed").sum()),
                offset=int(ok.offset.sum()), opposite_mid=int(ok.opposite_mid.sum()),
                opposite_small=int(ok.opposite_small.sum()), opposite_net=int(ok.net_usd.lt(0.).sum()),
                liquid=int(ok.net_L.notna().sum()), median_large_L=ok.large_L.dropna().median(),
                median_other_L=ok.other_L.dropna().median(), median_net_L=ok.net_L.dropna().median())
            for key in ["tail10_ratio", "at1600_ratio", "signed_bp"]:
                same = ok[["net_L", key]].dropna()
                prefix = key.split("_")[0]
                row[prefix+"_n"] = len(same)
                row[prefix+"_rho"] = (same.net_L.rank().corr(same[key].rank())
                                      if len(same) >= 10 and same.nunique().min() > 1 else np.nan)
            rows.append(row)
    return pd.DataFrame(rows)


def run(root=OUT, download=False):
    data = read_book(download)
    table = inventory(data)
    levels = prior_liquidity(table[table.check.eq("primary")])
    folder = root/"test"
    main = pd.read_csv(folder/"rebalance_volume.csv", keep_default_na=False, na_values=[""])
    join = KEYS+["date"]
    use = ["window", "tail10_ratio", "at1600_ratio", "o331_bp"]
    paired = table.merge(main[join+use], on=join, how="left", validate="m:1")
    assert paired.window.notna().all()
    paired["signed_bp"] = paired.o331_bp.where(paired.side.eq("add"), -paired.o331_bp)
    paired["liquidity"] = [levels[r.date, r.symbol] for r in paired.itertuples()]
    for k in ["large", "other", "net"]:
        paired[k+"_L"] = paired[k+"_usd"]/paired.liquidity
    publish(paired, folder/"passive_inventory.csv", precision="%.14g")
    publish(summary(paired[paired.check.eq("primary")]), folder/"passive_summary.csv")
    publish(revision(data), folder/"passive_revision.csv")
    print(len(paired), "quarterly inventory checks")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    args = cli.parse_args()
    run(args.out, args.download)
