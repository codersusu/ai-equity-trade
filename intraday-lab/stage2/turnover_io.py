"""Repeat the original NYSE TRF pass for 20 stock pool comparisons.

Use a separate reduced panel, since the four original ledgers were not
allowed to see securities introduced by the later re-ranking study.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from holdout_tape_io import targets
from inputs import CACHE, HOME, OLD
from scoring import OUT, publish
import venue_data as tape

PIN = HOME/"turnover_inputs.csv"
FOLDER = CACHE/"turnover"
RULES = ("N.up", "N.down", "N.break", "X.sec")
POOLS = ("original", "member", "outside", "thin", "union")
GROUP = ["rule", "pool"]
TRIP = GROUP+["date", "symbol"]
COLS = TRIP+["window", "entry_min", "exit_min", "exit_plan", "qty", "outage",
             "gross", "gross_bp", "spread", "pnl", "contribution", "buy_pct", "sell_pct"]


def read(path):
    return pd.read_csv(path, keep_default_na=False, na_values=[""], low_memory=False,
                       float_precision="round_trip")


def orders(root=OUT):
    main = read(root/"test/test/trades.csv.gz").assign(pool="original")
    more = read(root/"test/rerank_trades.csv.gz")
    t = pd.concat([main[COLS], more[COLS]], ignore_index=True)
    t = t[t.rule.isin(RULES) & t.window.eq("test")].copy()
    assert t.pool.isin(POOLS).all() and not t.duplicated(TRIP).any()
    assert t.entry_min.eq(16).all() and t.exit_plan.eq(385).all()
    assert t.qty.gt(0).all() and t.outage.eq(t.exit_min.eq(390)).all()
    # In the stock baseline p=(buy+sell)*2bp and g=sell-buy, in dollars.
    # This identity also handles trades where g is zero.
    t["notional"] = (t.spread/.0002-t.gross)/2
    assert t.notional.gt(0).all()
    np.testing.assert_allclose(1e4*t.gross/t.notional, t.gross_bp, atol=1e-6, rtol=2e-8)
    t["date"] = pd.to_datetime(t.date)
    t["mark"] = t.exit_min.where(t.outage.eq(0), t.exit_plan)
    t["month"] = t.date.dt.strftime("%Y-%m")
    return t.sort_values(TRIP).reset_index(drop=True)


def sources():
    frame = pd.read_csv(HOME/"print_inputs.csv")
    frame["month"] = frame.file.str[6:10]+"-"+frame.file.str[10:12]
    assert set(frame.month) == {str(m) for m in pd.period_range("2023-01", "2026-03", freq="M")}
    assert frame.file.is_unique and frame.month.is_unique and frame.file.str.startswith("FNYXsh").all()
    return frame.assign(center="N")


def additional(root, months):
    """Reduce only the NYSE source when a full reconstruction starts empty."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    book = orders(root)
    return {(r.month, "N"): (targets(book[book.month.eq(r.month)]), FOLDER, PIN)
            for r in sources().itertuples() if r.month in months}


def build(root=OUT, download=False, resume=False, local=False):
    FOLDER.mkdir(parents=True, exist_ok=True)
    source = sources()
    registry = list(source.itertuples())
    registry.sort(key=lambda r: (not (OLD/r.file).exists(), r.month))
    book = orders(root)
    rows = []
    for r in registry:
        if local and not (OLD/r.file).exists():
            continue
        selected = targets(book[book.month.eq(r.month)])
        assert len(selected)
        result = tape.reduce_file(r, selected, download, resume, folder=FOLDER, pin=PIN,
                                  original_source=HOME/"print_inputs.csv")
        assert result["rows"].iat[0] == r.rows and result.sha256.iat[0] == r.sha256
        rows.append(result)
    if not rows:
        raise FileNotFoundError("No matching archives")
    t = pd.concat(rows, ignore_index=True).sort_values("file").reset_index(drop=True)
    if PIN.exists():
        known = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(t, known[known.month.isin(t.month)].reset_index(drop=True))
        if not local:
            pd.testing.assert_frame_equal(t, known)
    elif not local:
        publish(t, FOLDER/PIN.name)
    print("Verified", len(t), "NYSE TRF archive(s),", t.rows.sum(), "reports,", len(book), "positions")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--local", action="store_true", help="limit to available raw ZIPs")
    build(**vars(cli.parse_args()))
