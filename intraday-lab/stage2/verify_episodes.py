"""Reconstruct issuer groups and SEC receipt windows from published rows."""
import argparse
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
import re

import exchange_calendars as xc
import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent
IDS = ["date", "symbol"]
DOC = ["cik", "accession"]


def read(path):
    return pd.read_csv(path, keep_default_na=False, low_memory=False, float_precision="round_trip")


def agree(x, y):
    np.testing.assert_allclose(x, y, atol=1e-6, rtol=2e-8)


def compare_book(data, folder):
    a = read(folder/"rerank_trades.csv.gz")
    b = read(folder/"resolution_orders.csv.gz")
    assert set(a.window) == {"earlier", "develop", "validate", "test"}
    core = pd.concat([a, b[b.window.isin(["summer", "later"])]], ignore_index=True)
    t = core[core.pool.eq("thin") & core.rule.eq("X.sec") & core.qty.gt(0)]
    keys = [*IDS, "window", "cik", "qty"]
    expected = t.set_index(keys, verify_integrity=True).sort_index()
    result = data.set_index(keys, verify_integrity=True).sort_index()
    pd.testing.assert_index_equal(expected.index, result.index, exact="equiv")
    agree(expected.pnl, result.pnl)
    assert len(data) == 638 and not data.duplicated(["date", "cik"]).any()


def calendar_checks(data):
    files = read(HOME/"episode_files.csv.gz")
    pages = read(HOME/"episode_index.csv.gz")
    joint = files.merge(pages, on=DOC, how="outer", validate="1:1", indicator=True)
    assert len(joint) == 251 and joint._merge.eq("both").all()
    date_grid = xc.get_calendar("XNYS", start="2006-01-01", end="2027-01-31")
    calendar = date_grid.sessions_in_range("2011-12-01", "2026-12-30")
    by_cik = defaultdict(list)
    for x in joint.itertuples():
        assert set(x.items.split("|")).intersection({"7.01", "8.01", "2.02"})
        base = f"https://www.sec.gov/Archives/edgar/data/{x.cik}/{x.accession.replace('-', '')}/"
        assert x.url in (base+x.accession+"-index.htm", base+x.accession+"-index.html")
        by_cik[x.cik].append(x)
    observed = set()
    for r in data.itertuples():
        i = calendar.get_loc(pd.Timestamp(r.date))
        assert i == r.day and i >= 5
        after = calendar[i-5]+timedelta(hours=9, minutes=15)
        prior = calendar[i-1]+timedelta(hours=16)
        stop = calendar[i]+timedelta(hours=9, minutes=15)
        assert tuple(map(str, (after, prior, stop))) == (r.since, r.previous, r.cut)
        available = [q for q in by_cik[r.cik] if r.since[:10] <= q.filed <= r.date]
        observed.update((q.cik, q.accession) for q in available)
        good = [q for q in available if q.exact_id and q.issuer_present and q.detail_et
                and q.items == q.index_items]
        recent = [q for q in good if r.since < q.detail_et <= r.cut]
        assert (r.candidates, r.checked, r.matches) == (len(available), len(good), len(recent))
        if r.checked < r.candidates or not recent:
            assert r.kind == ("unknown" if r.checked < r.candidates else "none")
            assert not r.accession and not r.accepted and not r.items
        else:
            latest = max(q.detail_et for q in recent)
            mark = min([q for q in recent if q.detail_et == latest], key=lambda q: q.accession)
            assert (r.accepted, r.accession, r.items) == (latest, mark.accession, mark.items)
            assert r.kind == ("overnight" if latest >= r.previous else "prior")
    assert len(observed) == len(files)


def groups(t, summary):
    snapshots = summary.set_index("window", verify_integrity=True)
    assert set(t.window) == set(snapshots.index)
    for window, part in t.groupby("window"):
        bunches = []
        totals = []
        s = snapshots.loc[window]
        for cik, issuer in part.groupby("cik"):
            ordered = list(issuer.sort_values("day").itertuples())
            totals.append(sum(r.pnl for r in ordered))
            index = 0
            for i, r in enumerate(ordered):
                head = i == 0 or r.day-ordered[i-1].day > 5
                if head:
                    bunches.append([])
                    index += 1
                bunches[-1].append(r)
                assert r.first == int(head) and r.episode == index and r.start_date == bunches[-1][0].date
        gains = [sum(r.pnl for r in group) for group in bunches]
        for gain, group in zip(gains, bunches, strict=True):
            for r in group:
                assert r.length == len(group)
                agree(r.net_in_group, gain)
        assert (s.orders, s.issuers, s.dates, s.episodes) == (len(part), len(totals), part.date.nunique(), len(gains))
        assert s.repeated_episodes == sum(len(g) > 1 for g in bunches)
        assert s.max_length == max(map(len, bunches))
        initial = sum(x[0].pnl for x in bunches)
        agree([s.net_usd, s.first_usd, s.subsequent_usd], [sum(gains), initial, sum(totals)-initial])
        for kind in ("prior", "overnight", "none", "unknown"):
            obs = part[part.kind.eq(kind)]
            assert s[kind] == len(obs)
            agree(s[kind+"_usd"], obs.pnl.sum())
        for m in (1, 5):
            for label, profits in (("group", gains), ("issuer", totals)):
                top = sorted([x for x in profits if x > 0], reverse=True)[:m]
                agree(s[f"ex_{label}{m}_usd"], sum(totals)-sum(top))


def check_documents(data, cases):
    docs = read(HOME/"episode_documents.csv")
    fixed = data[data.window.eq("test")].sort_values("pnl")
    assert fixed.pnl.is_unique or not fixed.iloc[[4, -5]].pnl.isin(fixed.iloc[5:-5].pnl).any()
    selected = pd.concat([fixed.tail(5).iloc[::-1], fixed.head(5)], ignore_index=True)
    pd.testing.assert_frame_equal(cases[selected.columns], selected)
    assert list(cases["tail"]) == ["highest"]*5+["lowest"]*5
    match = cases[cases.accession.ne("")]
    assert set(zip(match.cik, match.accession)) == set(zip(docs.cik, docs.accession))
    for (cik, code), work in docs.groupby(DOC):
        assert work.kind.eq("8-K").sum() == 1 and len(work) <= 2
        assert work.bytes.gt(0).all() and work.sha256.str.fullmatch(r"[a-f0-9]{64}").all()
        prefix = f"https://www.sec.gov/Archives/edgar/data/{cik}/{code.replace('-', '')}/"
        assert work.url.str.fullmatch(re.escape(prefix)+r"[\w.-]+\.html?").all()
        if len(work) == 2:
            assert work.kind.str.startswith("EX-99").sum() == 1
    assert cases.documents.eq(cases.accession.map(docs.accession.value_counts()).fillna(0)).all()


def run(root=HOME/"results"):
    dest = root/"test"
    data = read(dest/"episodes.csv.gz")
    compare_book(data, dest)
    calendar_checks(data)
    groups(data, read(dest/"episode_summary.csv"))
    check_documents(data, read(dest/"episode_cases.csv"))
    print("Independently checked", len(data), "issuer exposures, six windows and ten extreme cases")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    run(cli.parse_args().out)
