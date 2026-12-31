"""Post-hoc common support for the overnight 8-K interpretation.

Hold the date, membership, gap direction and rule fixed. No use of
outcomes for matching. All dollar P&L in the report is from the original
filled account. Return contrasts use the same fixed budget on both sides.
"""
import argparse
from collections import defaultdict
import math
from pathlib import Path

import numpy as np
import pandas as pd

from bars import MONTHS
from industry_match import measure, estimate
from issuers import load_issuers
from ledger import CAL, WINDOWS
from scoring import OUT, publish
from stock_rules import choose, group_code, masks, prepare_month

FAMILIES = ("up", "down", "break")
LEVELS = ("closest", "near", "near_sector")
KEY = ["date", "symbol", "rule"]
FIELDS = ["i", "symbol", "sp", "known", "sic", "gap", "early", "liquidity", "rv", "c14", "cap15"]
DIFF = ["gap_pp", "early_pp", "rv_log2", "liquidity_log2"]


def compare(x, candidates):
    """Tie order and tolerance levels fixed in PLAN.md section 8."""
    ranks = []
    if math.isfinite(x.gap):
        for y in candidates:
            if (x.symbol == y.symbol or x.known == y.known or x.sp != y.sp or x.i != y.i
                    or not math.isfinite(y.gap) or np.sign(x.gap) != np.sign(y.gap)):
                continue
            assert min(x.rv, y.rv, x.liquidity, y.liquidity) > 0
            d = ((x.gap-y.gap)*100, (x.early-y.early)*100,
                 math.log2(x.rv/y.rv), math.log2(x.liquidity/y.liquidity))
            scaled = (abs(d[0])/2, abs(d[1]), abs(d[2]), abs(d[3]))
            assert all(math.isfinite(v) for v in scaled)
            same = group_code(x.sic) == group_code(y.sic)
            ranks.append((max(scaled), sum(scaled), y.symbol, same, d, y))
    # Treat round-off at a decimal boundary exactly as at the caliper.
    # E.g. (.07-.05)/.02 exceeds 1 in binary floating-point.
    ranks.sort(key=lambda t: (round(t[0], 12), round(t[1], 12), t[2]))
    for name in LEVELS:
        valid = [(a, b, symbol, same, d, y) for a, b, symbol, same, d, y in ranks
                 if (name == "closest" or a <= 1.+1.e-12) and (name != "near_sector" or same)]
        if valid:
            radius, _, _, same, d, y = valid[0]
            info = dict(zip(DIFF, d, strict=True))
            info.update(peer=y.symbol, same_sector=int(same), radius=radius)
        else:
            y = None
            info = dict.fromkeys(DIFF+["same_sector", "radius"], np.nan)
            info["peer"] = ""
        yield name, len(valid), y, info


def premarket(panel):
    """Use completed opening data only. Retain every original intent."""
    t = panel.info
    rules = masks(t)
    no_other_event = t.eps.isna() & t.buy.isna() & t.results.isna()
    rows = []
    for family in FAMILIES:
        rule = "N."+family
        orders = choose(t, *rules[rule])
        group = defaultdict(list)
        valid = rules["peer."+family][0] & no_other_event
        for y in t.loc[valid, FIELDS].itertuples(index=False):
            group[y.i].append(y)
        for x in t.loc[orders.index, FIELDS].itertuples(index=False):
            for level, count, peer, data in compare(x, group[x.i]):
                rows.append((x, peer, dict(date=CAL.dates[x.i], rule=rule, symbol=x.symbol,
                          match=level, candidates=count, **data)))
    return rows


def observe(panel):
    # No replacement after a missing or unpriceable trade.
    frozen = premarket(panel)
    realized = {}
    out = []
    for x, y, row in frozen:
        for obj, tag in [(x, "event"), (y, "peer")]:
            result = (np.nan, np.nan)
            if obj:
                k = (obj.i, obj.symbol)
                if k not in realized:
                    realized[k] = measure(obj, panel.prints.loc[k])
                result = realized[k]
            row[tag+"_gross_bp"], row[tag+"_net_bp"] = result
        out.append(row)
    return out


def attach(trials, root):
    records = []
    for w in ["develop", "validate", "test"]:
        folder = root/("test" if w == "test" else "validate")/w
        for name, flag in [("trades", 1), ("missed", 0)]:
            x = pd.read_csv(folder/(name+".csv.gz"), keep_default_na=False, na_values=[""],
                             low_memory=False, parse_dates=["date"])
            x = x[x.rule.isin(["N."+tag for tag in FAMILIES])]
            columns = KEY+["window"]+(["pnl", "gross_bp"] if flag else [])
            records.append(x[columns].assign(filled=flag))
    ledger = pd.concat(records, ignore_index=True)
    t = pd.DataFrame(trials)
    assert not t.duplicated(KEY+["match"]).any()
    assert len(t) == len(ledger)*len(LEVELS)
    t = t.merge(ledger, on=KEY, how="left", validate="m:1")
    assert t.filled.notna().all()
    gross = t.filled.eq(1) & t.event_gross_bp.notna()
    np.testing.assert_allclose(t.loc[gross, "gross_bp"], t.loc[gross, "event_gross_bp"], atol=1e-8)
    for k in ("gross", "net"):
        t[k+"_delta_bp"] = (t["event_"+k+"_bp"]-t["peer_"+k+"_bp"]).where(t.filled.eq(1))
    return t.drop(columns="gross_bp").sort_values(KEY+["match"])


def report(trades, root):
    out = []
    for (w, rule, level), group in trades.groupby(["window", "rule", "match"]):
        start, end = WINDOWS[w]
        dates = CAL.dates[(CAL.dates >= start) & (CAL.dates <= end)]
        orders = group[group.filled.eq(1)]
        matched = orders[orders.net_delta_bp.notna()]
        missed = orders[orders.net_delta_bp.isna()]
        s = dict(window=w, rule=rule, match=level, plans=len(group),
                 with_peer=group.candidates.gt(0).sum(), trades=len(orders),
                 pre_match=orders.candidates.gt(0).sum(), net_pairs=len(matched),
                 paired_pct=len(matched)*100/len(orders), symbols=matched.peer.nunique(),
                 reused=len(matched)-len(matched.drop_duplicates(["date", "peer"])),
                 median_radius=matched.radius.median(), same_sector=matched.same_sector.sum(),
                 paired_usd=matched.pnl.sum(), unpaired_usd=missed.pnl.sum())
        for col in DIFF:
            s["mean_"+col] = matched[col].mean()
            s["mae_"+col] = matched[col].abs().mean()
        for tag in ("event", "peer"):
            s[tag+"_net_bp"] = matched.groupby("date")[tag+"_net_bp"].mean().mean()
        for tag in ("gross", "net"):
            days, delta, low, high = estimate(orders, tag+"_delta_bp", dates)
            s.update({tag+"_days": days, tag+"_delta_bp": delta,
                      tag+"_lo_bp": low, tag+"_hi_bp": high})
        out.append(s)
    publish(trades, root/"test/opening_pairs.csv.gz", precision="%.14g")
    publish(pd.DataFrame(out), root/"test/opening_support.csv", precision="%.12g")


def run(root=OUT):
    issuer = load_issuers(WINDOWS["test"][1])
    rows = []
    for m in MONTHS[1:]:
        rows.extend(observe(prepare_month(m, issuer)))
        if m.endswith("-12"):
            print("Opening analogues through", m, flush=True)
    t = attach(rows, root)
    report(t, root)
    print("Cohort comparisons", len(t), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    run(**vars(cli.parse_args()))
