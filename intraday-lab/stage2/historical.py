"""Independent as-of checks for issuer, calendar and tradability screens.

Compare every symbol on the first regular trading day of each month, using
literal past-only groupings rather than the encoded integer time index.
A separate pass checks the exact windows of every mapped filing.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from bars import MONTHS
from issuers import (DAYS, Identity, eps_history, links_from_files,
                     reports_from_files, sp_members)
from ledger import CAL, WINDOWS
from pools import FUNDS
from scoring import OUT, publish
from stock_rules import day_records, old_pool

FULL_DAYS = DAYS[CAL.full]


@dataclass
class Source:
    links: pd.DataFrame
    reports: pd.DataFrame
    names: pd.Index
    members: pd.DataFrame
    model: Identity


def sources(end):
    links = links_from_files(end).sort_values("date").reset_index(drop=True)
    reports = reports_from_files(end).sort_values(["date", "accession"]).reset_index(drop=True)
    sp = sp_members()
    names = pd.Index(sorted((set(links.ticker) | set(sp.columns) | set(old_pool()))-set(FUNDS)))
    return Source(links, reports, names, sp, Identity(links, reports))


def past(data, date, days):
    start = date-pd.Timedelta(days=days)
    i, j = data.date.searchsorted([start, date])
    return data.iloc[i:j].copy()


def direct(src, day):
    x = past(src.links, day, 365).drop_duplicates(["date", "cik", "ticker"])
    # Grouping by date first retains a same-day ambiguity as a barrier.
    ambiguous = x.duplicated(["ticker", "date"], keep=False)
    by_name = x.assign(cik=x.cik.mask(ambiguous, 0)).drop_duplicates(["ticker", "date"])
    recent = by_name.groupby("ticker", sort=False).tail(2)
    ticker = recent.groupby("ticker", sort=False).agg(
        n=("date", "size"), first=("cik", "first"), last=("cik", "last"), latest=("date", "max"))
    match = ticker[(ticker.n == 2) & (ticker["first"] == ticker["last"]) & (ticker["last"] != 0)
                   & ((day-ticker.latest).dt.days <= 180)].copy()
    ambiguous = x.duplicated(["cik", "date"], keep=False)
    backward = x.assign(ticker=x.ticker.mask(ambiguous, "")).drop_duplicates("cik", keep="last")
    inverse = backward.set_index("cik").ticker
    match = match[match["last"].map(inverse) == match.index].copy()
    r = past(src.reports, day, 185)
    sectors = r.drop_duplicates("cik", keep="last").set_index("cik").sic
    match["sic"] = match["last"].map(sectors).fillna(0).astype(int)
    match.loc[match.sic.isin([6722, 6726, 6770]), "sic"] = 0
    return match[["last", "sic"]].reindex(src.names, fill_value=0).rename(columns={"last": "cik"})


def monetary(month, day, eligible, sp):
    i = FULL_DAYS.get_loc(day)
    dates = FULL_DAYS[i-20:i]
    assert len(dates) == 20
    parts = [day_records(str(m)) for m in sorted(set(dates.to_period("M")))]
    all_days = pd.concat(parts, ignore_index=True)
    ok = all_days.i.isin(DAYS.get_indexer(dates)) & all_days.minutes.ge(300)
    agg = all_days[ok].groupby("symbol").dollars.agg(["count", "median"])
    enough = set(agg[(agg["count"] >= 16) & agg["median"].ge(20e6)].index)
    liquid = eligible & enough
    today = day_records(month)
    opening = today[(today.i == DAYS.get_loc(day)) & today.dv15.notna()]
    early = set(opening.symbol)
    return dict(sp=len(sp), sp_early=len(sp & early), sp_liquid=min(100, len(sp & enough)),
                sec_liquid=len(liquid), ex_liquid=len(liquid-sp), sec_early=len(liquid & early),
                ex_early=len((liquid-sp) & early))


def check_one(src, month):
    day = FULL_DAYS[FULL_DAYS.to_period("M") == month][0]
    i = DAYS.get_loc(day)
    expected = direct(src, day)
    actual = src.model.grid(src.names, np.array([i]))
    for col, result in zip(["cik", "sic"], actual, strict=True):
        np.testing.assert_array_equal(result[0], expected[col].to_numpy())
    sp = set(src.members.columns[src.members.loc[day]])
    active = set(expected.index[expected.sic > 0])
    counts = monetary(month, day, active, sp)
    return dict(i=i, date=day, names=len(src.names), identity=int(expected.cik.gt(0).sum()),
                recent_report=len(active), **counts)


def filing_clocks(src):
    # The SEC quarterly data give acceptance time rounded to a minute.
    # Publish both date mismatches and the lag after the acceptance guard.
    x = src.reports.copy()
    x["when"] = pd.to_datetime(x.accepted, errors="coerce")
    x["after_filed"] = x.when.dt.normalize() > x.file_date
    x["still_early"] = x.when.dt.normalize() > x.date
    x["unparsed_when"] = x.when.isna()
    x["has_pair"] = x.current.notna() & x.year_ago.notna()
    x["earlier_period"] = pd.to_datetime(x.period, format="%Y%m%d", errors="coerce") < x.date
    hist = eps_history(x)
    shocks = hist[hist.score.ge(1.) & np.isfinite(hist.score)].copy()
    assert shocks.when.notna().all()
    # Verify the logical bounds of quarterly data for every eligible record.
    years = x.groupby(x.file_date.dt.year).agg(reports=("cik", "size"), with_pair=("has_pair", "sum"),
        missing_acceptance=("unparsed_when", "sum"), accepted_later=("after_filed", "sum"),
        early_after_guard=("still_early", "sum"),
        period_earlier=("earlier_period", "sum")).reset_index(names="year")
    stats = shocks.groupby(shocks.file_date.dt.year).agg(positive=("cik", "size"),
        positive_after_filed=("after_filed", "sum")).reset_index(names="year")
    return years.merge(stats, how="left", on="year").fillna(0)


def eps_scale(src):
    """Literal rolling histories. Never use a later comparative in a prior filing."""
    x = src.reports
    use = x[(x.form == "10-Q") & x.fp.isin(["Q1", "Q2", "Q3"])]
    use = use.drop_duplicates(["cik", "period"]).dropna(subset=["current", "year_ago"])
    main = eps_history(x).set_index("accession")
    checks = []
    for cik, group in use.groupby("cik", sort=True):
        values = []
        last_day, scale = None, np.nan
        for r in group.itertuples():
            if r.date != last_day:
                scale = np.std(values[-8:], ddof=1) if len(values) >= 6 else np.nan
                last_day = r.date
            checks.append((r.accession, scale))
            values.append(r.current-r.year_ago)
    ref = pd.DataFrame(checks, columns=["accession", "independent"]).set_index("accession")
    out = main.join(ref, validate="1:1")
    assert len(main) == len(ref)
    out["delta"] = (out.scale-out.independent).abs()
    out["manual"] = out.change/out.independent.where(out.independent > 1e-10)
    out["threshold_changed"] = out.score.ge(1.) != out.manual.ge(1.)
    out["n"] = out.independent.notna()
    out["degenerate"] = out.independent.le(1e-10)
    # This is an audit of numerical stability, not a way to tune the threshold.
    return out.groupby(out.date.dt.year).agg(pairs=("cik", "size"), ready=("n", "sum"),
        zero_scale=("degenerate", "sum"), max_scale_error=("delta", "max"),
        signaled=("score", lambda x: int(x.ge(1.).sum())),
        threshold_changed=("threshold_changed", "sum")).reset_index(names="year")


def run(root=OUT):
    src = sources(WINDOWS["test"][1])
    folder = root/"test"
    combined = []
    published = pd.read_csv(folder/"audit/universe.csv.gz").set_index("i", verify_integrity=True)
    for m in MONTHS[1:]:
        obs = check_one(src, m)
        for k, v in obs.items():
            if k not in ("i", "date", "names"):
                assert published.at[obs["i"], k] == v, (m, k, v)
        combined.append(obs)
        if m.endswith("-12"):
            print(m, "matched", flush=True)
    publish(pd.DataFrame(combined), folder/"asof.csv")
    publish(filing_clocks(src), folder/"statement_dates.csv")
    publish(eps_scale(src), folder/"eps_scale.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
