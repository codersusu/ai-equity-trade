"""Independent windows, cash-account diagnostics and frozen admission criteria."""
import gzip
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import HOME
from ledger import CASES, replay
from stats import circular, compounds, holm, summarize

OUT = HOME/"results"
FAMILIES = ("B", "M", "V", "F")
REFERENCES = {"B": "B.3", "M": "M.QQQ", "V": "V.SPY", "F": "F.SPY", "X": "X.65"}
COSTS = ["commission", "regulatory", "spread", "slip", "outage_cost"]


def publish(table, path, *, precision="%.10g"):
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    opt = dict(index=False, float_format=precision, lineterminator="\n", date_format="%Y-%m-%d")
    if str(dest).endswith(".gz"):
        with dest.open("wb") as file, gzip.GzipFile(filename="", fileobj=file, mtime=0, mode="wb") as stream:
            table.to_csv(stream, **opt)
    else:
        table.to_csv(dest, **opt)


def evaluate(ledger):
    metrics = summarize(ledger)
    t = ledger.trades
    d = ledger.daily
    r = d.ret
    wealth = (1+r).cumprod()
    years = r.groupby(r.index.year).apply(lambda v: compounds(v.to_numpy()))
    best = years.idxmax()
    complete = r.groupby(r.index.year).size() >= 240
    ex = lambda n: 100*compounds(r.drop(r.nlargest(n).index))
    gross = float(t.gross.sum())
    total = sum(float(t[k].sum()) for k in COSTS)
    net = float(t.pnl.sum())
    np.testing.assert_allclose([gross-total, d.pnl.sum(), float(d.nav.iloc[0])*(wealth.iloc[-1]-1)],
                               [net]*3, atol=1e-5, rtol=1e-10)
    two_legs = t.notional.sum()*2+gross
    fixed = t.commission.sum()+t.regulatory.sum()+t.outage_cost.sum()
    cost_bp = total/t.notional.sum()*1e4 if len(t) else np.nan
    size = int(np.ceil(metrics["active"]*.05))
    metrics.update(gross_usd=gross, net_usd=net, costs_usd=total,
                   median_net_bp=t.net_bp.median() if len(t) else np.nan,
                   total_cost_bp=cost_bp,
                   break_even_side_bp=(gross-fixed)/two_legs*1e4 if two_legs else np.nan,
                   best_year=int(best), best_year_pct=100*years.max(),
                   positive_complete_years=int((years[complete] > 0).sum()),
                   complete_years=int(complete.sum()),
                   ex_year_pct=compounds(r[r.index.year != best])*100,
                   ex_top_pct=ex(1), ex_five_pct=ex(5), miss_best_5pct=ex(size),
                   buy_p95=t.buy_pct.quantile(.95) if len(t) else np.nan,
                   sell_p95=t.sell_pct.quantile(.95) if len(t) else np.nan,
                   names=t.symbol.nunique(), groups=t.group.nunique())
    for k in COSTS:
        metrics[k+"_usd"] = float(t[k].sum())
    return metrics


def train(single):
    """Fit exclusively on development ledgers; no held-out outcomes here."""
    rows = []
    for name in sorted(single):
        family, symbol = name.split(".")
        book = replay(single[name], 1, "develop")
        rows.append(dict(rule=name, family=family, symbol=symbol, **evaluate(book)))
    table = pd.DataFrame(rows)
    valid = table[(table.active >= 20) & table.sharpe.notna()].sort_values(
        ["family", "sharpe", "symbol"], ascending=[True, False, True])
    chosen = valid.drop_duplicates("family").copy()
    assert set(chosen.family) == set(FAMILIES) and len(table) == 156
    chosen["account"] = chosen.family+".fit"
    return table, chosen[["account", "rule", "symbol", "active", "total_pct", "cagr_pct", "sharpe"]]


def nominate(single, selection):
    assert set(selection.account) == {s+".fit" for s in FAMILIES}
    return {r.account: single[r.rule] for r in selection.itertuples()}


def risk_diagnostics(ledger, groups):
    d, t = ledger.daily, ledger.trades
    grp = t.groupby("date", sort=True)
    gross = grp.gross.sum().reindex(d.index, fill_value=0.).astype(float)
    outside = grp.outage.sum().reindex(d.index, fill_value=0).astype(int)
    nav = d.nav.to_numpy()
    risk = pd.DataFrame(index=d.index)
    risk["gross"] = gross/nav
    risk["net"] = d.ret
    risk["fills"] = d.fills
    risk["unresolved"] = outside
    risk["orders"] = d.orders
    risk["exposure"] = d.exposure
    risk["year"] = risk.index.year
    for label, inputs in groups.items():
        risk[label] = inputs.reindex(d.index)
    out = []
    for k in ["year", *groups]:
        for level, sample in risk.groupby(k, sort=True, observed=True):
            obs = sample.net
            out.append(dict(dimension=k, level=level, sessions=len(obs),
                            active=int((sample.fills > 0).sum()), trades=sample.fills.sum(),
                            unresolved=sample.unresolved.sum(), gross_bp=sample.gross.mean()*1e4,
                            daily_bp=obs.mean()*1e4, total_pct=100*compounds(obs.to_numpy()),
                            contribution_bp=obs.sum()*1e4))
    return out


def by_name(ledger):
    rows = []
    r = ledger.daily.ret
    for key in ["symbol", "group"]:
        for name, t in ledger.trades.groupby(key, sort=True, observed=True):
            removed = t.groupby("date").contribution.sum().reindex(r.index, fill_value=0.)
            rows.append(dict(dimension=key, name=name, trades=len(t), events=t.date.nunique(),
                             net_usd=t.pnl.sum(), gross_usd=t.gross.sum(), win_pct=(t.pnl > 0).mean()*100,
                             net_bp=t.net_bp.mean(), contribution_bp=t.contribution.sum()*1e4,
                             ex_group_pct=compounds(r-removed)*100))
    return rows


def infer(series, group):
    rows = []
    for key, x in series.items():
        main = circular(x, 20)
        short, long = circular(x, 5), circular(x, 60)
        rows.append(dict(rule=key, family=group, days=len(x), daily_bp=x.mean()*1e4, **main,
                         p5=short["p"], p60=long["p"]))
    out = pd.DataFrame(rows)
    for k in ["p", "p5", "p60"]:
        out[k+"_holm"] = holm(out[k].to_numpy())
    return out


def compare(series):
    pairs = {}
    for symbol in sorted(series):
        family = symbol.split(".")[0]
        if family in REFERENCES:
            anchor = REFERENCES[family]
            if symbol != anchor:
                pairs[f"{symbol} vs {anchor}"] = series[symbol]-series[anchor]
        if symbol in {"X.100", "X.sec", "X.ex"}:
            pairs[f"{symbol} vs X.sp"] = series[symbol]-series["X.sp"]
    assert len(pairs) == 29
    return infer(pairs, "paired")


def admission(validate, stress, inference):
    """The predeclared gate. No fallback route for attractive holdout outliers."""
    base = stress[stress.scenario == "base"].set_index("rule")
    val = validate[(validate.scenario == "base") & (validate.window == "validate")].set_index("rule")
    pivot = stress.pivot(index="rule", columns="scenario", values="total_pct")
    if len(base) != 42 or set(pivot.columns) != set(CASES):
        raise ValueError("Incomplete primary test matrix")
    decisions = pd.DataFrame(index=base.index)
    decisions["validation"] = val.total_pct > 0
    decisions["active"] = base.active >= 30
    decisions["annual"] = base.cagr_pct >= 3.
    decisions["sharpe"] = base.sharpe >= 1.
    decisions["holm"] = inference.set_index("rule").p_holm < .05
    decisions["years"] = base.positive_complete_years >= 2
    for k in ["stress", "late", "stress_late"]:
        decisions[k] = pivot[k] > 0
    decisions["ex_five"] = base.ex_five_pct > 0
    decisions["ex_year"] = base.ex_year_pct > 0
    decisions["exits"] = stress.groupby("rule").unresolved.max() == 0
    if decisions.isna().any().any():
        raise ValueError("Missing validation or test")
    decisions["passed"] = decisions.all(axis=1)
    return decisions.astype(int).reset_index()
