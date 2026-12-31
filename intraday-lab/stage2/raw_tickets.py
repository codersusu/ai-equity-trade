"""Trace each published primary execution to the exact source minute.

No broker connection. Default checks the recorded monthly inventory against
the ledgers, with no network or private observations required. With --run,
read the full original archives independently of the research panels. Obtain
only missing months with --download and keep the downloaded bytes in memory.
"""
import argparse
from collections import Counter, defaultdict
from datetime import date
import gc
import hashlib
import io
import json
import math
from pathlib import Path
import tempfile
import time

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from inputs import CACHE, HOME, OLD, RAW, hf, obtain
from quick_check import HALF, money, near, records, settlement_paused, slots


PINS = HOME/"ticket_checks.csv"
FIELDS = ["ticker", "timestamp", "open", "high", "low", "close", "volume"]
ORDER = ["orders", "fills", "delayed_exits", "unconfirmed", "missing_entry", "size",
         "budget", "limited", "over_one", "stock_days"]


def load_orders():
    """Recover settled funds immediately before each day's decision."""
    by_month = defaultdict(list)
    for window in ("develop", "validate", "test"):
        path = HOME/"results"/("test" if window == "test" else "validate")/window
        group = defaultdict(list)
        for file in ("trades", "missed"):
            for t in records(path/(file+".csv.gz")):
                assert t["window"] == window
                group[t["rule"], t["date"]].append(t)
        days = list(records(path/"daily.csv.gz"))
        names = {name for name, _ in group}
        assert len(names) == 42
        for name in sorted(names):
            nav, pending = 30_000., 0.
            for row in days:
                stamp = row["date"]
                if not settlement_paused(date.fromisoformat(stamp)):
                    pending = 0.
                available = nav-pending
                tickets = group.pop((name, stamp), [])
                assert len(tickets) <= slots(name) and available >= 0
                pnl = 0.
                for t in tickets:
                    t["budget"] = available/slots(name)
                    t["opening_nav"] = nav
                    by_month[stamp[:7]].append(t)
                    if "reason" not in t:
                        debit, credit = money(t)
                        pnl += credit-debit
                        pending += credit
                near(pnl/nav, row[name+"/base"], name+" daily", 2e-10)
                nav += pnl
        assert not group
    return by_month


def referenced_bars(source, keys):
    """Use time-zone conversion and symbol-day membership, not panel row numbers."""
    file = pq.ParquetFile(source)
    raw = file.metadata.num_rows
    if not keys:
        return {}, Counter(raw=raw)
    tickers = pa.array(sorted({s for _, s in keys}))
    wanted = pd.MultiIndex.from_tuples(sorted(keys))
    parts = []
    for batch in file.iter_batches(batch_size=524288, columns=FIELDS, use_threads=False):
        select = pc.is_in(batch.column(0), value_set=tickers)
        if not pc.any(select).as_py():
            continue
        x = batch.filter(select).to_pandas()
        clock = x.pop("timestamp").dt.tz_convert("America/New_York")
        x["minute"] = clock.dt.hour*60+clock.dt.minute-570
        # The archive covers e.g. pre-market and exactly 16:00; neither is a mark here.
        x["session"] = clock.dt.tz_localize(None).dt.normalize()
        pick = x.minute.between(0, 389) & pd.MultiIndex.from_arrays([x.session, x.ticker]).isin(wanted)
        if pick.any():
            assert clock[pick].eq(clock[pick].dt.floor("min")).all()
            parts.append(x.loc[pick].copy())
    return group_marks(pd.concat(parts, ignore_index=True), raw)


def group_marks(x, raw):
    ix = ["session", "ticker", "minute"]
    unique = x.drop_duplicates()
    conflicted = unique.duplicated(ix, keep=False)
    obs = unique.loc[~conflicted]
    good = (np.isfinite(obs[["open", "high", "low", "close", "volume"]]).all(axis=1)
            & obs.open.between(obs.low, obs.high) & obs.close.between(obs.low, obs.high)
            & obs.low.gt(0) & obs.volume.gt(0))
    clean = obs[good].sort_values(ix)
    groups = {}
    for (d, s), g in clean.groupby(ix[:2], sort=False):
        groups[str(d.date()), s] = dict(zip(g.minute, zip(g.open, g.close, g.volume, strict=True), strict=True))
    counts = Counter(raw=raw, rows=len(x), exact=len(x)-len(unique),
                     conflicts=len(unique.loc[conflicted].drop_duplicates(ix)), invalid=int((~good).sum()),
                     retained=len(clean))
    return groups, counts


def audit(t, bars, digest):
    tag = (t["date"], t["rule"], t["symbol"])
    offset = int(t["entry_min"])
    decision = offset-1
    assert 0 < decision < offset < 390 and decision-1 in bars, tag
    reference = bars[decision-1][1]
    prior = sum(bars[i][2] for i in range(max(0, decision-5), decision) if i in bars)
    limit = math.floor(prior*.01)
    desired = math.floor(.9*t["budget"]/reference)
    qty = min(limit, desired)
    c = Counter(orders=1, limited=int(limit < desired))
    buy = bars.get(offset)
    evidence = [*tag, decision, reference, prior, qty, buy]
    if "reason" in t:
        why = "size" if not qty else "missing_entry" if buy is None else "budget"
        assert t["reason"] == why and why != "budget", (tag, why, t["reason"])
        c[why] += 1
        evidence.append(why)
    else:
        assert int(t["decide"]) == decision and int(t["entry_plan"]) == offset, tag
        assert buy is not None and qty == int(t["requested"]) == int(t["qty"]) > 0, (tag, qty, t["qty"])
        entry, _, volume = buy
        planned = int(t["exit_plan"])
        end = next((i for i in range(planned, 390) if i in bars), 390)
        assert offset < planned and int(t["exit_min"]) == end, (tag, planned, end)
        assert (end == 390) == bool(int(t["outage"])), tag
        if end == 390:
            exit_price, exit_volume = bars[max(bars)][1], None
            assert not t["sell_pct"], tag
            c["unconfirmed"] += 1
        else:
            exit_price, _, exit_volume = bars[end]
            near(qty/exit_volume*100., t["sell_pct"], str(tag), 1e-8)
            c["delayed_exits"] += int(end > planned)
        c["over_one"] += int(qty > .01*volume or (exit_volume is not None and qty > .01*exit_volume))
        c["fills"] += 1
        near(qty/volume*100., t["buy_pct"], str(tag), 1e-8)
        # Gross difference and total turnover jointly identify both marks.
        near((exit_price-entry)*qty, t["gross"], str(tag))
        near((entry+exit_price)*qty*HALF.get(t["group"], 2.)/1e4, t["spread"], str(tag))
        near((exit_price/entry-1)*1e4, t["gross_bp"], str(tag), 1e-7)
        near(.005*qty*exit_price if end == 390 else 0., t["outage_cost"], str(tag))
        debit, _ = money(t)
        assert debit <= t["budget"]+1e-6
        evidence.extend([planned, end, exit_price, exit_volume])
    digest.update((json.dumps(evidence, separators=(",", ":"), allow_nan=False)+"\n").encode())
    return c


def month(source, tickets, observer=None):
    keys = {(pd.Timestamp(t["date"]), t["symbol"]) for t in tickets}
    bars, counts = referenced_bars(source, keys)
    assert len(bars) == len(keys)
    counts["stock_days"] = len(keys)
    digest = hashlib.sha256()
    for t in sorted(tickets, key=lambda a: (a["date"], a["rule"], a["symbol"])):
        counts.update(audit(t, bars[t["date"], t["symbol"]], digest))
    if observer is not None:
        observer(tickets, bars)
    keys = ["raw", "rows", "exact", "conflicts", "invalid", "retained"]+ORDER
    return {**{k: counts[k] for k in keys}, "marks_sha256": digest.hexdigest()}


def rows():
    return {r["file"][5:12]: r for r in hf() if r["file"].startswith("finn-")}


def check_record(r, tickets, frozen):
    assert frozen["month"] == r["month"]
    assert int(r["raw"]) == int(frozen["raw"])
    done = [t for t in tickets if not t.get("reason")]
    missed = Counter(t["reason"] for t in tickets if t.get("reason"))
    delayed = sum(int(t["exit_plan"]) < int(t["exit_min"]) < 390 for t in done)
    assert int(r["orders"]) == len(tickets) and int(r["fills"]) == len(done)
    assert int(r["delayed_exits"]) == delayed
    assert int(r["unconfirmed"]) == sum(int(t["outage"]) for t in done)
    for key in ("missing_entry", "size", "budget"):
        assert int(r[key]) == missed[key]
    assert int(r["stock_days"]) == len({(t["date"], t["symbol"]) for t in tickets})
    assert int(r["over_one"]) == sum(float(t["buy_pct"]) > 1 or float(t["sell_pct"] or 0.) > 1 for t in done)
    assert int(r["limited"]) in range(len(tickets)+1)
    assert int(r["rows"]) >= int(r["retained"]) >= int(r["stock_days"])
    assert len(bytes.fromhex(r["marks_sha256"])) == 32


def run(download=False, subset="all", first="2014-12", last="2026-03", reduce=False, out=None,
        *, risk=False):
    if not __debug__:
        raise RuntimeError("Run without -O")
    tickets = load_orders()
    snapshot = {r["month"]: r for r in records(HOME/"minute_audit.csv")}
    source = rows()
    assert len(snapshot) == 136 and set(snapshot) == set(source)
    if out is None and not PINS.exists():
        raise FileNotFoundError(PINS)
    published = list(records(PINS)) if PINS.exists() else []
    pins = {r["month"]: r for r in published}
    if PINS.exists():
        assert len(pins) == len(published) == len(snapshot) and set(pins) == set(snapshot)
    if reduce:
        import bars
        frozen = bars.coverage_set(download=download)
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    total = Counter()
    for m, r in sorted(source.items()):
        if not first <= m <= last:
            continue
        available = (OLD/r["file"]).exists() or (RAW/r["file"]).exists()
        if subset != "all" and available != (subset == "local"):
            continue
        if out is None:
            record = pins[m]
        else:
            tick = time.monotonic()
            path = obtain(r, download=download, persist=False)
            def reader():
                return pa.BufferReader(path.getbuffer()) if isinstance(path, io.BytesIO) else path
            try:
                observer = None
                if risk:
                    from mark_paths import save_month
                    def observer(orders, bars):
                        save_month(m, orders, bars, out)
                record = dict(month=m, **month(reader(), tickets[m], observer))
                if reduce:
                    # Optional byte-for-byte regeneration of all four panel types.
                    with tempfile.TemporaryDirectory(dir=out) as tmp:
                        generated = bars.month_job(r, reader(), directory=Path(tmp), frozen=frozen)
                    assert all(str(generated[k]) == v for k, v in snapshot[m].items()), m
            finally:
                if isinstance(path, io.BytesIO):
                    path.close()
                del path
                gc.collect()
            if pins:
                assert {k: str(v) for k, v in record.items()} == pins[m], m
            (out/(m+".json")).write_text(json.dumps(record, sort_keys=True))
            print(m, "raw", record["raw"], "orders", record["orders"],
                  "seconds", round(time.monotonic()-tick, 2), flush=True)
        check_record(record, tickets[m], snapshot[m])
        total.update({k: int(record[k]) for k in ORDER})
        total["months"] += 1
    if not total["months"]:
        raise ValueError("No matching months")
    print("From raw source" if out else "Inventory from published records", dict(total), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--run", action="store_true", help="Read original monthly archives")
    cli.add_argument("--download", action="store_true",
                     help="Fetch missing months in memory. --reduce also caches two index files.")
    cli.add_argument("--reduce", action="store_true", help="Also reproduce the 544 monthly panels")
    cli.add_argument("--risk", action="store_true", help="Also reconstruct intraday drawdowns at observed marks")
    cli.add_argument("--subset", choices=["all", "local", "remote"], default="all")
    cli.add_argument("--first", default="2014-12")
    cli.add_argument("--last", default="2026-03")
    cli.add_argument("--out", type=Path, default=CACHE/"ticket_audit")
    args = cli.parse_args()
    if not args.run and (args.reduce or args.download or args.risk):
        cli.error("--reduce, --risk and --download require --run")
    run(args.download, args.subset, args.first, args.last, args.reduce, args.out if args.run else None,
        risk=args.risk)
