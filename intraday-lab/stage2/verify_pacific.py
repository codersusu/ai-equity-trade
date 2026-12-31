"""Independent, offline reconstruction from the published Japanese and
Canadian ledgers. No imports from the simulators, cache or vendor loaders.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, read, agree

KEY = ["rule", "window", "date"]
PATH = ["rule", "window", "scenario"]
IDS = KEY+["symbol", "rank"]
VALUES = ["gross", "commission", "friction", "extra", "haircut", "pnl", "debit", "credit"]


def load(path):
    return pd.read_csv(path, dtype={"event": str, "file_id": str, "at": str}, float_precision="round_trip",
                       keep_default_na=False, na_values=[""], low_memory=False)


def disclosures(folder, plans, days):
    receipts = load(HOME/"tokyo_receipts.csv.gz")
    inputs = load(HOME/"tokyo_sources.csv")
    assert len(inputs) == 133 and inputs.sha256.str.fullmatch("[a-f0-9]{64}").all()
    assert len(receipts) == 3705 and receipts.file_id.is_unique
    monthly = inputs[inputs.group.eq("manifest")]
    assert len(monthly) == 80 and monthly.records.sum() == 19877
    cal = set(pd.to_datetime(monthly.key.str[:8]).dt.strftime("%Y-%m-%d"))
    f = days[days.window.isin(["morning", "lunch"])]
    assert len(f) == 174 and f.groupby("period").covered.sum().to_dict() == {"am": 72, "pm": 74}
    valid = f.date.isin(cal) & (f.prior.isin(cal) | f.period.eq("pm"))
    assert f.covered.eq(valid).all()
    links = load(folder/"tokyo_events.csv.gz")
    assert not links.duplicated(["period", "date", "symbol"]).any()
    assert len(links) == f.candidates.sum()
    events = links.merge(receipts.rename(columns={"at": "clock", "date": "news_day", "file_id": "event"}),
                         on=["news_day", "symbol", "event", "clock"], validate="one_to_one")
    assert len(events) == len(links)
    check = links.merge(f[["date", "period", "prior", "covered"]], validate="many_to_one")
    posted = check.news_day+" "+check.clock
    am = check.period.eq("am")
    assert check.covered.eq(1).all()
    assert posted[am].between(check.prior[am]+" 15:30", check.date[am]+" 08:45").all()
    assert posted[~am].between(check.date[~am]+" 11:30", check.date[~am]+" 12:15").all()
    joined = load(folder/"tokyo_official.csv.gz")
    assert len(joined) == 307 and joined.file_id.is_unique
    pub = load(HOME/"tokyo_december.csv.gz")
    assert len(joined.merge(pub, on=list(pub), validate="one_to_one")) == 307
    assert len(pub.merge(receipts, on=list(receipts))) == 240
    other = joined[joined.join_type.eq("right_only")]
    assert len(other) == 67 and other.in_panel.sum() == 12
    assert other[other.in_panel.eq(1)].prefix.value_counts().to_dict() == {"R": 8, "P": 3, "G": 1}

    indices = read(HOME/"tokyo_lists.csv")
    trade = indices[indices.group.eq("turnover")]
    assert len(indices) == 300 and indices.symbol.nunique() == 206
    for label, names in [("X.prime", trade[trade.market.eq("Prime")]),
                         ("X.turnover", trade), ("X.june", indices)]:
        assert plans.loc[plans.rule.eq(label), "symbol"].isin(names.symbol).all()
    assert plans.loc[plans.rule.str.endswith(".june"), "symbol"].isin(indices.symbol).all()
    assert plans.reference.ge(1500).all() and plans.dv.ge(75e6).all() and plans.liquidity.ge(3e9).all()
    assert plans.rv.ge(2).all() and plans.known_volume.gt(0).all()
    agree(plans.rv, plans.dv/plans.median15)
    assert plans.sort_values(KEY+["rv", "symbol"], ascending=[True]*3+[False, True])["rank"].tolist() == plans["rank"].tolist()
    news = plans[plans.rule.str.startswith("N.")].copy()
    news["period"] = np.where(news.window.isin(["morning", "delayed"]), "am", "pm")
    assert len(news.merge(links, on=["date", "symbol", "event", "news_day", "clock", "period"],
                          validate="many_to_one")) == len(news)
    for sign, bounds in [("up", (.02, .2)), ("down", (-.2, -.02))]:
        a = news[news.rule.str.startswith("N."+sign+".")]
        assert a.move.gt(0).all() and a.gap.between(*bounds).all()
    assert plans.loc[plans.rule.str.contains("break") | plans.rule.str.startswith("X."), "breakout"].all()
    if "initial_five" in plans:
        assert plans.loc[plans.breakout, "initial_five"].all()


def canadian(plans, days, direct=False):
    funds = read(HOME/"toronto_lists.csv")
    assert len(funds) == 14 and funds.symbol.is_unique and set(days.symbol) == set(funds.symbol)
    windows = ("open",) if direct else ("open", "delay")
    assert len(days) == 69*14*len(windows) and days.full.eq(0).sum() == 14*len(windows)
    assert set(days[days.full.eq(0)].date) == {"2026-12-24"}
    calendar = {"2026-"+x for x in ("09-30", "10-01", "10-02", "10-05", "10-30", "11-02", "11-03",
                                    "11-04", "11-30", "12-01", "12-02", "12-03")}
    if not direct:
        assert set(days[days.turn.eq(1)].date) == calendar
    assert plans.date.ne("2026-12-24").all()
    m = plans[plans.rule.str.startswith("M.")]
    assert m.date.isin(calendar).all() and m.rule.str[2:].add(".TO").eq(m.symbol).all()
    for window in windows:
        daily = days[days.window.eq(window) & days.full.eq(1)]
        a = plans[plans.window.eq(window)]
        for label in ([] if direct else ["M.XIU", "M.XQQ"]):
            eligible = daily["first"]
            take = daily.turn.eq(1) & eligible.eq(1) & daily.symbol.eq(label[2:]+".TO")
            assert set(daily[take].date) == set(a[a.rule.eq(label)].date)
        for group, rules in [(list(funds.symbol[:3]), ["B.3", "B.7", "B.14"]),
                             (["XMD.TO", "XIU.TO", "XCS.TO"], ["B.local"])]:
            seen = daily[daily.symbol.isin(group)].groupby("date").positive.sum()
            signals = set(seen[seen == 3].index)
            for label in rules:
                t = a[a.rule.eq(label)]
                assert set(t.date) == signals and t.move.gt(0).all()
                choices = group if label == "B.local" else list(funds.symbol[:int(label[2:])])
                assert t.symbol.isin(choices).all()
            if "B.3" in rules:
                ref = a[a.rule.eq("B.XIU")]
                assert ref.symbol.eq("XIU.TO").all()
                assert set(ref.date) == signals & set(daily[daily.symbol.eq("XIU.TO") & daily.end.eq(1)].date)
                table = a[a.rule.isin(rules)].pivot(index="date", columns="rule", values="move")
                if len(table):
                    assert (table["B.14"] >= table["B.7"]).all() and (table["B.7"] >= table["B.3"]).all()


def transactions(plans, orders, jp):
    assert not plans.duplicated(IDS).any() and not orders.duplicated(IDS+["scenario"]).any()
    assert orders.groupby(IDS).size().eq(5).all() and len(orders) == 5*len(plans)
    o = orders.merge(plans, on=IDS, validate="many_to_one")
    assert len(o) == len(orders)
    q = o.filled
    partial = o.scenario.eq("joint")
    assert (o.lot == np.where(jp | o.scenario.eq("lot"), 100, 1)).all()
    assert (q % o.lot).eq(0).all() and (q <= o.planned).all()
    assert (o.planned <= o.known_volume.fillna(0)*.01).all()
    assert q.eq(0).eq(o.status.isin(["capacity", "missing_entry", "budget", "size"])).all()
    assert (o.planned.eq(0) == o.status.eq("size")).all()
    anchor = o.late.where(partial, o.buy)
    assert (o.status.eq("missing_entry") == (anchor.isna() & o.planned.gt(0))).all()
    assert o.loc[o.filled.eq(0), VALUES].eq(0).all().all()
    actual = q.gt(0)
    a = o.loc[actual]
    agree(a.entry_price, anchor.loc[actual])
    agree(a.entry_volume, a.late_v.where(a.scenario.eq("joint"), a.buy_v))
    rate = a.scenario.map({"base": 4, "stress": 10, "free": 0, "tick": 4, "joint": 10} if jp
                          else {"base": 3, "lot": 3, "free": 0, "stress": 8, "joint": 8})
    assert rate.notna().all()
    jointly = a.scenario.eq("joint")
    q = a.filled
    scale = np.minimum(a.planned, (a.entry_volume*.01/a.lot).apply(np.floor)*a.lot)
    agree(q, scale.where(jointly, a.planned))
    agree(a.entry_over, (q > .01*a.entry_volume).astype(int))
    agree(a.exit_over, (q > .01*a.exit_volume).astype(int))
    price = a.end.where(jointly | a.sell.isna(), a.sell)
    assert price.isna().eq(a.unresolved.eq(1)).all()
    agree(a.exit_price, price.fillna(a["last"]))
    agree(a.exit_volume, a.end_v.where(jointly | a.sell.isna(), a.sell_v))
    agree(a.postponed, ((~jointly) & a.sell.isna() & a.end.notna()).astype(int))
    extra = a.exit_price*.001*a.exit_over*jointly
    penalty = np.maximum(.005*a.exit_price, jointly*(a.exit_price-.95*a.entry_price))*a.unresolved
    agree(extra*q, a.extra)
    agree(penalty*q, a.haircut)
    raw = []
    fees = []
    for side, sign in ((a.entry_price, 1), (a.exit_price, -1)):
        impact = rate*side/10000
        if jp:
            steps = pd.cut(side, [0, 3e3, 5e3, 3e4, 5e4, 3e5, 5e5, 3e6, 5e6, 3e7, 5e7, np.inf],
                           labels=[1, 5, 10, 50, 100, 500, 1000, 5000, 10000, 50000, 100000]).astype(float)
            impact = impact.where(~a.scenario.isin(["joint", "tick"]), np.maximum(impact, steps))
        raw.append(q*impact)
        value = q*(side+sign*impact-(extra+penalty if sign == -1 else 0))
        if jp:
            fee = np.ceil(np.maximum(80., value*.0008)*1.1-1.e-10)
        else:
            fee = np.ceil(np.minimum(.005*value, np.maximum(1., q*.01))*100-1.e-10)/100
        fee = fee.where(a.scenario.ne("free"), 0.)
        fees.append(fee)
        agree(value+sign*fee, a.debit if sign == 1 else a.credit)
    agree(a.commission, sum(fees))
    agree(a.friction, sum(raw))
    agree(a.gross, q*(a.exit_price-a.entry_price))
    agree(a.pnl, a.credit-a.debit)
    agree(a.pnl, a.gross-a.commission-a.friction-a.extra-a.haircut)


def portfolios(root, name):
    def get(label):
        suffix = ".csv" if label == "summary" else ".csv.gz"
        return load(root/(name+"_"+label+suffix))

    p, e, d, o, a, s = [get(x) for x in ("plans", "eligible", "days", "orders", "accounts", "summary")]
    jp = name in ("tokyo", "direct_jp")
    direct = name.startswith("direct_")
    n, initial, seats = (87, 4500000., 3) if jp else (69, 40000., 1)
    expected_paths = {"tokyo": 160, "toronto": 70, "direct_jp": 80, "direct_ca": 25}
    assert len(s) == expected_paths[name] and s.sessions.eq(n).all()
    assert len(a) == n*len(s) == len(e)*5 and a.date.nunique() == n
    assert not a.duplicated(PATH+["date"]).any() and not s.duplicated(PATH).any()
    assert not e.duplicated(KEY).any()
    counts = p.groupby(KEY).size()
    expected = e.set_index(KEY).eligible.clip(upper=seats)
    assert counts.reindex(expected.index, fill_value=0).eq(expected).all()
    assert p["rank"].eq(p.groupby(KEY).cumcount()+1).all()
    if jp:
        disclosures(root, p, d)
    else:
        canadian(p, d, direct)
    if direct:
        u = get("sources")
        assert u.direct.eq(u.both+u.direct_only).all() and u.five.eq(u.both+u.five_only).all()
        assert len(u) == (174 if jp else 136)
        assert u.securities.eq(3863 if jp else 14).all()
        for measure in ("open", "close"):
            total = u[measure+"_pairs"]
            assert (total <= u.direct).all() and (total >= u.both).all()
            assert (total >= u[measure+"_10bp"]+u[measure+"_identical"]).all()
        prev = load(root/("tokyo_plans.csv.gz" if jp else "toronto_plans.csv.gz"))
        match = load(root/(name+"_overlap.csv"))
        assert len(match)*5 == len(s)*2
        for row in match.itertuples():
            earlier = prev[prev.rule.eq(row.rule) & prev.window.eq(row.reference)]
            current = p[p.rule.eq(row.rule) & p.window.eq(row.window)]
            new = set(zip(current.date, current.symbol))
            old = set(zip(earlier.date, earlier.symbol))
            assert len(new) == row.direct and len(old) == row.components
            assert len(old & new) == row.shared and len(new | old) == row.union
    transactions(p, o, jp)
    ledger = o.groupby(PATH+["date"])[["pnl", "debit", "credit"]].sum()
    ref = a.set_index(PATH+["date"])
    agree(ledger.reindex(ref.index, fill_value=0), ref[["pnl", "debit", "credit"]])
    assert (a.debit <= a.settled+1.e-7).all()
    joined = o.merge(p[IDS+["reference", "known_volume"]], on=IDS).merge(a[PATH+["date", "settled"]], on=PATH+["date"])
    wish = np.minimum(.9*(joined.settled/seats)/joined.reference, .01*joined.known_volume.fillna(0))
    agree(joined.planned, np.floor(wish/joined.lot)*joined.lot)
    assert (joined.debit <= joined.settled/seats+1.e-6).all()
    b = a.sort_values("date").groupby(PATH)
    agree(a.nav, (initial+b.pnl.cumsum()-b.obj.pnl).reindex(a.index))
    outstanding = b.credit.shift(1).fillna(0.).reindex(a.index) if jp else 0
    agree(a.settled, a.nav-outstanding)
    agree(a.ret, a.pnl/a.nav)
    t = o[o.filled.gt(0)].groupby(PATH)
    totals = s.set_index(PATH)
    for field in ("gross", "commission", "friction", "extra", "haircut", "pnl", "entry_over",
                  "exit_over", "unresolved", "postponed", "planned", "filled"):
        agree(o.groupby(PATH)[field].sum().reindex(totals.index, fill_value=0), totals[field])
    agree(t.size().reindex(totals.index, fill_value=0), totals.trades)
    agree(t.date.nunique().reindex(totals.index, fill_value=0), totals.active)
    agree(t.symbol.nunique().reindex(totals.index, fill_value=0), totals.symbols)
    agree(totals.pnl/initial*100, totals.total_pct)
    best = o[o.filled.gt(0)].groupby(PATH+["symbol"]).pnl.sum().groupby(level=[0, 1, 2]).max()
    agree(best.reindex(totals.index, fill_value=0), totals.best_pnl)
    agree(totals.ex_symbol_pnl, totals.pnl-totals.best_pnl)
    for key, x in b:
        h = totals.loc[key]
        r = x.ret.to_numpy()
        w = np.r_[1., np.cumprod(1.+r)]
        dd = (w/np.maximum.accumulate(w)-1).min()*100
        agree(dd, h.max_dd_pct)
        for k, gross in [(1, h.ex_top_pct), (5, h.ex_five_pct)]:
            agree((np.prod(1+np.sort(r)[:-k])-1)*100, gross)
    print(name, len(s), "independent accounts,", len(p), "plans,", len(a), "account-days")


def run(root):
    p = read(HOME/"pacific_inputs.csv")
    assert len(p) == 4 and p.sha256.str.fullmatch("[0-9a-f]{64}").all()
    assert p.panel_sha256.str.fullmatch("[0-9a-f]{64}").all()
    assert p.groupby("market").tickers.first().to_dict() == {"ca": 14, "jp": 3863}
    assert p.groupby("market").crc_ok.first().to_dict() == {"ca": 3755, "jp": 3870}
    assert p.kept.le(p.regular).all() and p.regular.le(p.raw).all()
    for name in ("tokyo", "toronto"):
        portfolios(root/"test", name)
    if (root/"test/direct_jp_summary.csv").exists():
        m = read(HOME/"direct_open_inputs.csv")
        assert len(m) == 5 and m.sha256.str.fullmatch("[0-9a-f]{64}").all()
        for r in m[m.part.ne("direct")].itertuples():
            a = p[p.market.eq(r.market) & p.part.eq(r.part)].iloc[0]
            assert (r.sha256, r.offset, r.bytes) == (a.sha256, a.offset, a.bytes)
        for name in ("direct_jp", "direct_ca"):
            portfolios(root/"test", name)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    run(cli.parse_args().out)
