"""Ex-post stock audit and two sensitivity substitutions, never an input.

Checks use point-to-point ratios, so split-adjusted and unadjusted price
levels can be compared without attaching a present-day ticker to the past.
A daily close can include the auction; large differences trigger a report,
not removal or assumed corrections.
"""
from collections import defaultdict

import numpy as np
import pandas as pd

import daily_check
from ledger import CAL, WINDOWS
from scoring import publish
from stats import compounds
from stock_rules import choose, day_records, decision, masks, observe_month

NAMES = ("N.up", "N.down")
SHOCK = ("gap_day", "gap_adj")


def flag_pairs(holdings, reference, month):
    tape = day_records(month)[["i", "symbol", "dollars", "close"]]
    data = holdings.merge(tape, how="left", on=["symbol", "i"], validate="m:1")
    data = data.merge(reference, how="left", on=["symbol", "i"], validate="m:1")
    data["covered"] = data.span.notna()
    data["traded_range"] = (np.log1p(data.gross_bp/10000).abs()-data.span)*1e4
    data["out_of_range"] = data.traded_range.gt(10)
    data["last_discord"] = (data.close/data.o0/(1+data["last"])-1).abs()*1e4
    data["open_discord"] = ((1+data.gap)/(1+data.gap_day)-1).abs()*1e4
    data["turnover"] = 100*data.dollars/data.dollar
    data["action"] = ((1+data.gap_adj)/(1+data.gap_day)-1).abs().gt(.001)
    data["suspect"] = data.out_of_range | data.last_discord.gt(100) | data.open_discord.gt(100)
    labels = ["window", "date", "rule", "symbol", "pnl", "contribution", "covered",
              "out_of_range", "last_discord", "open_discord", "turnover", "action", "suspect"]
    return data[labels]


def variants(panel, reference):
    # Avoid creating previously unavailable signals on missing-prior days.
    eligible = panel.info
    rows = eligible[eligible.sec & eligible.results.notna() & eligible.rv.ge(2)
                    & eligible.early.gt(0) & eligible.gap.notna()].copy()
    cols = ["i", "symbol", *SHOCK]
    sub = rows.merge(reference[cols], on=["i", "symbol"], how="left", validate="1:1")
    before = masks(sub)
    share = []
    output = {}
    for key in SHOCK:
        changed = sub.assign(gap=sub[key].fillna(sub.gap))
        after = masks(changed)
        order = {}
        for name in NAMES:
            mask, score = after[name]
            previous = before[name][0]
            picked = choose(changed, mask, score)
            order[name] = [decision(changed, j, v, name) for j, v in picked.score.items()]
            share.append(dict(series=key, rule=name, candidates=len(sub), matches=sub[key].notna().sum(),
                        before=previous.sum(), after=mask.sum(), new_signals=(mask & ~previous).sum(),
                        dropped=(previous & ~mask).sum()))
        output[key] = observe_month(panel, order)
    return share, output


class CrossCheck:
    def __init__(self):
        daily_check.prepare()
        self.updated = {key: defaultdict(list) for key in SHOCK}
        self.holdings = []
        self.signals = []

    def step(self, panel, month, trades):
        days = panel.stats.i.to_numpy()
        reference = daily_check.window(days)
        self.holdings.append(flag_pairs(trades, reference, month))
        shares, other = variants(panel, reference)
        w = next(w for w in ("develop", "validate", "test")
                 if WINDOWS[w][0][:7] <= month <= WINDOWS[w][1][:7])
        assert CAL.dates[days[0]].strftime("%Y-%m") == month
        self.signals.extend(dict(window=w, **r) for r in shares)
        for key in other:
            for name in NAMES:
                self.updated[key][name].extend(other[key][name])

    def finish(self, root, main, net_loader, contrast):
        dest = root/"test"
        keys = ["series", "window", "rule"]
        changes = pd.DataFrame(self.signals).groupby(keys).sum().reset_index()
        outcome = pd.concat([contrast(main, self.updated[k], names=NAMES).assign(series=k)
                             for k in SHOCK], ignore_index=True)
        publish(changes.merge(outcome, on=keys, validate="1:1"), dest/"gap_sensitivity.csv")
        all_trades = pd.concat(self.holdings, ignore_index=True)
        rows = []
        for w, t in all_trades.groupby("window"):
            daily = net_loader(root, w)
            for name, g in t.groupby("rule"):
                net = daily[name]
                def excluded(mask):
                    z = g[mask]
                    delta = z.groupby("date").contribution.sum().reindex(net.index, fill_value=0.)
                    return 100*compounds(net-delta)
                rows.append(dict(window=w, rule=name, trades=len(g), matched=g.covered.sum(),
                    pct_covered=g.covered.mean()*100, ranges_exceeded=g.out_of_range.sum(),
                    last_comparable=g.last_discord.count(), last_median_bp=g.last_discord.median(),
                    over_one_last=g.last_discord.gt(100).sum(), open_comparable=g.open_discord.count(),
                    open_median_bp=g.open_discord.median(), over_one_open=g.open_discord.gt(100).sum(),
                    median_value_pct=g.turnover.median(), adj_over_10bp=g.action.sum(),
                    absent_pnl_usd=g[~g.covered].pnl.sum(), flagged=g.suspect.sum(),
                    flagged_pnl_usd=g[g.suspect].pnl.sum(), ex_flag_pct=excluded(g.suspect),
                    only_paired_pct=excluded(~g.covered), ex_adj_pct=excluded(g.action)))
        publish(pd.DataFrame(rows), dest/"stock_price_checks.csv")
        labels = ["window", "date", "rule", "symbol", "out_of_range", "action"]
        publish(all_trades.loc[all_trades.suspect, labels].assign(
            prior_difference=all_trades.open_discord.gt(100), last_difference=all_trades.last_discord.gt(100)),
            dest/"stock_price_flags.csv")
