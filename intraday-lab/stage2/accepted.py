"""Census of 8-K dates plus the stratified document check in §35.

The existing printed dates do not estimate the time of first public release.
Keep all executions and their dollar P&L unchanged. Never add P&L across rules.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import accepted_io as evidence
from inputs import HOME
from release_check import CALENDAR
from scoring import OUT, publish

LABELS = HOME/"accepted_labels.csv"
WINDOWS = ["develop", "validate", "test", "summer", "later"]
STRATA = ["report_differs", "date_control"]
GROUPS = ["possible", "before_prior", "after_trade", "conflict", "unknown"]


def adjudicate(a):
    x = a.copy()
    b = pd.to_datetime(x.body_date.replace("", np.nan), format="%Y-%m-%d")
    e = pd.to_datetime(x.exhibit_date.replace("", np.nan), format="%Y-%m-%d")
    tag = np.select([b.notna() & e.notna() & b.ne(e), b.notna() & e.notna(), b.notna(), e.notna()],
                    ["conflict", "both", "body", "exhibit"], default="unknown")
    assert x.evidence.eq(tag).all()
    x["published_day"] = b.fillna(e).mask(x.evidence.eq("conflict"))
    x["stratum"] = np.where(x.review_id.le(148), STRATA[0], STRATA[1])
    return x


def labels():
    a = evidence.read(LABELS)
    f = evidence.enrich(evidence.read(evidence.INDEX))
    docs = evidence.read(evidence.DOCS)
    evidence.validate(f, docs)
    assert a.review_id.tolist() == list(range(1, 297))
    for label, field in [("form", "body_date"), ("attachment", "exhibit_date")]:
        z = docs[docs.label.eq(label)]
        assert a.accession.tolist() == z.accession.tolist()
        assert a.loc[z.state.ne("present").to_numpy(), field].eq("").all()
    return f, adjudicate(a)


def categories(reports):
    d = reports.copy()
    d["report_relation"] = np.select([d.lag_days.gt(0), d.lag_days.lt(0)],
                                     ["before", "after"], default="same")
    d["item_scope"] = np.where(d["items"].isin(["2.02", "2.02|9.01"]), "results_only", "other_items")
    return d


def compare_days(t):
    x = t.copy()
    day = x.date
    i = CALENDAR.dates.get_indexer(day)
    assert np.all(i > 0) and np.all(CALENDAR.full[i]) and np.all(CALENDAR.full[i-1])
    x["prior_date"] = CALENDAR.dates[i-1]
    d = x.published_day
    x["day_check"] = np.select([x.review_id.eq(0), x.evidence.eq("conflict"),
                     d.isna(), d.lt(x.prior_date), d.gt(day)],
                     ["unsampled", "conflict", "unknown", "before_prior", "after_trade"],
                     default="possible")
    x["filing_delay_days"] = (pd.to_datetime(x.detail_et).dt.normalize()-d).dt.days
    return x


def trades(root):
    f, checked = labels()
    core = categories(f).merge(checked, on=["review_id", "accession"], how="left", validate="1:1")
    a = pd.concat([pd.read_csv(root/"test"/f"release_{batch}.csv.gz", parse_dates=["date"],
                              float_precision="round_trip").assign(batch=batch)
                   for batch in evidence.SAMPLES], ignore_index=True)
    assert a.verified.eq(1).all() and set(a.window) == set(WINDOWS)
    keys = ["batch", "cik", "accession", "detail_et"]
    fields = keys+["window", "date", "symbol", "rule", "pnl"]
    z = a[fields].merge(core.drop(columns=["main", "exhibit", "attachment"]), on=keys,
                        how="outer", indicator=True, validate="m:1")
    assert z._merge.eq("both").all() and len(z) == 2173 and z.accession.nunique() == 2081
    assert not z.duplicated(["window", "rule", "accession"]).any()
    assert z.groupby("accession").date.nunique().eq(1).all()
    return compare_days(z.drop(columns="_merge")).sort_values(["window", "rule", "date", "accession"])


def group(data):
    out = []
    for (w, rule), t in data.groupby(["window", "rule"]):
        def add(family, subset, s):
            daily = s.groupby("date").pnl.sum()
            winner = daily.idxmax() if len(daily) else pd.NaT
            best = daily.max() if len(daily) else np.nan
            out.append(dict(window=w, rule=rule, family=family, subset=subset,
                            filings=len(s), symbols=s.symbol.nunique(), dates=len(daily),
                            pnl_usd=s.pnl.sum(), largest_day=winner, largest_usd=best,
                            ex_day_usd=s.pnl.sum()-best))
        add("all", "all", t)
        for tag in ("before", "same", "after"):
            sel = t[t.report_relation.eq(tag)]
            add("report", tag, sel)
            for scope in ("results_only", "other_items"):
                add("combination", tag+"_"+scope, sel[sel.item_scope.eq(scope)])
        for k in STRATA:
            selected = t[t.stratum.eq(k)]
            for tag in GROUPS:
                add(k, tag, selected[selected.day_check.eq(tag)])
            add(k, "all", selected)
    return pd.DataFrame(out)


def census(data):
    """Single observation per accession. No account returns in this table."""
    g = data.drop_duplicates("accession")
    r = g[g.review_id.gt(0)]
    keys = ["stratum", "report_relation", "item_scope", "evidence", "day_check"]
    return r.groupby(keys).size().rename("filings").reset_index()


def run(root=OUT):
    a = trades(root)
    folder = root/"test"
    publish(a, folder/"accepted_trades.csv.gz", precision="%.14g")
    publish(census(a), folder/"accepted_review.csv")
    publish(group(a), folder/"accepted_summary.csv", precision="%.14g")
    print("Reconciled", len(a), "executions;", a.accession.nunique(), "reports;",
          a[a.review_id.gt(0)].accession.nunique(), "sampled filings")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
