"""Build a self-contained, offline reading copy from published summaries.

No scripts, fonts or data are fetched by the browser. The two optional
links in the footer lead to the research directory and the preregistration.
The explorer is presentation only. All full-precision values are in Git.
"""
import argparse
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

from scorecard import label, OBSTACLES
from pools import GROUPS

HOME = Path(__file__).resolve().parent
RESULTS = HOME/"results"
RULES = (["B.3", "B.12", "B.30", "B.39", "B.fit",
          "X.65", "X.sp", "X.100", "X.sec", "X.ex"] +
         [k+"."+p for k, s in (("M", "QQQ"), ("V", "SPY"), ("F", "SPY"))
          for p in (s, "core", "sector", "style", "industry", "overseas", "fit")] +
         ["N.up", "N.down", "N.break", "N.eps", "N.buy",
          "P.add", "P.drop", "P.end", "H.bls", "H.fed", "H.panic"])
COSTS = {
    "base": "基准成本", "stress": "成本加压", "late": "进出延迟", "stress_late": "加压并延迟",
    "zero_commission": "仅免佣金", "free": "无常规摩擦", "10k": "1 万美元本金", "historical": "历史结算",
    "half": "只成交一半", "partial": "按实际成交量限制", "outage5": "中断至少亏 5%", "stock15": "个股每侧 15 bp"}
DISPLAY = ("total_pct cagr_pct sharpe max_dd_pct net_usd active trades missed unresolved "
           "ex_five_pct ex_year_pct best_year_pct positive_complete_years net_bp "
           "gross_usd costs_usd mean_exposure_pct").split()
SINGLE = ["total_pct", "cagr_pct", "sharpe", "active", "ex_five_pct"]
STAGES = {"develop": "开发", "validate": "验证", "test": "留出"}


def values(df, cols):
    return json.loads(df[cols].to_json(orient="index", double_precision=6))


def segment(name):
    folder = RESULTS/("test" if name == "test" else "validate")
    table = pd.read_csv(folder/"summary.csv", float_precision="round_trip")
    table = table[table.window.eq(name)].copy()
    table.index = table.rule+"/"+table.scenario
    slots = [r+"/"+s for r in RULES for s in COSTS]
    assert len(slots) == 504 and set(slots) == set(table.index) and table.index.is_unique
    data = pd.read_csv(folder/name/"daily.csv.gz", index_col="date", parse_dates=True,
                       float_precision="round_trip")
    assert set(data.columns) == set(slots)
    wealth = (1.+data[slots]).cumprod()
    points = 100.*(wealth.groupby(wealth.index.to_period("M")).last()-1.)
    np.testing.assert_allclose(points.iloc[-1].to_numpy(), table.loc[slots, "total_pct"].to_numpy(), atol=1e-8)
    years = 100.*((1.+data[slots]).groupby(data.index.year).prod()-1.)
    np.testing.assert_allclose(((1.+years/100.).prod()-1.)*100., points.iloc[-1], atol=1e-8)
    singles = pd.read_csv(folder/name/"single.csv").set_index("rule")
    assert len(singles) == 156 and singles.index.is_unique
    return dict(name=STAGES[name], start=str(data.index[0].date()), end=str(data.index[-1].date()),
                sessions=len(data), metrics=values(table.loc[slots], DISPLAY),
                labels=points.index.astype(str).to_list(), monthly=points.T.round(6).values.tolist(),
                years=years.index.astype(str).to_list(), yearly=years.T.round(6).values.tolist(),
                single=values(singles, SINGLE))


def payload(upto=False):
    fits = pd.read_csv(RESULTS/"selection.csv").set_index("account").symbol.to_dict()
    ids = {k: label(k, fits) for k in RULES}
    view = {s: segment(s) for s in STAGES if not upto or s != "test"}
    result = dict(rules=ids, scenarios=COSTS, views=view, fits=fits,
                  pools={name: syms for name, syms in GROUPS.items() if name != "reference"},
                  version="第二阶段" if not upto else "开发和验证预览")
    if not upto:
        src = RESULTS/"test"/"test"
        gates = pd.read_csv(src/"admission.csv").set_index("rule")
        test = pd.read_csv(src/"inference.csv").query('family == "primary"').set_index("rule")
        assert set(ids) == set(gates.index) == set(test.index)
        result["admission"] = {k: {"passed": bool(gates.at[k, "passed"]),
              "failed": [v for criterion, v in OBSTACLES.items() if not gates.at[k, criterion]],
              "holm": float(test.at[k, "p_holm"])} for k in ids}
        assert all(g["passed"] == (not g["failed"]) for g in result["admission"].values())
    return result


def create(output, revision, upto=False):
    if not re.fullmatch(r"[a-f0-9]{40}|research/intraday-lab", revision):
        raise ValueError("Provide a full commit ID or the research branch")
    data = payload(upto)
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    html = (HOME/"explorer.html.in").read_text(encoding="utf-8")
    assert html.count("@@DATA@@") == 1
    html = html.replace("@@REVISION@@", revision).replace("@@DATA@@", text)
    if output.name in ("explorer.html.in", "explore.py") or output.suffix != ".html":
        raise ValueError("Choose a separate .html output file")
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(html, encoding="utf-8")
    print(output, output.stat().st_size, "bytes", len(data["views"]), "historical periods")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=HOME/".cache"/"intraday-stage2-zh.html")
    cli.add_argument("--revision", default="research/intraday-lab")
    cli.add_argument("--upto", action="store_true", help="preview without the final test period")
    create(**vars(cli.parse_args()))
