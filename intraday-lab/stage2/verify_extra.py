"""Offline cross-checks of auxiliary tables against published primary ledgers.

No research, execution, or data-loader imports. No internet, no local data
cache. Uses the released csv files to make derived tables easier to audit.
"""
from pathlib import Path
import argparse
import json

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent


def read(path):
    return pd.read_csv(path, low_memory=False, keep_default_na=False, na_values=[""], float_precision="round_trip")


def agree(x, y, err=2e-6):
    np.testing.assert_allclose(x, y, rtol=2e-8, atol=err, equal_nan=True)


def check_files(root):
    checks = ["source", "period", "part"]
    early = read(root/"validate/audit/files.csv").set_index(checks)
    late = read(root/"test/audit/files.csv").set_index(checks)
    pd.testing.assert_frame_equal(early, late.loc[early.index])
    assert len(early) == 97*4 + 37*2 + 44 and len(late) == 136*4+50*2+57
    data = read(HOME/"hf_inputs.csv").set_index("file")
    bars = read(HOME/"minute_audit.csv").set_index("month")
    reduced = read(HOME/"cache_inputs.csv").set_index("file")
    sec = {g: read(HOME/(g+"_inputs.csv")).set_index("quarter") for g in ("insider", "financial")}
    for row in late.reset_index().itertuples():
        g, date, cut = row.source, row.period, row.part
        if g == "minute":
            assert row.raw_sha256 == data.at["finn-"+date+".parquet", "sha256"]
            assert row.reduced_sha256 == bars.at[date, cut+"_sha256"]
        else:
            assert row.raw_sha256 == sec[g].at[date, "sha256"]
            folder = "inside" if g == "insider" else "statements"
            assert row.reduced_sha256 == reduced.at[f"{folder}/{date}-{cut}.csv.gz", "sha256"]
    pin = read(HOME/"print_inputs.csv").set_index("file")
    trf = read(root/"test/trf_files.csv").set_index("file")
    assert len(pin) == len(trf) == 39
    for f in ("sha256", "url", "bytes", "rows"):
        pd.testing.assert_series_equal(trf[f], pin[f])
    official = HOME/"results"
    meta = json.loads((official/"owner_meta.json").read_text())
    review = read(HOME/"owner_review.csv")
    assert review.accession.is_unique
    assert len(review) == meta["exceptions"]+meta["targets"]-meta["matched"]
    assert review.matches.eq(1).sum() == meta["exceptions"]
    assert review.loc[review.review.eq("page"), "accepted_et"].notna().all()
    assert review.loc[review.accepted_et.isna(), "review"].isin(["unavailable", "http_404"]).all()
    cut = read(official/"form4_cutoff.csv")
    assert cut.accession.is_unique and cut.status.eq("ok").all()
    assert cut.bulk_usd.between(99900., 100100.).all()
    for col in ["bulk", "xml"]:
        assert cut[col+"_usd"].ge(100000.).eq(cut[col+"_include"]).all()
    print("Verified raw and reduced input references, timing exceptions and filing thresholds")


def study_period(root, w):
    phase = "test" if w == "test" else "validate"
    folder = root/phase/w
    trades = read(folder/"trades.csv.gz")
    data = read(folder/"daily.csv.gz").set_index("date").filter(regex="/base$")
    data.columns = data.columns.str.split("/").str[0]
    primary = read(root/phase/"summary.csv")
    metrics = primary[primary.window.eq(w) & primary.scenario.eq("base")].set_index("rule")
    card = read(root/"test/scorecard.csv").set_index("rule").loc[metrics.index]
    att = read(root/"test/account_attribution.csv")
    f = att[att.window.eq(w)].set_index("rule").loc[metrics.index]
    agree(f.original_pct, metrics.total_pct)
    agree(f.orders, 2*metrics.trades)
    agree(f.commission_usd, metrics.commission_usd)
    agree(f.minimum_usd+f.per_share_usd, f.commission_usd)
    agree(f.all_costs_usd, metrics.costs_usd)
    # Nearly all study securities exceed 50 cents at execution. For those
    # positions, the cent-rounded per-share amount equals ceil(q/2) cents.
    independent = np.maximum(0., trades.commission-2*np.ceil(trades.qty/2)/100)
    subtotal = independent.groupby(trades.rule).sum().reindex(f.index, fill_value=0.)
    agree(subtotal, f.minimum_usd)
    assert (f.without_minimum_pct >= f.original_pct-1e-8).all()
    assert (f.without_minimum_pct <= f.without_commission_pct+1e-8).all()
    eps = read(root/"test/eps_precision.csv").set_index("window")
    agree(eps.at[w, "trades_planned"], metrics.at["N.eps", "signals"])
    agree(eps.at[w, "original_pct"], metrics.at["N.eps", "total_pct"])
    key = "validation" if w == "validate" else w
    agree(metrics.total_pct, card[key+"_pct"])
    t = root/"test"
    if w == "test":
        for col in ["active", "trades", "unresolved", "sharpe", "cagr_pct", "mean_exposure_pct", "net_usd"]:
            agree(card[col], metrics[col])
        gates = read(t/"test/admission.csv").set_index("rule").loc[metrics.index]
        np.testing.assert_array_equal(card.passed, gates.passed)
        np.testing.assert_array_equal(card.failed_checks.isna(), gates.passed.eq(1))
        retail = read(t/"retail.csv").set_index("rule").loc[metrics.index]
        agree(retail.pnl_usd, metrics.net_usd)
        agree(retail.monthly_net_usd*39, metrics.net_usd, 1e-4)
        exposure = trades[["buy_pct", "sell_pct"]].max(axis=1)
        check = exposure.gt(1).groupby(trades.rule).sum()
        agree(retail.one_pct_either, check.reindex(metrics.index, fill_value=0))
        agree(metrics.total_pct, read(t/"spread_replacement.csv").set_index("rule").loc[
             metrics.index, "full_charge_pct"])
    size = read(t/"size_daily.csv.gz").set_index("date").loc[data.index]
    summaries = read(t/"size_composition.csv")
    match = summaries[summaries.window.eq(w)].set_index("pool").loc[size.columns]
    agree(size.mean()*1e4, match.net_day_bp)
    agree(match.gross_day_bp-match.cost_day_bp, match.net_day_bp)
    for k in ("3", "39"):
        agree(size["B.list."+k], size["B.draw."+k], 1e-14)
    pair = read(t/"pool_effect.csv")
    pair = pair[pair.window.eq(w) & pair.group.eq("all")]
    assert len(pair) == 29
    for row in pair.itertuples():
        a, b = row.pair.split(" vs ")
        diff = 1e4*(data[a]-data[b])
        agree(diff.mean(), row.mean_net_delta_bp)
        agree(diff.sum(), row.sum_gross_delta_bp-row.sum_extra_cost_bp, 1e-4)
    links = read(t/"stock_links.csv.gz")
    links = links[links.window.eq(w)].copy()
    levels = ["rule", "date", "symbol"]
    stock = trades[trades.rule.str.startswith(("X.", "N.")) | trades.rule.isin(["P.add", "P.drop"])]
    assert not links.duplicated(levels).any() and len(stock) == len(links)
    joined = links.merge(stock, on=levels, validate="1:1")
    assert len(joined) == len(stock)
    assert joined.loc[joined.rule.eq("X.ex"), "sp"].eq(False).all()
    assert joined.loc[joined.rule.isin(["X.100", "X.sp"]), "sp"].all()
    assert joined.loc[joined.rule.str.startswith("N."), "event"].notna().all()
    dates = read(t/"industry_pairs.csv.gz")
    dates = dates[dates.window.eq(w)]
    assert len(dates) == stock.rule.str.startswith(("X.", "N.")).sum()
    assert not dates.duplicated(levels).any() and not dates.symbol.eq(dates.peer).any()
    assert dates.loc[dates.same_bucket.eq(0), "gross_delta"].isna().all()
    industry = read(t/"industry_matches.csv")
    for row in industry[industry.window.eq(w)].itertuples():
        sub = dates[dates.rule.eq(row.rule)]
        assert sub.gross_delta.count() == row.pairs
        mean = sub.groupby("date").gross_delta.mean().dropna()
        agree(mean.mean(), row.gross_delta_bp)
    print(w, len(data), "dates,", len(trades), "trades,", len(stock), "issuer rows checked")
    return trades


def check_clocks(root, trades):
    t = root/"test"
    match = read(t/"trf_same.csv.gz")
    keys = ["rule", "date", "symbol"]
    complete = trades[trades.outage.eq(0)]
    linked = complete.merge(match, on=keys, validate="1:1", suffixes=("", "_trf"))
    assert len(linked) == len(complete) == len(match)
    agree(linked.qty, linked.qty_trf)
    agree(linked.base_gross_bp, linked.gross_bp)
    agree(linked.base_pnl, linked.pnl)
    valid = linked.entry_lag.notna() & linked.exit_lag.notna()
    np.testing.assert_array_equal(linked.gross_delta_bp.notna(), valid)
    adjusted = (1+linked.gross_bp/10000)*(1+linked.sell_delta_bp/10000)/(1+linked.buy_delta_bp/10000)
    agree((adjusted-1)*10000-linked.gross_bp, linked.gross_delta_bp)
    assert linked.enough12.le(linked.enough60).all()
    normal = read(t/"trf_match.csv").query('shift == "same"')
    for row in normal.itertuples():
        sample = linked[linked.rule.eq(row.rule)]
        paired = sample[sample.gross_delta_bp.notna()]
        assert len(sample) == row.orders and len(paired) == row.both
        agree(paired.pnl.sum(min_count=1), row.matched_base_usd, 1e-5)
        agree(paired.replaces_usd.sum(min_count=1), row.replaced_usd, 1e-5)
    ext = read(t/"extension_events.csv.gz")
    assert not ext.duplicated(keys).any() and ext.date.max() <= "2026-11-30"
    assert ext.period.eq("extension").eq(ext.date.gt("2026-03-31")).all()
    for row in read(t/"extension_marks.csv").itertuples():
        sample = ext[ext.period.eq(row.period) & ext.rule.eq(row.rule)]
        assert row.legs == len(sample) and row.events == sample.date.nunique()
        assert row.both_prints == sample.trf_bp.count()
        agree(sample.trf_bp.mean(), row.trf_mean_bp)
        agree(sample.hourly_bp.mean(), row.hourly_bp)
    print("External clock and markout arithmetic checked")


def check_validation_trf(root):
    trips = read(root/"validation_tape_trips.csv.gz")
    report = read(root/"validation_tape.csv")
    pin = read(HOME/"validation_print_inputs.csv")
    assert pin.file.nunique() == len(pin) == 37 and pin.orders.sum() == len(trips)
    keys = ["window", "date", "rule", "symbol"]
    parts = []
    for w in ["develop", "validate"]:
        sample = read(root/"validate"/w/"trades.csv.gz")
        parts.append((sample[sample.outage.eq(1)] if w == "develop" else sample).assign(window=w))
    t = pd.concat(parts, ignore_index=True)
    paired = t.merge(trips, on=keys, suffixes=("_base", ""), validate="1:1")
    assert len(paired) == len(t) == len(trips)
    for k in ["pnl", "outage", "gross_bp", "contribution"]:
        agree(paired[k], paired[k+"_base"])
    assert paired.exit_checked.eq(paired.exit_min.where(paired.outage.eq(0), paired.exit_plan)).all()
    assert paired.exit_lag.notna().eq(paired.exit_only_usd.notna()).all()
    assert paired.entry_lag.notna().mul(paired.exit_lag.notna()).eq(paired.replaced_usd.notna()).all()
    assert paired.enough12.le(paired.enough60).all() and paired.enough60.le(paired.exit_qty_met).all()
    for a in report.itertuples():
        x = trips[trips.rule.eq(a.rule) & trips.window.eq(a.window)]
        if a.subset == "best5":
            x = x.nlargest(5, "contribution")
        elif a.subset == "worst5":
            x = x.nsmallest(5, "contribution")
        elif a.subset == "unpriced":
            x = x[x.outage == 1]
        else:
            assert a.subset == "all"
        assert a.trips == len(x) and a.exits == x.exit_lag.count() and a.paired == x.replaced_usd.count()
        agree(a.base_usd, x.pnl.sum(), .0002)
        agree(a.alternative_usd, x.replaced_usd.sum(min_count=1), .0002)
        agree(a.replaced_exit_delta_usd, (x.exit_only_usd-x.pnl).sum(min_count=1), .0002)
    print("Verified validation tape comparisons", len(t))


def check_midas(root):
    from verify_stage import metrics, adjust, resample
    f = root/"test"
    source = read(HOME/"midas_inputs.csv").set_index("quarter")
    assert len(source) == 50 and source.index.is_unique
    roster = read(f/"midas_rosters.csv")
    assert len(roster) == 135*2
    for row in roster.itertuples():
        q = pd.Period(row.month, "M").asfreq("Q")
        assert str(q-3) == row.source_quarter and row.roster_date == source.at[str(q-3), "last"]
        assert row.listed <= source.at[str(q-3), "usable_last"]
        assert row.signals <= row.candidates <= row.opening <= row.liquid <= row.listed*row.sessions
    primary = read(f/"midas_daily.csv.gz").set_index("date")
    summary = read(f/"midas_accounts.csv")
    trades = read(f/"midas_trades.csv.gz")
    missed = read(f/"midas_missed.csv")
    prefix = read(root/"midas_prefix.csv").set_index("rule")
    keys = ["date", "symbol", "rule", "window"]
    labels = read(f/"midas_class.csv.gz")
    assert not labels.duplicated(keys).any()
    assert (pd.to_datetime(labels.later)-pd.to_datetime(labels.date)).dt.days.between(175, 185).all()
    bridge = read(f/"midas_effect.csv")
    names = {"X.midas": "X.sec", "X.midas_ex": "X.ex"}
    assert len(summary) == 72 and len(bridge) == 18
    for w in ["develop", "validate", "test"]:
        folder = root/("test" if w == "test" else "validate")/w
        old = read(folder/"daily.csv.gz").set_index("date")
        new = primary.loc[primary.window.eq(w)].drop(columns="window")
        assert new.index.equals(old.index) and new.shape[1] == 24
        outcomes = summary.loc[summary.window.eq(w)].copy()
        outcomes.index = outcomes.rule+"/"+outcomes.scenario
        indexed = new.copy()
        indexed.index = pd.DatetimeIndex(indexed.index)
        metrics(indexed, outcomes)
        base = outcomes[outcomes.scenario.eq("base")].set_index("rule")
        for rule, ref in names.items():
            b = trades[trades.window.eq(w) & trades.rule.eq(rule)]
            assert len(b) == base.loc[rule, "trades"]
            assert (missed.window.eq(w) & missed.rule.eq(rule)).sum() == base.loc[rule, "missed"]
            assert len(labels[labels.window.eq(w) & labels.rule.eq(rule)]) == len(b)
            r = new[rule+"/base"]
            agree(b.groupby("date").contribution.sum().reindex(r.index, fill_value=0.), r)
            agree(b.pnl.sum(), base.loc[rule, "net_usd"], .0005)
            if w != "test":
                col = "base_develop_pct" if w == "develop" else "base_validation_pct"
                agree(base.loc[rule, "total_pct"], prefix.loc[rule, col])
            effect = bridge.loc[bridge.window.eq(w) & bridge.rule.eq(rule)]
            assert len(effect) == 3 and set(effect.type) == {"same_fill", "new_fill", "lost_fill"}
            agree(effect.difference_bp.sum(), (r-old[ref+"/base"]).sum()*1e4, .0001)
    extra = {k: new[k+"/base"] for k in names}
    extra.update({f"{k} vs {v}": extra[k]-old[v+"/base"] for k, v in names.items()})
    combined = pd.DataFrame(extra)
    for col, block in (("p", 20), ("p5", 5), ("p60", 60)):
        p, _ = resample(combined.values, block)
        checks = pd.Series(p, index=combined.columns)
        for group, source_name in [(200, "inference"), (31, "paired")]:
            identity = ["family", "rule"]
            data = read(f/f"midas_{group}.csv").set_index(identity)
            reference = read(f/"test"/f"{source_name}.csv").set_index(identity)
            assert len(data) == group and data.index.is_unique
            agree(data.loc[reference.index, col], reference[col])
            rest = data.index.difference(reference.index)
            assert len(rest) == 2
            agree(data.loc[rest, col], checks.loc[rest.get_level_values("rule")])
            agree(data[f"{col}_holm_{group}"], adjust(data[col].to_numpy()))
    print("Verified two additional stock pools, their clocks, attributions and inference")


def check_ranking(root):
    from verify_stage import adjust, resample
    f = root/"test"
    t = read(f/"rank_events.csv.gz")
    r = read(f/"rank_daily.csv.gz").set_index("date")
    summary = read(f/"rank_summary.csv")
    assert len(summary) == 27 and not t.duplicated(["rule", "date"]).any()
    assert not r.index.duplicated().any() and r.index.is_monotonic_increasing
    assert t.candidates.ge(1).all()
    sizes = np.where(t.rule.str.startswith("B."), 1, 3)
    agree(t.rank_selected, np.minimum(t.candidates, sizes))
    agree(t.draw_selected, t.rank_selected)
    np.testing.assert_array_equal(t.alternative, (t.candidates > sizes).astype(int))
    for group in ["rank", "draw"]:
        agree(t[group+"_gross"]-t[group+"_cost"], t[group+"_pnl"])
        assert (t[group+"_fills"] <= t[group+"_selected"]+1e-8).all()
    no = t.alternative.eq(0)
    agree(t.loc[no, "rank_pnl"], t.loc[no, "draw_pnl"])
    t["increment"] = (t.rank_pnl-t.draw_pnl)/30_000.
    pivot = t.pivot(index="date", columns="rule", values="increment")
    agree(pivot.reindex(index=r.index, columns=r.columns).fillna(0.), r)
    base = read(f/"size_daily.csv.gz").set_index("date")
    assert base.index.equals(r.index)
    winners = t.pivot(index="date", columns="rule", values="rank_pnl").reindex(r.index).fillna(0.)/30_000.
    for number in [3, 12, 30, 39]:
        agree(winners[f"B.{number}"], base[f"B.list.{number}"])
    agree(winners["X.sec"], base["X.eligible.full"])
    agree(winners["X.ex"], base["X.out.full"])
    for w in ["develop", "validate", "test"]:
        folder = root/("test" if w == "test" else "validate")/w
        universe = read(folder/"daily.csv.gz").date
        baseline = read(folder.parent/"summary.csv")
        filled = baseline[baseline.window.eq(w) & baseline.scenario.eq("base")].set_index("rule")
        audited = summary[summary.window.eq(w)].set_index("rule").loc[r.columns]
        agree(r.loc[universe].mean(0)*10000, audited.delta_bp)
        agree(audited.ranked_day_bp-audited.random_day_bp, audited.delta_bp)
        agree(audited.gross_delta_bp-audited.cost_delta_bp, audited.delta_bp)
        agree(audited.signals, filled.loc[r.columns, "signals"])
    family = read(f/"pool_family.csv")
    assert family.groupby("kind").size().to_dict() == {"pool": 31, "rank": 9, "size": 10}
    agree(family.p_holm_50, adjust(family.p.to_numpy()))
    prior = read(f/"midas_31.csv").set_index("rule")
    agree(prior.p, family.set_index("rule").loc[prior.index, "p"])
    vectors = {k+" vs draw": r.loc[universe, k] for k in r}
    for row in read(f/"size_contrasts.csv").query('window == "test"').itertuples():
        vectors[row.alternative+" vs "+row.reference] = (
            base.loc[universe, row.alternative]-base.loc[universe, row.reference])
    data = pd.DataFrame(vectors)
    assert data.shape == (len(universe), 19)
    stats = family.set_index("rule").loc[data.columns]
    agree(stats.daily_bp, data.mean(0)*10000.)
    p, _ = resample(data.values, 20)
    agree(p, stats.p)
    print("Verified ranking controls and 50 paired comparisons")


def check_group_tests(root):
    from verify_stage import adjust, resample
    folder = root/"test"
    members = read(root/"leadership_groups.csv")
    assert len(members) == 2*156 and not members.duplicated(["sort_period", "rule"]).any()
    keys = ["outcome", "sort_period", "family"]
    results = read(folder/"leadership_tests.csv")
    x = read(folder/"leadership_costs.csv")
    facts = read(folder/"leadership.csv").set_index(keys+["sample"])
    for col in ["commission", "regulatory", "spread", "slip", "outage_cost"]:
        assert (x[col] >= 0).all()
    agree(x.gross-x.net, x[["commission", "regulatory", "spread", "slip", "outage_cost"]].sum(1))
    for (period, family), group in members.groupby(["sort_period", "family"]):
        scores = read(root/"validate"/period/"single.csv").set_index("rule")
        chosen = scores.loc[group.rule]
        ranks = group.set_index("rule")
        order = sorted((s for s in chosen.index if chosen.at[s, "active"] >= 20
                        and np.isfinite(chosen.at[s, "sharpe"])), key=lambda s: (-chosen.at[s, "sharpe"], s))
        m = len(order)//3
        assert group.rule.str.startswith(family+".").all() and len(group) == 39
        agree(ranks.loc[order, "prior_rank"], np.arange(len(order))+1)
        for k, roster in [("top", order[:m]), ("bottom", order[-m:]), ("middle", order[m:-m]),
                          ("excluded", set(chosen.index)-set(order))]:
            assert set(group.loc[group["sample"].eq(k), "rule"]) == set(roster)
    for w in ["validate", "test"]:
        daily = read(root/w/w/"single_daily.csv.gz").set_index("date")
        detail = x[x.outcome.eq(w)].set_index("rule").loc[daily.columns]
        agree(detail.net, daily.mean()*10000)
        tests, expected = [], []
        subset = results[results.outcome.eq(w)]
        assert len(subset) == (8 if w == "validate" else 16)
        for (outcome, period, family), t in subset.groupby(keys):
            prior = members[members.sort_period.eq(period) & members.family.eq(family)]
            values = {}
            for sample, z in prior.groupby("sample"):
                actual = facts.loc[(w, period, family, sample)]
                chosen = daily[z.rule]
                values[sample] = chosen.sum(1)/len(z)
                assert actual.accounts == len(z)
                assert actual.positive == (chosen.add(1).prod(0) > 1).sum()
                agree((chosen.add(1).prod(0).pow(252/len(chosen))-1).mean()*100,
                      actual.mean_account_cagr_pct)
                agree(actual.daily_net_bp, values[sample].mean()*10000)
                agree(actual.gross_bp, detail.loc[z.rule, "gross"].mean())
            for label, series in [("top", values["top"]),
                                  ("top_minus_bottom", values["top"]-values["bottom"])]:
                tests.append(t[t.contrast.eq(label)].iloc[0])
                expected.append(series.to_numpy())
        d = pd.DataFrame(tests)
        series = np.column_stack(expected)
        p, (lo, hi) = resample(series, 20)
        agree(series.mean(0)*10000., d.daily_bp)
        agree(p, d.p)
        agree(lo, d.low_bp)
        agree(hi, d.high_bp)
        if w == "test":
            agree(adjust(p), d.holm_16)
            joint = read(folder/"pool_family_66.csv").set_index("rule")
            assert len(joint) == 66
            original = read(folder/"pool_family.csv").set_index("rule")
            agree(original.p, joint.loc[original.index].p)
            agree(joint.holm_66, adjust(joint.p.values))
            ix = d.family+"."+d.sort_period+"."+d.contrast
            agree(joint.loc[ix].p, p)
            agree(joint.loc[ix].holm_66, d.holm_66)
        else:
            assert d.holm_16.isna().all()
    print("Verified earlier cohorts and 66 related tests")


def check_index(root):
    report = read(root/"index_alignment.csv")
    tags = ["source_row", "symbol", "side", "flow_date", "effective_open"]
    notices = read(HOME/"index_inputs.csv")
    pd.testing.assert_frame_equal(report[tags], notices.loc[notices.status.eq("in_scope"), tags]
                                  .reset_index(drop=True))
    ok = report.member_on_flow.eq(report.side.eq("drop")) & report.member_after.eq(report.side.eq("add"))
    assert ok.equals(report.agrees) and len(report) == 315 and ok.sum() == 313
    changes = read(root/"index_recheck.csv").fillna("")
    assert changes.rule.nunique() == 3 and changes.date.nunique() == 42
    assert len(changes) == 126 and not changes.duplicated(["date", "rule"]).any()
    assert changes.reordered.eq(changes.before.ne(changes.after)).all()
    assert changes.changed_names.eq([set(a.split("|")) != set(b.split("|"))
                                      for a, b in zip(changes.before, changes.after, strict=True)]).all()
    print("Verified S&P 500 membership reconciliation")


def check_missing_exits(root):
    folder = root/"test"
    detail = read(folder/"unconfirmed_exits.csv")
    segments = []
    for window in ["develop", "validate", "test"]:
        trades = read(root/("test" if window == "test" else "validate")/window/"trades.csv.gz")
        segments.append(trades[trades.outage.eq(1)])
    main = pd.concat(segments, ignore_index=True)
    keys = ["window", "date", "symbol", "rule"]
    paired = main.merge(detail, on=keys, validate="1:1", suffixes=("_base", ""))
    assert len(paired) == len(detail) == len(main)
    agree(paired.pnl, paired.pnl_base)
    agree(paired.exit_plan, paired.exit_plan_base)
    assert paired.exit_min.eq(390).all()
    assert paired.core_missing.isin([0, 1, 2, 3]).all()
    assert paired.exit_lag.dropna().between(0., 59.).all()
    assert paired.exit_lag.notna().equals(paired.exit_only_usd.notna())
    assert (paired.exit_qty_met.le(paired.exit_lag.notna().astype(int))).all()
    assert paired.estimated_gap_pct.isna().equals(paired.gap_usd.isna())
    assert (paired.next_session.isna() | paired.next_session.gt(paired.date)).all()
    # Full base model mark is charged exactly 50bp before the outage stress.
    mark = paired.outage_cost/.005
    agree(mark*paired.estimated_gap_pct/100., paired.gap_usd)
    t = read(folder/"exit_risk.csv").set_index(["window", "rule"])
    assert len(t) == paired.groupby(["window", "rule"]).ngroups
    for key, g in paired.groupby(["window", "rule"]):
        r = t.loc[key]
        agree([len(g), g.date.nunique(), g.core_missing.eq(3).sum(), g.exit_lag.notna().sum(),
               g.exit_qty_met.sum(), g.estimated_gap_pct.count(), g.estimated_gap_pct.lt(-2).sum()],
              [r.unconfirmed, r.dates, r.core_all_missing, r.other_exit,
               r.sufficient, r.gap_observations, r.gap_lt_minus_2])
        agree((g.exit_only_usd-g.pnl).sum(min_count=1), r.repriced_delta_usd)
        agree([g.estimated_gap_pct.min(), g.estimated_gap_pct.max(), g.estimated_gap_pct.abs().dropna().median()],
              [r.low_pct, r.high_pct, r.median_absolute_pct])
    print("Verified", len(main), "unconfirmed exits and overnight risk observations")


def check_venues(root):
    """Match wide-facility subsets to original clocks and released holdings."""
    f = root/"test"
    raw = read(HOME/"venue_inputs.csv").set_index("file")
    sizes = read(HOME/"venue_sources.csv").set_index("file")
    assert len(raw) == len(sizes) == 77 and raw.index.is_unique
    pd.testing.assert_frame_equal(raw[sizes.columns].sort_index(), sizes.sort_index())
    assert raw.groupby("month").size().eq(7).all()
    assert raw.groupby("month").center.nunique().eq(4).all()
    assert (raw.minutes <= raw.matches).all() and (raw.matches <= raw.rows).all()
    n = raw[raw.center.eq("N")]
    earlier = read(HOME.parent/"print_inputs.csv").set_index("file")
    pd.testing.assert_series_equal(n.sha256, earlier.loc[n.index, "sha256"])
    summary = read(f/"venues_coverage.csv")
    assert (summary.seen <= summary.possible).all()
    assert (summary.in_12 <= summary.seen).all() and (summary.two_venues <= summary.seen).all()
    assert (summary.seen >= summary.ny.fillna(0)).all()
    funds = read(f/"venues_funds.csv.gz")
    ids = ["period", "rule", "signal", "timing"]
    fields = ["rule", "date", "symbol"]
    assert not funds.duplicated([*ids, "date", "symbol"]).any()
    assert set(funds.timing) == {"ny", "pooled", "later"}
    assert funds.groupby([*fields, "signal"]).size().eq(3).all()
    assert funds.gross_bp.notna().eq(funds.entry.eq(1) & funds.exit.eq(1)).all()
    payable = funds.gross_bp.notna() & funds.reference.eq(1)
    assert funds.net_bp.notna().equals(payable)
    assert (funds.loc[payable, "net_bp"] < funds.loc[payable, "gross_bp"]).all()
    assert (funds.loc[payable, "stress_bp"] < funds.loc[payable, "net_bp"]).all()
    assert (funds.loc[payable, "size_observed"] >= funds.loc[payable, "size_12"]).all()
    join_keys = [*fields, "signal"]
    cur = funds[funds.timing.eq("ny")].set_index(join_keys).sort_index()
    more = funds[funds.timing.eq("pooled")].set_index(join_keys).sort_index()
    assert cur.index.equals(more.index)
    assert (more.entry >= cur.entry).all() and (more.exit >= cur.exit).all()
    assert (more.wait_in.fillna(60) <= cur.wait_in.fillna(60)).all()
    assert (more.wait_out.fillna(60) <= cur.wait_out.fillna(60)).all()
    # The original one-facility exercise used hourly B, NY H.fed and
    # calendar M/F. All original 2026 intended legs must still be there.
    former = read(f/"extension_events.csv.gz")
    former = former[former.date.ge("2026-01-01")].set_index(fields).sort_index()
    same = cur[cur.index.get_level_values("signal") != "pooled"].droplevel("signal").sort_index()
    assert same.index.equals(former.index)
    agree(same.gross_bp, former.trf_bp)
    out = read(f/"venues_summary.csv").set_index(ids)
    assert len(out) == funds.groupby(ids).ngroups
    for key, t in funds.groupby(ids):
        row = out.loc[key]
        full = t.groupby("date").net_bp.apply(lambda s: s.mean() if s.notna().all() else np.nan).dropna()
        agree([len(t), t.gross_bp.count(), t.net_bp.count(), len(full), full.mean(),
               t.size_observed.sum(), t.size_12.sum(), (full > 0).sum()],
              [row.legs, row.seen, row.matched_qty, row.all_priced, row.net_full_bp,
               row.size_met, row.size_12, row.net_wins])
        agree(row.net_ex_best_bp, full.sort_values().iloc[:-1].mean())
    replacements = read(f/"venues_replacements.csv.gz")
    old = read(HOME.parent/"results/orders.csv")
    reference = read(f/"test/trades.csv.gz")
    for scope, positions in [("primary", reference[reference.date.ge("2026-01-01")]),
                             ("legacy", old[old.date.ge("2026-04-01") & old.rule.eq("C.X")])]:
        z = replacements[replacements.scope.eq(scope)].set_index(fields).sort_index()
        p = positions.set_index(fields).sort_index()
        assert z.index.equals(p.index)
        agree(z.original_gross_bp, p.gross_bp)
        agree(z.original_net_bp, p.net_bp)
        agree(z.outage, p.outage)
    for suffix in ["orders", "by_month"]:
        keys = ["scope", "rule", "outage"]+(["month"] if suffix == "by_month" else [])
        results = read(f/f"venues_{suffix}.csv").set_index(keys)
        assert len(results) == replacements.groupby(keys).ngroups
        for key, t in replacements.groupby(keys):
            row = results.loc[key]
            gap = (t.gross_bp-t.original_gross_bp).dropna()
            agree([row.orders, row.seen, row.median_abs_bp, row.p90_abs_bp,
                   row.prior_matched_bp, row.reprice_matched_bp, row.size_met],
                  [len(t), len(gap), gap.abs().median(), gap.abs().quantile(.90),
                   t.loc[gap.index, "original_net_bp"].mean(), t.net_bp.mean(), t.size_observed.sum()])
    print("Verified four-facility coverage, prices and eligible matched subsets")


def check_venue_controls(root):
    """Rebuild the prior-weekday contrasts only from released event records."""
    f = root/"test"
    funds = read(f/"venues_funds.csv.gz")
    events = funds[funds.rule.isin(["M.QQQ", "B.3", "B.12", "B.30", "B.39"]) &
                   funds.timing.eq("pooled") & funds.signal.isin(["pooled", "calendar"])].copy()
    keys = ["rule", "date", "symbol"]
    expected = events[events.period.eq("extension")].set_index(keys)
    pairs = read(f/"venues_paired.csv.gz").set_index(keys)
    history = read(f/"venues_previous.csv.gz")
    assert pairs.index.is_unique and pairs.index.equals(expected.sort_index().index)
    assert len(history) == len(pairs)*5 and not history.duplicated(keys+["weeks"]).any()
    assert set(history.weeks) == set(range(5))
    for col in ["gross_bp", "net_bp", "stress_bp"]:
        agree(pairs[col], expected.loc[pairs.index, col])
    assert (pd.to_datetime(history.date)-pd.to_datetime(history.reference)).dt.days.eq(7*history.weeks).all()
    signals = {rule: set(g.date) for rule, g in events.groupby("rule")}
    assert all(signals[s] == signals["B.3"] for s in ["B.12", "B.30", "B.39"])
    # Full-day exclusions during March-November 2026, including the short Friday.
    closed = {"2026-"+d for d in ["04-03", "05-25", "06-19", "07-03", "09-07", "11-26", "11-27"]}
    assert history.reference.min() >= "2026-03-01" and history.date.max() <= "2026-11-30"
    assert history.state.eq("closed").equals(history.reference.isin(closed))
    for r in history.itertuples():
        if r.weeks == 0:
            assert r.state in ("signal", "missing") and r.reference in signals[r.rule]
        elif r.reference in signals[r.rule]:
            assert r.state == "triggered"
        elif r.state != "closed":
            assert r.state in ("quiet", "incomplete", "missing")
            if r.rule == "M.QQQ":
                assert r.state != "incomplete"
        if r.state in ("signal", "quiet"):
            assert np.isfinite(r.asset_bp+r.spy_bp)
        if r.state == "missing":
            assert not np.isfinite(r.asset_bp+r.spy_bp)
        if r.symbol == "SPY":
            agree(r.asset_bp, r.spy_bp)
    for key, t in history.groupby(keys):
        x = pairs.loc[key]
        today = t[t.weeks.eq(0)].iloc[0]
        prior = t[t.state.eq("quiet")]
        agree([x.gross_bp, x.spy_bp, x.prior_bp, x.prior_spy_bp],
              [today.asset_bp, today.spy_bp, prior.asset_bp.mean(), prior.spy_bp.mean()])
        assert x.references == len(prior)
        ok = len(prior) >= 2 and np.isfinite(x.net_bp+x.stress_bp+x.spy_bp)
        assert bool(x.matched) == ok
        market = today.spy_bp-prior.spy_bp.mean() if ok else np.nan
        agree(x.market_bp, market)
        for variant in ["gross", "net", "stress"]:
            raw = (x[variant+"_bp"]-prior.asset_bp).mean() if ok else np.nan
            agree([x[variant+"_timing_bp"], x[variant+"_adjusted_bp"]], [raw, raw-market])
    summary = read(f/"venues_weekday.csv").set_index(["rule", "month"])
    data = pairs.reset_index()
    data["month"] = data.date.str[:7]
    assert len(summary) == data.groupby(["rule", "month"]).ngroups+data.rule.nunique()
    assert summary.index.is_unique
    for (name, month), x in summary.iterrows():
        full = data[data.rule.eq(name)]
        if month != "overall":
            full = full[full.month.eq(month)]
        z = full[full.matched.eq(1)]
        assert x.events == len(full) and x.matched == len(z)
        agree([x.signal_net_bp, x.prior_bp, x.spy_change_bp, x.unmatched_net_bp],
              [z.net_bp.mean(), z.prior_bp.mean(), z.market_bp.mean(),
               full.loc[full.matched.eq(0), "net_bp"].mean()])
        for col in [c for c in z.columns if c.endswith(("_timing_bp", "_adjusted_bp"))]:
            agree(x[col], z[col].mean())
        for col in ["net_bp", "net_adjusted_bp"]:
            trimmed = z[col].sort_values().iloc[:-1]
            remaining = [z.loc[z.month.ne(m), col].mean() for m in set(z.month)]
            agree([x["ex_best_"+col], x["omit_month_min_"+col], x["omit_month_max_"+col]],
                  [trimmed.mean(), min(remaining, default=np.nan), max(remaining, default=np.nan)])
    print("Verified", len(pairs), "extension events against previous weekdays")


def check_historical_members(root):
    f = root/"test"
    pop = read(f/"member_cells.csv.gz")
    universe = read(f/"audit/universe.csv.gz").set_index("i")
    total = pop.groupby("i")[["n", "early"]].sum()
    assert total.index.equals(universe.index)
    agree(total.n, universe.sp)
    agree(total.early, universe.sp_early)
    assert pop.n.gt(0).all() and pop.cap.isin([-1]+list(range(1, 11))).all()
    assert not pop.duplicated(["i", "cap", "simple", "term"]).any()
    assert (pop[pop.date.eq("2026-03-31")].term).all()
    assert pop["first"].ge(pop.early).all() and pop.early.ge(pop.decision).all()
    assert pop.any_bar.ge(pop["first"]).all() and pop.n.ge(pop.any_bar).all()
    view = read(f/"member_coverage.csv")
    assert len(view) == 15*6
    groups = {"develop": (2015, 2019), "validate": (2020, 2022), "test": (2023, 2026)}
    for w, part in view.groupby("window"):
        limits = groups[w] if w in groups else (int(w), int(w))
        mask = pop.simple & pop.date.str[:4].astype(int).between(*limits)
        d = pop[mask]
        c = d[d.cap.gt(0)].set_index(["i", "cap", "term"])
        weights = c.n.unstack().dropna()
        sizes = weights[False]
        for x in part.itertuples():
            field = x.field
            ratios = (c[field]/c.n).unstack().reindex(weights.index)
            for k, count, value, adjusted in [(True, x.terminal, x.terminal_rate, x.terminal_matched),
                                                (False, x.former, x.former_rate, x.former_matched)]:
                subset = d[d.term.eq(k)]
                agree([len(sizes), sizes.sum(), subset.n.sum()], [x.paired_cells, x.paired_former, count])
                raw = subset[field].sum()/count if count else np.nan
                value_check = np.average(ratios[k], weights=sizes) if len(sizes) else np.nan
                agree([raw, value_check], [value, adjusted])
    print("Verified historical membership, ticker composition and adjusted coverage")


def check_direct_quotes(root):
    files = read(HOME/"nbbo_inputs.csv")
    assert len(files) == files.file.nunique() == 4 and files.rows.gt(0).all()
    assert files.bytes.sum() == 435781+436154+9576765664+12744648538
    assert files.sha256.str.fullmatch(r"[a-f0-9]{64}").all()
    folder = root/"test"
    ledger = read(folder/"test/trades.csv.gz")
    t = ledger[ledger.date.ge("2025-04-01")]
    counts = t.groupby("rule").symbol.nunique()
    index_size = read(folder/"member_cells.csv.gz")
    stocks = {"fixed65": 65, "march_index": index_size.loc[index_size.date.eq("2026-03-31"), "n"].sum()}
    stocks.update({k: counts.get(k, 0) for k in ["X.65", "X.sp", "X.100", "X.ex", "X.sec",
                                                 "N.up", "N.down", "N.break", "N.buy", "N.eps"]})
    funds = read(HOME/"etf_inputs.csv")
    etf = funds[funds.group.ne("reference")].groupby("group").symbol.size()
    pool = read(HOME/"rolling_funds.csv.gz")
    names = pool.loc[pool.month.eq("2026-03") & pool.position.gt(0), "symbol"]
    etf.loc["march_extra"] = (~names.isin(funds.symbol)).sum()
    state = read(folder/"nbbo_states.csv")
    df = read(folder/"nbbo_costs.csv")
    assert len(df) == (3*len(etf)+len(stocks))*3*4
    cols = ["pairs", "sized", "eligible", "buy_ok", "sell_ok", "both_ok", "small",
            "irregular", "above_base", "above_stress", "age_60"]
    for row in df.itertuples():
        n = stocks[row.cohort] if row.clock == "X" else etf[row.cohort]
        if row.cohort == "march_extra":
            assert row.dollars == {"single": 27000, "third": 9000, "group": 3000}[row.allocation]
            assert (row.baseline_bp, row.stress_bp) == (8, 20)
        assert row.symbols == n
        assert row.pairs == n*(2 if row.when == "both" else 1)
        assert 0 <= row.both_ok <= min(row.buy_ok, row.sell_ok) <= max(row.buy_ok, row.sell_ok) <= row.sized
        assert 0 <= row.above_stress <= row.above_base <= row.sized <= row.eligible <= row.pairs
        assert 0 <= row.small <= row.irregular <= row.sized
        if row.sized:
            if row.seconds == 0:
                assert row.buy_bp_p50 > 0 and row.sell_bp_p50 > 0 and row.total_bp_p50 > 0
            assert row.total_bp_p90 >= row.total_bp_p50 and row.age_s_p90 >= row.age_s_p50 > 0
    key = ["clock", "cohort", "allocation", "seconds"]
    parts = df[df.when.ne("both")].groupby(key)[cols].sum()
    both = df[df.when.eq("both")].set_index(key)[cols].sort_index()
    pd.testing.assert_frame_equal(parts, both)
    assert set(df.when) == {"20260701", "20260702", "both"} and set(df.seconds) == {0, 1, 5, 15}
    for (c, k, _), g in state.groupby(["clock", "cohort", "hhmm"]):
        total = 8*(stocks[k] if c == "X" else etf[k])
        assert len(g) == g.status.nunique() == 6 and g["count"].sum() == total and g.snapshots.eq(total).all()
    assert len(state) == (2*len(etf)+len(stocks))*2*6
    print("Verified sample clocks, cohort denominators and national quote diagnostics")


def check_conditional_quotes(root):
    folder = root/"test"
    first = read(folder/"summer_coverage.csv").iloc[:2]
    assert first.date.tolist() == ["2026-07-01", "2026-07-02"]
    df = read(folder/"nbbo_events.csv")
    key = ["pool", "seconds", "signal"]
    assert len(df) == 3*2*4*8 and not df.duplicated(key+["when"]).any()
    assert set(df.when) == {"20260701", "20260702", "both"} and set(df.seconds) == {0, 1, 5, 15}
    assert set(df.pool) == {"original", "thin"}
    assert set(df.signal) == {"eligible", "filing", "shock", "N.up", "N.down", "N.break", "X.sec", "X.top3"}
    cols = ["pairs", "sized", "planned", "quoted", "buy_ok", "sell_ok", "both_ok", "small",
            "irregular", "above_base", "above_stress", "age_60", "within_base", "within_stress"]
    by_day = df[df.when.ne("both")].groupby(key)[cols].sum()
    combined = df[df.when.eq("both")].set_index(key)[cols].sort_index()
    pd.testing.assert_frame_equal(by_day, combined)
    assert df[cols].ge(0.).all().all()
    assert df.groupby(["when", "pool", "signal"])[["pairs", "planned"]].nunique().eq(1).all().all()
    for r in df.itertuples():
        assert r.sized <= min(r.quoted, r.planned) <= max(r.quoted, r.planned) <= r.pairs
        assert r.both_ok <= min(r.buy_ok, r.sell_ok) <= max(r.buy_ok, r.sell_ok) <= r.sized
        assert r.above_stress <= r.above_base <= r.sized
        assert r.within_base <= r.within_stress <= r.both_ok
        assert r.within_base+r.above_base <= r.sized and r.within_stress+r.above_stress <= r.sized
        if r.sized and not r.seconds:
            assert 0 < r.total_bp_p50 <= r.total_bp_p90
        if not r.sized:
            assert np.isnan(r.total_bp_p50)
    for (date, pool), t in df[df.seconds.eq(0) & df.when.ne("both")].groupby(["when", "pool"]):
        counts = t.set_index("signal").pairs
        assert counts["N.up"]+counts["N.down"] <= min(counts.filing, counts.shock)
        assert counts["N.break"] <= min(counts["X.sec"], counts.filing)
        assert counts["X.top3"] == min(counts["X.sec"], 3)
        if pool == "original":
            row = first[first.date.str.replace("-", "").eq(date)].iloc[0]
            assert counts.eligible == row.eligible_total and counts.filing == row.eligible
            for label in ["N.up", "N.down", "N.break", "X.sec"]:
                assert counts[label] == row[label]
    print("Conditional quote screens and signal denominators verified")


def check_trade_refs(root):
    refs = read(HOME/"taq_trade_inputs.csv")
    assert len(refs) == refs.file.nunique() == 4
    names = refs[refs.file.str.contains("REF_MASTER")]
    trades = refs[refs.file.str.contains("TRADE")]
    assert trades.bytes.sum() == 4447875673+4499722373 and len(trades) == 2
    assert trades.rows.ge(trades.selected_minutes).all() and trades.selected_minutes.ge(trades.regular).all()
    assert trades.regular.gt(trades.retained).all() and trades.retained.gt(0).all()
    assert refs.sha256.str.fullmatch("[a-f0-9]{64}").all()
    compare = read(HOME/"nbbo_inputs.csv").set_index("file")
    for r in names.itertuples():
        assert compare.at[r.file, "sha256"] == r.sha256 and compare.at[r.file, "rows"] == r.rows
    folder = root/"test"
    common = ["universe", "clock", "cohort", "allocation"]
    keys = common+["when"]
    alias = read(folder/"taq_aliases.csv")
    t = read(folder/"taq_quote_trades.csv")
    x = read(folder/"taq_marks.csv")
    reg = read(folder/"nbbo_costs.csv")
    reg = reg[reg.seconds.eq(0)].assign(universe="fixed")
    marked = read(folder/"nbbo_events.csv")
    marked = marked[marked.seconds.eq(0)].rename(columns={"pool": "universe", "signal": "cohort"})
    benchmark = pd.concat([reg, marked.assign(clock="X", allocation="plan")],
                          ignore_index=True).set_index(keys)
    assert len(t) == len(benchmark)*4 and not t.duplicated(keys+["sample", "first_second"]).any()
    assert set(t["sample"]) == {"regular", "ex_I"} and set(t.first_second) == {0, 1}
    assert t.loc[t["sample"].eq("ex_I"), "touches_odd"].eq(0).all()
    rows = benchmark.loc[pd.MultiIndex.from_frame(t[keys])]
    agree(t.pairs, rows.pairs)
    agree(t.quotes, rows.sized)
    agree(t.visible, rows.both_ok)
    alias["when"] = alias.day.astype(str)
    assert not alias.duplicated(keys).any() and len(alias)*3 == len(benchmark)*2
    agree(alias.pairs, benchmark.loc[pd.MultiIndex.from_frame(alias[keys]), "pairs"])
    agree(alias.direct+alias.recovered-alias.lost, alias.sip)
    assert alias.sip.le(alias.pairs).all() and alias.direct.le(alias.pairs).all()
    assert t.matched.le(t.two_trades).all() and t.two_trades.le(t.pairs).all()
    assert t.matched.le(t.quotes).all() and t.enough.le(t.visible).all()
    assert t.above_stress.le(t.above_base).all() and (t.above_base+t.negative).le(t.matched).all()
    assert t.enough.le(t.matched).all() and t.touches_odd.le(t.matched).all()
    assert t.delta_p50.isna().eq(t.matched.eq(0)).all()
    good = t[t.matched.gt(0)]
    assert good.delta_p50.between(good.delta_p10, good.delta_p90).all()
    assert good.quoted_p50.gt(0).all()
    speeds = t.pivot(index=keys+["sample"], columns="first_second", values="matched")
    assert speeds[1].le(speeds[0]).all()
    batches = ["pool", "signal", "hhmm", "sample"]
    assert len(x) == 2*8*2*2*3 and not x.duplicated(batches+["when"]).any()
    assert set(x.hhmm) == {950, 1555}
    assert (x.matched.le(x.bars) & x.matched.le(x.prints) & x.under_1s.le(x.matched)).all()
    assert (x.above_10bp.le(x.above_bp) & x.above_bp.le(x.matched)).all()
    assert x.median_abs_bp.notna().eq(x.matched.gt(0)).all()
    assert x.loc[x.matched.gt(0), "median_abs_bp"].le(x.loc[x.matched.gt(0), "p90_abs_bp"]).all()
    ids = ["universe", "cohort", "when"]
    z = x.rename(columns={"pool": "universe", "signal": "cohort"})
    agree(z.pairs, marked.set_index(ids).loc[pd.MultiIndex.from_frame(z[ids]), "pairs"])
    for frame, fields, counts in [
            (x, batches, ["pairs", "bars", "prints", "matched", "under_1s", "above_bp", "above_10bp"]),
            (t, common+["sample", "first_second"], ["pairs", "quotes", "visible", "two_trades", "matched",
                 "enough", "touches_odd", "negative", "above_base", "above_stress"])]:
        by = frame[frame.when.ne("both")].groupby(fields)[counts].sum()
        totals = frame[frame.when.eq("both")].set_index(fields)[counts].sort_index()
        pd.testing.assert_frame_equal(by, totals)
    print("SIP aliases, aggregated prices and quote-vs-trade denominators verified")


def check_inventory(root):
    f = root/"test"
    keys = ["source_row", "side", "symbol"]
    original = read(HOME/"index_inputs.csv")
    registered = original[original.flow_date.gt("2019-09-30")].set_index(keys)
    manual = read(HOME/"fund_links.csv").set_index(keys)
    expect = read(HOME/"fund_sources.csv").set_index("accession")
    seen = read(HOME/"fund_inputs.csv").set_index("accession")
    assert len(registered) == len(manual) == 170 and len(seen) == len(expect) == 82
    pd.testing.assert_frame_equal(seen[["fund", "period", "form"]], expect[["fund", "period", "form"]])
    assert (expect.filed > expect.period).all() and (seen.rows >= seen.equity).all()
    assert manual.position.gt(0).all() and registered.index.equals(manual.index)
    assert manual.before.lt(manual.flow_date).all() and manual.after.ge(manual.flow_date).all()
    data = read(f/"passive_inventory.csv")
    table = data[data.check.eq("primary")].set_index(keys)
    assert len(table) == len(registered) and table.index.equals(registered.index)
    assert table.prior.equals(manual.before) and table.end.equals(manual.after)
    other = data[data.check.eq("boundary")]
    assert len(other) == 3 and set(other.symbol) == set(table[table.date.eq(table.end)].reset_index().symbol)
    assert other.prior.eq(other.date).all() and other.end.gt(other.prior).all()
    assert data.priced.eq(data.large_usd.notna().astype(int)).all()
    agree(data.large_usd+data.other_usd, data.net_usd, .0001)
    for k in ["large", "other", "net"]:
        agree(data[k+"_usd"]/data.liquidity, data[k+"_L"])
    events = read(f/"rebalance_volume.csv").set_index(keys).loc[table.index]
    agree(events.tail10_ratio, table.tail10_ratio)
    agree(events.at1600_ratio, table.at1600_ratio)
    agree(events.o331_bp.where(events.index.get_level_values("side") == "add", -events.o331_bp),
          table.signed_bp)
    out = read(f/"passive_summary.csv")
    assert len(out) == 8
    for row in out.itertuples():
        t = table.xs(row.side, level="side")
        if row.window != "all":
            t = t[t.window.eq(row.window)]
        z = t[t.priced.eq(1)]
        agree([len(t), len(z), z.net_usd.lt(0.).sum(), z.offset.sum(), z.net_L.count()],
              [row.events, row.priced, row.opposite_net, row.offset, row.liquid])
        for k in ("large", "other", "net"):
            a = z[k+"_L"].dropna()
            agree(a.quantile(.5) if len(a) else np.nan, getattr(row, f"median_{k}_L"))
        for k in ("tail10_ratio", "at1600_ratio", "signed_bp"):
            a = z[["net_L", k]].dropna().rank().to_numpy()
            n = len(a)
            corr = np.corrcoef(a.T)[0, 1] if n >= 10 and np.std(a, axis=0).min() > 0 else np.nan
            key = k.split("_")[0]
            agree([n, corr], [getattr(row, key+"_n"), getattr(row, key+"_rho")])
    print("Verified three-fund ledger, effective dates and passive inventory summaries")


def check_managers(root):
    folder = root/"test"
    keys = ["source_row", "side", "symbol", "date", "window"]
    first = read(folder/"passive_inventory.csv")
    sample = first.loc[first.date.gt("2020-03-31") & first.check.eq("primary")].set_index(keys)
    pin = read(HOME/"manager_inputs.csv")
    raw = read(HOME/"manager_sources.csv")
    assert pin.accession.equals(raw.accession) and len(pin) == 153 and pin.counted.sum() == 152
    assert raw.period.lt(raw.filed).all() and (pin.sha256.str.fullmatch(r"[a-f0-9]{64}")).all()
    profiles = read(folder/"manager_inventory.csv")
    data = profiles.set_index(keys)
    assert data.index.equals(sample.index)
    assert data["first"].equals(sample.prior) and data["last"].equals(sample.end)
    assert profiles.vanguard_first.lt(profiles.date).all() and profiles.vanguard_last.ge(profiles.date).all()
    agree(data.iShares_usd, sample.net_usd, .0005)
    agree(data.iShares_usd+data.State_Street_usd, data.aligned_usd, .0005)
    agree(data.Vanguard_usd+data.aligned_usd, data.nine_usd, .0005)
    agree(data.nine_usd/sample.liquidity, data.nine_L)
    stats = read(folder/"manager_summary.csv")
    assert len(stats) == 30
    for row in stats.itertuples():
        t = profiles[profiles.side.eq(row.side)]
        if row.window != "all":
            t = t[t.window.eq(row.window)]
        d = t[row.group+"_usd"]
        agree([len(t), d.count(), (d < 0).sum(), (d > 0).sum(), (d == 0).sum(),
               (t.iShares_usd*d > 0).sum(), (t.iShares_usd*d < 0).sum()],
              [row.events, row.supported, row.opposite, row.expected, row.flat, row.same_direction, row.switched])
    tests = read(folder/"manager_association.csv")
    assert len(tests) == 18
    for row in tests.itertuples():
        t = data[["nine_L"]].join(sample[[row.field]]).reset_index()
        subset = t[t.side.eq(row.side)]
        if row.window != "all":
            subset = subset[subset.window.eq(row.window)]
        a = subset[["nine_L", row.field]].dropna()
        z = a.rank().to_numpy()
        rho = np.corrcoef(z.T)[0, 1] if len(a) >= 10 and np.std(z, axis=0).min() > 0 else np.nan
        agree([len(a), a.nine_L.quantile(.5), rho], [row.matches, row.median_L, row.rho])
    print("Verified reporting cutoffs and three-manager comparison")


def check_morning(root):
    """Check common source hashes, coverage and exact set identities."""
    audit = read(HOME/"taq_open_inputs.csv").set_index("file")
    trades = read(HOME/"taq_trade_inputs.csv").set_index("file")
    cols = ["url", "bytes", "rows", "sha256"]
    assert len(audit) == 2 and audit.index.is_unique
    pd.testing.assert_frame_equal(audit[cols], trades.loc[audit.index, cols])
    assert (audit.ex_I <= audit.regular).all() and (audit.ex_I <= audit.open_ex_I).all()
    assert audit[["regular", "open_ex_I"]].max(axis=1).le(audit.open).all()
    assert (audit.open <= audit.first15).all() and (audit.first15 < audit.rows).all()
    assert (audit.fractional <= audit.open).all()
    dest = root/"test"
    market, picks = read(dest/"morning_bars.csv"), read(dest/"morning_ranks.csv")
    vendor = read(dest/"summer_coverage.csv").iloc[:2].copy()
    vendor["day"] = vendor.date.str.replace("-", "")
    orders = read(dest/"summer_orders.csv")
    flags = read(dest/"nbbo_events.csv")
    flags = flags.loc[flags.pool.eq("original") & flags.seconds.eq(0)]
    stamps = [*vendor.day, "both"]
    filters = {"regular", "ex_I", "open", "open_ex_I"}
    assert set(market.cohort) == {"X.65", "history"}
    assert len(market) == 24 and len(picks) == 144
    assert not market.duplicated(["day", "variant", "cohort"]).any()
    assert not picks.duplicated(["day", "variant", "stage", "rule"]).any()
    for data, labels, fields in [
            (market, ["variant", "cohort"], None),
            (picks, ["variant", "rule", "stage"], "vendor tape both either lost added".split())]:
        assert set(data.day) == set(stamps) and set(data.variant) == filters
        if fields is None:
            fields = [c for c in market if c not in ("day", "variant", "cohort") and
                      not any(tag in c for tag in ("_p10", "_p50", "_p90"))]
        assert (data[fields] >= 0).all().all()
        totals = data[data.day.ne("both")].groupby(labels)[fields].sum()
        pd.testing.assert_frame_equal(totals, data[data.day.eq("both")].set_index(labels)[fields].sort_index())
    assert (market.vendor+market.tape-market.matched <= market.pairs).all()
    assert market.value_ratio_p10.le(market.value_ratio_p50).all()
    assert market.value_ratio_p50.le(market.value_ratio_p90).all()
    assert (market.within_5pct <= market.within_20pct).all()
    for field in ("vendor", "tape"):
        assert (market.matched <= market[field]).all() and (market[field] <= market.pairs).all()
    for field in "within_20pct open_above_bp close_above_bp early_different break_different cap_different plan_different".split():
        assert (market[field] <= market.matched).all()
    assert (picks.both+picks.lost == picks.vendor).all()
    assert (picks.both+picks.added == picks.tape).all() and (picks.tape+picks.lost == picks.either).all()
    agree(picks.jaccard, picks.both/picks.either.replace(0, np.nan))
    for stamp in stamps:
        day = vendor if stamp == "both" else vendor[vendor.day.eq(stamp)]
        t = market[market.day.eq(stamp)]
        assert t.loc[t.cohort.eq("X.65"), "pairs"].eq(day.old_total.sum()).all()
        assert t.loc[t.cohort.eq("history"), "pairs"].eq(day.liquid_total.sum()).all()
        q = picks[picks.day.eq(stamp)]
        for rule in ("N.up", "N.down", "N.break", "X.sec", "X.65", "shock", "eligible"):
            group = q[q.rule.eq(rule)]
            cand = group.loc[group.stage.eq("candidate")].set_index("variant").sort_index()
            assert set(cand.index) == filters
            if rule in ("shock", "eligible"):
                base = flags.loc[flags.when.eq(stamp) & flags.signal.eq(rule), "pairs"].item()
                assert len(group) == 4 and cand.vendor.eq(base).all()
            else:
                taken = group.loc[group.stage.eq("order")].set_index("variant").sort_index()
                assert len(group) == 8 and cand.vendor.eq(day[rule].sum()).all()
                assert taken.vendor.eq((orders.rule.eq(rule) & orders.date.isin(day.date)).sum()).all()
                assert taken.tape.le(3*len(day)).all()
                for k in ("vendor", "tape", "both"):
                    assert taken[k].le(cand[k]).all()
    print("SIP opening bars, vendor denominators, ranking overlap and execution inputs verified")


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    check_files(root)
    for w in ["develop", "validate", "test"]:
        trades = study_period(root, w)
    check_clocks(root, trades)
    check_validation_trf(root)
    check_midas(root)
    check_historical_members(root)
    check_ranking(root)
    check_group_tests(root)
    check_index(root)
    check_missing_exits(root)
    check_venues(root)
    check_venue_controls(root)
    check_direct_quotes(root)
    check_conditional_quotes(root)
    check_trade_refs(root)
    check_morning(root)
    check_inventory(root)
    check_managers(root)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
