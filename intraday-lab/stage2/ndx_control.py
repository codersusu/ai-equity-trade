"""Nasdaq-100 effective-day attribution after inspecting the original cohorts.

PLAN §30. The two earlier Mondays are historical controls only. No trades
use a membership list from the future. Cash-account estimates are separate
for the two sides. There is no short position or leverage in either.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import ndx
from account import settle
from ledger import replay_days
from scoring import OUT, publish

DAYS = ndx.DAYS
PAIRED_CLASSES = {(2015, "LILAK"): "LILA", (2017, "DISCK"): "DISCA",
                  (2020, "LBTYK"): "LBTYA", (2021, "FOX"): "FOXA"}
FIELDS = ["gross_bp", "prior7_bp", "prior14_bp"]
BASKETS = ("top_drop", "all_drop", "all_add")
CASH = 30_000.


def returns(frame, names, date, entry):
    # No last-trade carry or nearest date. Both exactly timed prices required.
    x = frame[frame.date.eq(date)].set_index("symbol", verify_integrity=True).reindex(names)
    a, b = x[f"o{entry}"], x.x385.where(x.t385.eq(385))
    return (1e4*(b/a-1)).to_numpy()


def gap(t, column="gross_bp"):
    return t.loc[t.side.eq("drop"), column].mean()-t.loc[t.side.eq("add"), column].mean()


def missing_tilt(t):
    """Signed hypothetical return on missing rows making the full gap zero.

    Set missing additions to +h, missing deletions to -h. A negative h
    means filling missing values with zero already leaves a negative gap.
    """
    drop, add = (t.gross_bp[t.side.eq(s)] for s in ("drop", "add"))
    scale = drop.isna().mean()+add.isna().mean()
    if not scale or not drop.notna().any() or not add.notna().any():
        return np.nan
    return (drop.fillna(0.).mean()-add.fillna(0.).mean())/scale


def analyze(t):
    date = t.date.iat[0]
    issuers = (t.dropna(subset=["gross_bp"]).groupby(["side", "issuer"], sort=True,
               as_index=False).gross_bp.mean())
    assert issuers.issuer.is_unique
    single = [gap(issuers[issuers.issuer.ne(key)]) for key in issuers.issuer]
    ok = [n for n in single if np.isfinite(n)]
    common = t.dropna(subset=FIELDS)
    eligible = t[t.eligible.eq(1)]
    median = (t[t.side.eq("drop")].gross_bp.dropna().median()
              -t[t.side.eq("add")].gross_bp.dropna().median())
    prior14, prior7, now = [gap(common, k) for k in FIELDS[::-1]]
    state = "comparable"
    if date not in ndx.FULL:
        state = "short"
    elif any(date-pd.Timedelta(days=n) not in ndx.FULL for n in (7, 14)):
        state = "prior_not_full"
    elif common.side.nunique() != 2:
        state = "not_two_sides"
    return dict(year=date.year, date=date, state=state, security_bp=gap(t),
                median_gap_bp=median, issuer_bp=gap(issuers),
                leave_one_min_bp=min(ok, default=np.nan), leave_one_n=len(ok),
                eligible_bp=gap(eligible), missing_tilt_bp=missing_tilt(t),
                common_add=common.side.eq("add").sum(), common_drop=common.side.eq("drop").sum(),
                common_bp=now, prior7_bp=prior7, prior14_bp=prior14,
                net7_bp=now-prior7, net14_bp=now-prior14)


def anchor(t, frame):
    day = t.date.iat[0]
    year = day.year
    entry = 10 if year == 2026 else 5
    assert t.entry.eq(entry).all() and t.full.eq(int(day in ndx.FULL)).all()
    np.testing.assert_allclose(returns(frame, t.symbol, day, entry), t.gross_bp,
                               atol=1e-8, rtol=2e-11, equal_nan=True)
    t = t.copy().reset_index(drop=True)
    t["issuer"] = [PAIRED_CLASSES.get((year, s), s) for s in t.symbol]
    for n in (7, 14):
        previous = day-pd.Timedelta(days=n)
        assert previous.dayofweek == 0 and previous.month == 12
        t[f"prior{n}_bp"] = returns(frame, t.symbol, previous, entry)
    return t


def plans(t, frame, group):
    day = t.date.iat[0]
    five = day.year == 2026
    last, decide, _ = ndx.clocks("drop", five)
    q = frame[frame.date.eq(day)].set_index("symbol", verify_integrity=True)
    order = t.copy()
    order["price"] = order.symbol.map(q[f"c{last}"])
    order["capacity"] = order.symbol.map(q[f"cap{decide}"])
    order["selected"] = choose(order, group).astype(int)
    return ndx.priced(order, q, five)


def choose(t, basket):
    if basket == "top_drop":
        return t.selected.eq(1)
    if basket in ("all_drop", "all_add"):
        return t.eligible.eq(1) & t.side.eq(basket.split("_")[1])
    raise ValueError(f"Unknown basket {basket}")


def account(t, frame, reference, due):
    d = t.date.iat[0]
    ix = DAYS.get_loc(d)
    scopes = ["base", "stress", "stock15"]+([] if d.year == 2026 else ["partial"])
    stats, orders = [], []
    for group in BASKETS:
        obs = plans(t, frame, group)
        n = len(obs)
        seats = 3 if group == "top_drop" else max(1, n)
        for scenario in scopes:
            book = replay_days(obs, seats, scenario, DAYS, np.array([ix]), due, uniform_tier="stock")
            row = book.daily.loc[d]
            assert row.orders == n and row.nav == row.settled == CASH
            tags = dict(date=d, basket=group, scenario=scenario)
            stats.append(dict(**tags, full=int(d in ndx.FULL), plans=n, seats=seats, filled=row.fills,
                              outages=book.trades.outage.sum(), gross_usd=book.trades.gross.sum(),
                              net_usd=row.pnl, costs_usd=book.trades.gross.sum()-row.pnl,
                              net_bp=1e4*row.ret))
            for r in book.trades.itertuples():
                audit = {field: getattr(r, field) for field in
                         "requested commission regulatory spread slip outage_cost gross_bp net_bp buy_pct sell_pct".split()}
                orders.append(dict(**tags, symbol=r.symbol, qty=r.qty, outage=r.outage, reason="filled",
                    entry_min=r.entry_min, exit_min=r.exit_min, notional=r.notional,
                    gross=r.gross, fees=r.gross-r.pnl, pnl=r.pnl, **audit))
            for r in book.missed.itertuples():
                orders.append(dict(**tags, symbol=r.symbol, qty=0, outage=0, reason=r.reason,
                    entry_min=r.entry_min, exit_min=np.nan, notional=0., gross=0., fees=0., pnl=0.))
            if group == "top_drop":
                ref = reference[reference.scenario.eq(scenario) & reference.date.eq(d)]
                assert set(ref.symbol) == {x.plan.symbol for x in obs} and len(ref) == n
                check = ref.loc[ref.reason.eq("filled")].set_index("symbol", verify_integrity=True)
                for r in book.trades.itertuples():
                    if r.symbol not in check.index:
                        continue
                    a = check.loc[r.symbol]
                    assert a.entry_min == r.entry_min and a.exit_min == r.exit_min
                    np.testing.assert_allclose([r.gross/r.qty, r.notional/r.qty],
                                               [a.gross/a.qty, a.notional/a.qty], rtol=1e-10)
    return stats, orders


def aggregate(dates):
    rows = []
    for name, g in [("2012-2025", dates[dates.date.dt.year.lt(2026)]),
                    ("2026", dates[dates.date.dt.year.eq(2026)])]:
        for (basket, scenario), x in g.groupby(["basket", "scenario"], sort=True):
            z = x.loc[x.full.eq(1)]
            y = z.net_bp
            rows.append(dict(period=name, basket=basket, scenario=scenario, batches=len(x),
                        comparable=len(z), active=z.filled.gt(0).sum(), plans=z.plans.sum(),
                        orders=z.filled.sum(), outages=z.outages.sum(), positive=y.gt(0).sum(),
                        mean_bp=y.mean(), median_bp=y.median(), ex_best_bp=y.drop(y.idxmax()).mean(),
                        mean_gross_bp=1e4*z.gross_usd.mean()/CASH,
                        mean_cost_bp=1e4*z.costs_usd.mean()/CASH))
    return pd.DataFrame(rows)


def run(root=OUT):
    dest = root/"test"
    ndx.ndx_io.run()
    roster = pd.read_csv(dest/"ndx_roster.csv", parse_dates=["date"], keep_default_na=False, na_values=[""])
    reference = pd.read_csv(dest/"ndx_orders.csv.gz", parse_dates=["date"])
    ref = reference[reference.clock.eq("drop") & reference.window.isin(["continuous", "recent"])]
    calendar = ndx.releases().groupby("year").published.first()
    due = DAYS.searchsorted([settle(d) for d in DAYS])
    panels, annual, days, trades = [], [], [], []
    for year, t in roster.loc[roster.clock.eq("drop")].groupby("year", sort=True):
        day = t.date.iat[0]
        assert day-pd.Timedelta(days=14) < calendar.at[year] < day-pd.Timedelta(days=7)
        frame = pd.read_parquet(ndx.ndx_io.path(year))
        panel = anchor(t, frame)
        panels.append(panel[["date", "symbol", "issuer", "side", "eligible"]+FIELDS])
        annual.append(analyze(panel))
        dates, orders = account(panel, frame, ref, due)
        days.extend(dates)
        trades.extend(orders)
    print("Reconciled", sum(map(len, panels)), "effective-day changes and all top-three control clocks")
    data = pd.DataFrame(days)
    for name, t in {"ndx_prior.csv": pd.concat(panels, ignore_index=True),
                    "ndx_paired.csv": pd.DataFrame(annual), "ndx_baskets.csv": data,
                    "ndx_basket_orders.csv.gz": pd.DataFrame(trades),
                    "ndx_basket_summary.csv": aggregate(data)}.items():
        publish(t, dest/name, precision="%.14g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
