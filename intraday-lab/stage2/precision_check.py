"""Supplementary power and selection diagnostics, not a path to admission.

Use only published daily returns. Each draw uses the same block indices
across funds, preserving coincident shocks and within-block dependence.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from pool_effect import read_net
from scoring import OUT, publish
from precision import annual, means, ranks

TAIL = .05/42
B = 200_000
BLOCKS = (5, 20, 60)
CAP = 3.


def growth(net):
    lower, upper = ranks(B, TAIL)
    rows = []
    for name in net:
        changes = np.log1p(net[name].to_numpy())
        base = changes.mean()
        for block in BLOCKS:
            draw = np.sort(means(changes, block, B))
            left, lo, hi, right = np.quantile(draw, [TAIL, .025, .975, 1-TAIL])
            basic = annual(2*base-left)
            pct = annual(right)
            row = dict(rule=name, block=block, draws=B, upper_alpha=TAIL,
                     cagr_pct=annual(base), low_pct=annual(lo), high_pct=annual(hi),
                     percentile_upper_pct=pct, basic_upper_pct=basic,
                     max_upper_pct=max(pct, basic),
                     mc_low_pct=max(annual(draw[-upper]), annual(2*base-draw[upper-1])),
                     mc_high_pct=max(annual(draw[-lower]), annual(2*base-draw[lower-1])))
            rows.append(row)
    data = pd.DataFrame(rows)
    summary = data.groupby("rule").agg(cagr_pct=("cagr_pct", "first"),
        max_upper_pct=("max_upper_pct", "max"), mc_low_pct=("mc_low_pct", "max"),
        mc_high_pct=("mc_high_pct", "max")).reset_index()
    summary["all_below"] = summary.max_upper_pct < CAP
    summary["all_mc_below"] = summary.mc_high_pct < CAP
    return data, summary


def studentized(values, block, reps):
    """Sharpe-like null statistic with the observed volatility held fixed."""
    scale = values.std(ddof=1)
    if not np.isfinite(scale) or scale < 1e-14:
        return np.nan, np.full(reps, np.nan)
    mean = values.mean()
    scale = np.sqrt(252)/scale
    sample = means(values, block, reps)
    return mean*scale, (sample-mean)*scale


def null_maximum(single, selection, reps=20_000):
    output = []
    for span in BLOCKS:
        draws = [studentized(single[k].to_numpy(), span, reps) for k in single]
        obs = np.array([x[0] for x in draws])
        simulated = np.column_stack([x[1] for x in draws])
        assert len(draws) == 156
        for family in ["B", "M", "V", "F", "all"]:
            mask = np.array([family == "all" or k.startswith(family+".") for k in single])
            valid = np.flatnonzero(mask & np.isfinite(obs))
            top = valid[obs[valid].argmax()]
            null = np.max(simulated[:, valid], axis=1)
            c = selection[selection.account.eq(family+".fit")]
            picked = single.columns.get_loc(c.rule.iat[0]) if len(c) else None
            ranking = float(1+np.sum(obs[valid] > obs[picked])) if picked is not None and np.isfinite(
                obs[picked]) else np.nan
            output.append(dict(block=span, family=family, n=mask.sum(), nonconstant=len(valid),
                   best=single.columns[top], observed_best=obs[top], null_median=np.median(null),
                   null_p95=np.quantile(null, .95), probability=(1+(null >= obs[top]-1e-12).sum())/(1+reps),
                   previously_selected=single.columns[picked] if picked is not None else "",
                   selected_sharpe=obs[picked] if picked is not None else np.nan, selected_rank=ranking))
    return pd.DataFrame(output)


def run(root=OUT):
    main = read_net(root, "test")
    assert len(main.columns) == 42
    test = root/"test"
    details, summary = growth(main)
    single = pd.read_csv(test/"test"/"single_daily.csv.gz", index_col="date", float_precision="round_trip")
    selected = pd.read_csv(root/"selection.csv")
    publish(details, test/"growth_intervals.csv")
    publish(summary, test/"growth_precision.csv")
    publish(null_maximum(single, selected), test/"selection_risk.csv")
    early = pd.read_csv(root/"validate"/"develop"/"single_daily.csv.gz", index_col="date",
                        float_precision="round_trip")
    publish(null_maximum(early, selected), root/"training_selection_risk.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
