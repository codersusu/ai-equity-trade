"""One legible row per registered account. Derived from released files only."""
from pathlib import Path
import argparse

import numpy as np
import pandas as pd

from scoring import OUT, publish

FAMILY = dict(B="首小时共振择强", M="换月", F="议息前", V="波动带")
POOL = dict(core="三只指数", sector="行业", style="风格与宽基", industry="细分产业", overseas="海外")
SINGLE = {
    "H.bls": "CPI 或非农后股债同涨", "H.fed": "议息后指数共振", "H.panic": "大跌次日修复",
    "P.add": "调入生效前尾盘", "P.drop": "调出后修复", "P.end": "股债月末再平衡",
    "N.up": "业绩披露后高开", "N.down": "业绩披露后低开修复", "N.break": "业绩披露后放量突破",
    "N.eps": "季度同比每股收益变化", "N.buy": "披露大额直接买入",
    "X.65": "放量突破 · 固定 65 股", "X.sp": "放量突破 · 当日标普", "X.100": "放量突破 · 高流动性百股",
    "X.sec": "放量突破 · 申报股池", "X.ex": "放量突破 · 申报股池剔除标普",
}
OBSTACLES = dict(validation="验证", active="天数", annual="年化", sharpe="夏普", holm="多重校正",
    years="年度", stress="成本", late="延迟", stress_late="叠加", ex_five="去五日", ex_year="去最佳年", exits="退出")


def label(rule, fit):
    if rule in SINGLE:
        return SINGLE[rule]
    family, pool = rule.split(".")
    if pool == "fit":
        title = "训练选出 "+fit[rule]
    elif pool.isnumeric():
        title = pool+" 只基金"
    else:
        title = POOL.get(pool, pool)
    return FAMILY[family]+" · "+title


def assemble(root):
    fit = pd.read_csv(root/"selection.csv").set_index("account").symbol.to_dict()
    before = pd.read_csv(root/"validate/summary.csv")
    test = pd.read_csv(root/"test/summary.csv")
    final = root/"test/test"
    gates = pd.read_csv(final/"admission.csv").set_index("rule")
    infer = pd.read_csv(final/"inference.csv").query('family == "primary"').set_index("rule")
    net = test[test.scenario.eq("base")].set_index("rule")
    prior = before[before.scenario.eq("base")].pivot(index="rule", columns="window", values="total_pct")
    path = test.pivot(index="rule", columns="scenario", values="total_pct")
    continuous = pd.read_csv(root/"test/continuous.csv").query('scenario == "base"').set_index("rule")
    view = pd.DataFrame(index=net.index)
    view["description"] = [label(s, fit) for s in net.index]
    view["develop_pct"] = prior.develop
    view["validation_pct"] = prior.validate
    view["test_pct"] = net.total_pct
    important = ["cagr_pct", "sharpe", "max_dd_pct", "active", "trades", "missed", "unresolved", "net_usd"]
    view[important] = net[important]
    view["p_holm"] = infer.p_holm
    for scenario in ["free", "zero_commission", "stress", "late", "stress_late", "partial", "10k"]:
        view[scenario+"_pct"] = path[scenario]
    extras = ["ex_five_pct", "ex_year_pct", "positive_complete_years", "mean_exposure_pct", "net_bp"]
    view[extras] = net[extras]
    view["continuous_annual_pct"] = continuous.cagr_pct
    view["passed"] = gates.passed
    view["failed_checks"] = gates.apply(
        lambda row: "、".join(v for k, v in OBSTACLES.items() if not row[k]), axis=1)
    assert view.index.is_unique and len(view) == 42 and not view.drop(columns=["sharpe", "net_bp"]).isna().any().any()
    assert set(OBSTACLES) == set(gates) - {"passed"}
    np.testing.assert_array_equal(view.failed_checks.eq(""), view.passed.eq(1))
    return view.reset_index()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    options = cli.parse_args()
    publish(assemble(options.root), options.root/"test/scorecard.csv")
