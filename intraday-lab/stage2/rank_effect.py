"""What does ranking contribute, conditional on exactly the same candidates?

Fixed per-session funding and no redrawing missed orders. Averaging over
all subsets requires only marginal selection probabilities because each
slot's size is unaffected by the other slots and a fill is linear in the
indicator of selection. This is a mechanism check, not a new strategy.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from fund_rules import make_plan
from ledger import CAL, window_days
from scoring import OUT, publish
from stats import circular, holm
from stock_rules import decision, masks

RULES = ["B.3", "B.12", "B.30", "B.39", "X.65", "X.100", "X.sp", "X.sec", "X.ex"]
PERIODS = ["develop", "validate", "test"]


def fixed_choices(tickets, slots):
    """Tickets are already in signal priority order, incl. missed orders."""
    count = len(tickets)
    assert slots > 0 and count > 0
    selected = tickets[:slots].sum(axis=0)
    uniform = tickets.sum(axis=0)*(min(slots, count)/count)
    return selected, uniform


class Ranking:
    def __init__(self, source, ticket, keys, budget):
        self.open = {name: {(o.plan.day, o.plan.symbol) for o in source[name]} for name in RULES}
        self.ticket = ticket
        self.keys = keys
        self.budget = budget
        self.cells = []

    def step(self, i, name, slots, symbols, tickets):
        if not len(symbols):
            return
        assert len(tickets) == len(set(symbols)) == len(symbols)
        for ticker in symbols[:slots]:
            self.open[name].remove((i, ticker))
        top, draw = fixed_choices(np.asarray(tickets, dtype=float), slots)
        row = dict(day=i, rule=name, candidates=len(symbols), alternative=int(len(symbols) > slots))
        for mode, numbers in [("rank", top), ("draw", draw)]:
            row.update({mode+"_"+s: x for s, x in zip(self.keys, numbers, strict=True)})
        self.cells.append(row)

    def stock(self, panel):
        frame = panel.info
        for rule, (use, score) in masks(frame).items():
            if rule not in self.open:
                continue
            active = frame.loc[use, ["i", "sp", "symbol"]].assign(value=score[use])
            ordered = active.sort_values(["i", "value", "symbol"], ascending=[True, False, True])
            for i, g in ordered.groupby("i"):
                tickets = []
                for j, r in g.iterrows():
                    p = decision(frame, j, r.value, rule)
                    tickets.append(self.ticket(p, panel.observe(p, False), 3, not r.sp))
                self.step(i, rule, 3, g.symbol.tolist(), tickets)

    def funds(self, panel, i, ranking, universes, core):
        receipts = {}
        for s, score in ranking:
            p = make_plan(panel, i, s, 60, 386, score)
            receipts[s] = self.ticket(p, panel.observe(p, False), 1, s not in core)
        for size, names in universes.items():
            ordered = [s for s, v in ranking if s in names]
            self.step(i, f"B.{size}", 1, ordered, [receipts[s] for s in ordered])

    def report(self, root):
        if any(self.open.values()):
            raise ValueError(f"Unmatched decisions: { {k: len(v) for k,v in self.open.items()} }")
        detail = pd.DataFrame(self.cells)
        assert not detail.duplicated(["day", "rule"]).any()
        assert detail.rank_selected.eq(detail.draw_selected.round(10)).all()
        single = detail[detail.alternative.eq(0)]
        np.testing.assert_array_equal(single.rank_pnl, single.draw_pnl)
        rows, series = [], []
        for w in PERIODS:
            calendar = window_days(w)
            data = pd.DataFrame(index=calendar)
            for name in RULES:
                d = detail[detail.rule.eq(name)].set_index("day").reindex(calendar, fill_value=0.)
                totals = d.sum(numeric_only=True)
                price = d.rank_gross-d.draw_gross
                cost = d.rank_cost-d.draw_cost
                gap = (d.rank_pnl-d.draw_pnl)/self.budget
                np.testing.assert_allclose(price-cost, gap*self.budget, atol=1e-8)
                delta = circular(gap)
                data[name] = gap
                more = d.alternative.eq(1)
                assert gap[~more].eq(0.).all()
                scale = 1e4/self.budget/len(calendar)
                rows.append(dict(window=w, rule=name, sessions=len(calendar),
                         signals=int(totals.rank_selected), days=int(d.candidates.gt(0).sum()),
                         comparison_days=int(more.sum()), total_candidates=int(totals.candidates),
                         rank_fills=int(totals.rank_fills), draw_fills=totals.draw_fills,
                         rank_outages=int(totals.rank_outages), draw_outages=totals.draw_outages,
                         ranked_day_bp=totals.rank_pnl*scale, random_day_bp=totals.draw_pnl*scale,
                         gross_delta_bp=price.sum()*scale, cost_delta_bp=cost.sum()*scale,
                         delta_bp=gap.mean()*1e4, comparison_delta_bp=gap[more].mean()*1e4,
                         **delta))
            data.insert(0, "date", CAL.dates[calendar])
            series.append(data)
        folder = root/"test"
        detail.insert(0, "date", CAL.dates[detail.day])
        detail = detail[detail.date.ge("2015-01-01")].drop(columns="day").sort_values(["date", "rule"])
        publish(detail.drop(columns=["rank_notional", "draw_notional"]), folder/"rank_events.csv.gz",
                precision="%.14g")
        publish(pd.concat(series, ignore_index=True), folder/"rank_daily.csv.gz", precision="%.17g")
        publish(pd.DataFrame(rows), folder/"rank_summary.csv", precision="%.14g")


def combined(root):
    """Supplementary one-sided family. Never feeds into the 42 gates."""
    folder = root/"test"
    previous = pd.read_csv(folder/"midas_31.csv", float_precision="round_trip")
    records = [dict(kind="pool", rule=r.rule, daily_bp=r.daily_bp, p=r.p)
               for r in previous.itertuples()]
    refs = pd.read_csv(folder/"size_contrasts.csv")
    samples = pd.read_csv(folder/"size_daily.csv.gz", float_precision="round_trip")
    for x in refs[refs.window.eq("test")].itertuples():
        t = samples[samples.date.ge("2023-01-01")]
        values = t[x.alternative]-t[x.reference]
        np.testing.assert_allclose(values.mean()*1e4, x.delta_bp, atol=1e-8)
        records.append(dict(kind="size", rule=x.alternative+" vs "+x.reference,
                            daily_bp=x.delta_bp, p=circular(values)["p"]))
    ranks = pd.read_csv(folder/"rank_summary.csv", float_precision="round_trip")
    for x in ranks[ranks.window.eq("test")].itertuples():
        records.append(dict(kind="rank", rule=x.rule+" vs draw", daily_bp=x.delta_bp, p=x.p))
    t = pd.DataFrame(records)
    assert len(t) == 50 and t.rule.is_unique
    t["p_holm_50"] = holm(t.p.to_numpy())
    publish(t, folder/"pool_family.csv", precision="%.14g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    combined(**vars(cli.parse_args()))
