"""Build the frozen decision panel. Local caches retain private prices.

No held-out performance is computed by this file. Cache reads require an
exact digest of the registered code/snapshot inputs. The validation run
commits a decision hash per account to compare with the full-history build.
"""
import hashlib
import json
from dataclasses import fields

import numpy as np
import pandas as pd

from bars import MONTHS, CATEGORIES, verify
from fund_rules import fund_plans, load_panel, observe_plans
from inputs import CACHE, HOME, PARENT, sha, hf
import insiders
import fundamentals
from ledger import CAL, Observation, Plan, PrintPair, WINDOWS
from scoring import nominate, OUT, publish
from stock_rules import build, STOCKS

PLAN_FIELDS = [f.name for f in fields(Plan)]
PRINT_FIELDS = [f.name for f in fields(PrintPair)]
FIELDS = PLAN_FIELDS + [kind+"_"+k for kind in ["base", "late"] for k in PRINT_FIELDS]
DECISION_CODE = ["bars.py", "fund_rules.py", "issuers.py", "pools.py", "notices.py", "stock_rules.py",
                 "insiders.py", "fundamentals.py", "ledger.py", "clock_audit.py", "inputs.py",
                 "account.py", "signals.py", "market.py", "cycle.py", "sources.py"]


def group_digest():
    inputs = [HOME/r for r in DECISION_CODE]
    inputs = [x if x.exists() else PARENT/x.name for x in inputs]
    files = inputs+[HOME/n for n in ["hf_inputs.csv", "index_inputs.csv", "bls_inputs.csv",
                  "insider_inputs.csv", "etf_inputs.csv", "owner_review.csv", "results/selection.csv"]]
    files.extend([PARENT/n for n in ["archive_inputs.csv", "fomc.csv", "stocks.csv"]])
    return hashlib.sha256("\n".join(f"{p.name} {sha(p)}" for p in files).encode()).hexdigest()


def content(obs):
    p, a, b = obs.plan, obs.base, obs.late
    return tuple(getattr(p, k) for k in PLAN_FIELDS)+tuple(
        getattr(point, k) for point in (a, b) for k in PRINT_FIELDS)


def make_obs(values):
    first, width = len(PLAN_FIELDS), len(PRINT_FIELDS)
    return Observation(Plan(*values[:first]), PrintPair(*values[first:first+width]),
                       PrintPair(*values[first+width:]))


def write_panel(source, path):
    rows = [(k, *content(obs)) for k, seq in sorted(source.items()) for obs in seq]
    df = pd.DataFrame(rows, columns=["rule"]+FIELDS)
    df.attrs["roster"] = sorted(source)
    df.to_parquet(path, compression="zstd", index=False)


def read_panel(path):
    frame = pd.read_parquet(path)
    result = {k: [] for k in frame.attrs["roster"]}
    for key, g in frame.groupby("rule", sort=False):
        result[key] = [make_obs(row) for row in g[FIELDS].itertuples(index=False, name=None)]
    return result


def decisions(source, end_date):
    stop = len(CAL.before(end_date).dates)
    rows = []
    for name in sorted(source):
        items = [o for o in source[name] if o.plan.day < stop]
        assert len({(o.plan.day, o.plan.symbol) for o in items}) == len(items)
        # Exclude mutable archive bytes. Include reference, sizes, signals,
        # dates, price clocks and both possible print pairs in the digest.
        table = pd.DataFrame([content(o) for o in items], columns=FIELDS)
        table = table.sort_values(["day", "entry", "symbol"])
        data = table.to_csv(index=False, float_format="%.12g", lineterminator="\n")
        rows.append(dict(rule=name, decisions=len(items),
                         sha256=hashlib.sha256(data.encode()).hexdigest()))
    return pd.DataFrame(rows)


def risk_buckets(panel):
    daily = pd.Series(panel.total["SPY"], index=CAL.dates[:panel.end])
    lag_vol = daily.shift().rolling(20, min_periods=16).std()*np.sqrt(252)
    trend = daily.shift().rolling(20, min_periods=16).sum()
    return pd.DataFrame({"vol": np.select([lag_vol < .15, lag_vol < .25, lag_vol >= .25],
                                     ["low", "medium", "high"], default="na"),
                         "trend": np.select([trend >= 0, trend < 0], ["up", "down"], default="na")},
                        index=daily.index)


def make_universe(root, end_date, folder):
    sector = load_panel(end_date)
    sets, single = fund_plans(sector)
    fund = observe_plans(sector, sets)
    single = observe_plans(sector, single)
    winners = pd.read_csv(OUT/"selection.csv")
    fund.update(nominate(single, winners))
    publish(sector.quality, folder/"fund_quality.csv")
    groups = risk_buckets(sector)
    del sector
    equities, audit = build(end_date)
    for k, table in audit.items():
        publish(table, folder/(k+(".csv.gz" if k == "universe" else ".csv")))
    main = {**fund, **{k: equities[k] for k in STOCKS}}
    peers = {k: v for k, v in equities.items() if k.startswith("peer.")}
    assert len(main) == 42 and len(single) == 156 and len(peers) == 3
    write_panel(main, root/"primary.parquet")
    write_panel(single, root/"single.parquet")
    write_panel(peers, root/"peers.parquet")
    groups.to_parquet(root/"regimes.parquet")
    return main, single, peers, groups


def dependency_slice(months, audit):
    """Pin monthly and quarterly data actually available to this pass.

    The first pass may finish while files dated after 2022 are still being
    checked. Later quarterly files cannot silently revise the first pass.
    """
    sources = {r["file"][5:12]: r["sha256"] for r in hf() if r["file"].startswith("finn-")}
    rows = []
    for m in months:
        for kind in CATEGORIES:
            rows.append(("minute", m, kind, sources[m], audit.loc[m, kind+"_sha256"]))
    stop = str(pd.Period(months[-1], freq="Q")).lower()
    for module, name, cuts in [(insiders, "insider", ["links", "purchases"]),
                               (fundamentals, "financial", ["data"])]:
        for q in module.QTRS:
            if q > stop:
                break
            original = pd.read_csv(module.DEST/f"{q}.csv")
            assert original.quarter.to_list() == [q]
            h = original.sha256.iat[0]
            for item in cuts:
                rows.append((name, q, item, h, sha(module.DEST/f"{q}-{item}.csv.gz")))
    return pd.DataFrame(rows, columns=["source", "period", "part", "raw_sha256", "reduced_sha256"])


def materialize(phase, folder, *, reuse=False):
    end_date = WINDOWS[phase][1]
    root = CACHE/"runs"/phase
    root.mkdir(exist_ok=True, parents=True)
    folder.mkdir(exist_ok=True, parents=True)
    pin = root/"meta.json"
    code = group_digest()
    if reuse:
        meta = json.loads(pin.read_text())
        if meta["digest"] != code:
            raise ValueError(f"{phase} decision code changed")
        for key, value in meta["files"].items():
            if sha(root/key) != value:
                raise ValueError(key)
        for key, value in meta["audits"].items():
            if sha(folder/key) != value:
                raise ValueError("Missing or modified output "+key)
    else:
        months = [m for m in MONTHS if m <= end_date[:7]]
        pinset = dependency_slice(months, verify(months))
        if phase == "test":
            key = ["source", "period", "part"]
            ref = pd.read_csv(folder.parent.parent/"validate/audit/files.csv").set_index(key)
            pd.testing.assert_frame_equal(ref, pinset.set_index(key).loc[ref.index])
        publish(pinset, folder/"files.csv")
        make_universe(root, end_date, folder)
        meta = {"digest": code, "files": {p.name: sha(p) for p in root.glob("*.parquet")},
                "audits": {p.name: sha(p) for p in folder.glob("*.csv*")}}
        pin.write_text(json.dumps(meta, indent=2))
    names = ("primary", "single", "peers")
    sets = {k: read_panel(root/(k+".parquet")) for k in names}
    schedule = pd.read_parquet(root/"regimes.parquet")
    assert len(sets["primary"]) == 42 and len(sets["single"]) == 156
    for name, obs in sets.items():
        current = decisions(obs, end_date)
        publish(current, folder/f"{name}_hashes.csv")
        if phase == "test":
            prior = pd.read_csv(folder.parent.parent/"validate"/"audit"/f"{name}_hashes.csv")
            prefix = decisions(obs, WINDOWS["validate"][1])
            pd.testing.assert_frame_equal(prefix, prior)
    return sets["primary"], sets["single"], sets["peers"], schedule
