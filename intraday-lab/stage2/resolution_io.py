"""Group valid one-minute input into five-minute buckets on the same tape.

No new provider or account. Keep only the history and order clocks needed
to separate eligibility, ranking and execution. Both pricing clocks must
be available to either ranking, including on days with missing minutes.
"""
import argparse
from collections import Counter
import gc
import io
import time

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

import bars
from inputs import CACHE, HOME, OLD, RAW, hf, obtain, sha
from scoring import publish

MONTHS = bars.MONTHS[-40:]
assert MONTHS[0] == "2022-12" and MONTHS[-1] == "2026-03"
FOLDER = CACHE/"resolution"
PIN = HOME/"resolution_inputs.csv"
KEYS = ["symbol", "day"]
FIVE = "o20 v20 o25 v25 x385 v385 last".split()
ONE = "o16 v16 o20 v20 x385 v385 t385 x387 v387 t387".split()


def regroup(a):
    """a in O/H/L/C/V order. One row per symbol-day, no after-market."""
    n = a.shape[1]
    o, h, low, c, v = a.reshape(5, n, 78, 5)
    valid = np.isfinite(o)
    i = valid.argmax(axis=2)
    j = 4-valid[:, :, ::-1].argmax(axis=2)
    first = np.take_along_axis(o, i[..., None], axis=2)[:, :, 0]
    last = np.take_along_axis(c, j[..., None], axis=2)[:, :, 0]
    checks = valid.any(2)
    high = np.fmax.reduce(h, axis=2)
    minimum = np.fmin.reduce(low, axis=2)
    shares = np.where(checks, np.nansum(v, axis=2), np.nan)
    assert np.array_equal(checks, np.isfinite(last))
    assert np.all(high[checks] >= np.maximum(first[checks], last[checks]))
    assert np.all(minimum[checks] <= np.minimum(first[checks], last[checks]))
    return first, high, last, shares


def compress(a):
    o, h, c, v = regroup(a)
    n = a.shape[1]
    trailing = 77-np.isfinite(c[:, ::-1]).argmax(1)
    final = c[np.arange(n), trailing]
    dv = (c[:, :3]*v[:, :3]).sum(axis=1)
    first = a[0]
    assert np.isfinite(final).all()
    daily = dict(minutes=np.isfinite(first).sum(1).astype("int16"),
        bars=np.isfinite(o).sum(axis=1).astype("int16"), dollars=np.nansum(c*v, axis=1),
        close=c[:, -1], dv15=dv)
    # Broad storage union. A qualifying 1m observation may fail the 5m
    # floor and vice versa. Apply their actual screens after reading.
    dv1 = np.nansum(a[3, :, :15]*a[4, :, :15], axis=1)
    one = (dv1 >= 500_000.) & (a[3, :, 14] >= 10.)
    five = (dv >= 500_000.) & (c[:, 2] >= 10.)
    keep = one | five
    session = dict(o0=o[:, 0], h5=h[:, 0], c4=c[:, 0], c14=c[:, 2],
                   cap15=np.floor(v[:, 2]*.01), o20=o[:, 4], v20=v[:, 4],
                   o25=o[:, 5], v25=v[:, 5], x385=o[:, -1], v385=v[:, -1], last=final)
    for k in (16, 20):
        session[f"m_o{k}"], session[f"m_v{k}"] = first[:, k], a[4, :, k]
    for k in (385, 387):
        available = np.isfinite(first[:, k:])
        position = k+available.argmax(1)
        real = available.any(1)
        session[f"m_t{k}"] = np.where(real, position, 390).astype("int16")
        session[f"m_x{k}"] = np.where(real, first[np.arange(n), position], final)
        session[f"m_v{k}"] = np.where(real, a[4, np.arange(n), position], np.nan)
    return daily, keep, session


def independent(a, day, early, j):
    """Sequential Python loop over valid minutes, including sparse days."""
    x = a[:, j]
    store = {}
    for minute in np.flatnonzero(np.isfinite(x[0])):
        entry = store.setdefault(minute//5, [x[0, minute], x[1, minute], None, 0.])
        entry[1] = max(entry[1], x[1, minute])
        entry[2] = x[3, minute]
        entry[3] += x[4, minute]
    absent = [np.nan]*4
    def cell(k, i):
        return store.get(k, absent)[i]
    assert day["bars"][j] == len(store)
    cols = ("o0", "h5", "c4", "c14", "cap15", *FIVE)
    expected = [cell(0, 0), cell(0, 1), cell(0, 2), cell(2, 2), np.floor(.01*cell(2, 3)),
                cell(4, 0), cell(4, 3), cell(5, 0), cell(5, 3), cell(77, 0), cell(77, 3),
                cell(max(store), 2)]
    np.testing.assert_allclose([early[c][j] for c in cols], expected, atol=1e-10, rtol=0.)
    np.testing.assert_allclose([day[k][j] for k in ("close", "dollars", "dv15")],
            [cell(77, 2), sum(x[2]*x[3] for x in store.values()),
             sum(cell(k, 2)*cell(k, 3) for k in range(3))], atol=1e-6, rtol=1e-12)


def shrink(frame, names, n, metrics, tables):
    ix = frame.index.to_numpy()
    keys, starts = np.unique(ix//391, return_index=True)
    starts = np.r_[starts, len(frame)]
    for start in range(0, len(keys), 2048):
        batch = keys[start:start+2048]
        end = start+len(batch)
        section = slice(starts[start], starts[end])
        minutes = ix[section] % 391
        row = np.repeat(np.arange(len(batch)), np.diff(starts[start:end+1]))
        a = np.full((5, len(batch), 391), np.nan)
        for k, field in enumerate(bars.FIELDS):
            a[k, row, minutes] = frame[field].to_numpy()[section]
        active = np.isfinite(a[0, :, :390]).any(1)
        metrics["after_only"] += int((~active).sum())
        if not active.any():
            continue
        a, batch = a[:, active, :390], batch[active]
        daily, keep, early = compress(a)
        metrics["valid_rth"] += int(daily["minutes"].sum())
        metrics["buckets"] += int(daily["bars"].sum())
        for j in np.unique([daily["bars"].argmin(), daily["bars"].argmax()]):
            independent(a, daily, early, j)
            metrics["samples"] += 1
        base = dict(symbol=names[batch//n], day=(batch % n).astype("int16"))
        tables["history"].append(pd.DataFrame({**base, **daily}))
        if keep.any():
            tables["orders"].append(pd.DataFrame(
                {k: col[keep] for k, col in {**base, **early}.items()}))


def extract(row, source):
    m = row["file"][5:12]
    if m not in MONTHS:
        raise ValueError(m)
    FOLDER.mkdir(exist_ok=True, parents=True)
    if isinstance(source, io.BytesIO):
        source.seek(0)
    started = time.monotonic()
    cal = bars.calendar(m)
    ref = pd.read_csv(HOME/"minute_audit.csv").set_index("month").loc[m]
    data = {"history": [], "orders": []}
    cols = "raw rth_and_1600 valid_rth invalid exact_duplicates conflicting_keys after_only".split()
    metrics = Counter(dict.fromkeys(cols, 0))
    seen = set()
    pf = pq.ParquetFile(source)
    for section in bars.pieces(pf):
        grid, names = bars.normalize(section, cal, metrics)
        assert not seen.intersection(names)
        seen.update(names)
        shrink(grid, names, len(cal.dates), metrics, data)
    assert metrics["raw"] == pf.metadata.num_rows and len(seen) == ref.symbols
    assert all(metrics[k] == ref[k] for k in cols)
    h, g = (pd.concat(v, ignore_index=True).set_index(KEYS, verify_integrity=True).sort_index()
            for v in data.values())
    original = pd.read_parquet(bars.MONTHLY/f"{m}-daily.parquet").set_index(KEYS)
    assert len(h) == ref.daily and h.index.equals(original.index)
    np.testing.assert_array_equal(h.minutes, original.minutes)
    ix = original.close.notna()
    np.testing.assert_allclose(h.close[ix], original.close[ix], rtol=0., atol=0.)
    opening = pd.read_parquet(bars.MONTHLY/f"{m}-opening.parquet").set_index(KEYS)
    shared = g.index.intersection(opening.index)
    assert len(shared) > 0
    np.testing.assert_allclose(g.loc[shared, ["m_"+k for k in ONE]], opening.loc[shared, ONE],
                               rtol=0., atol=0., equal_nan=True)
    run = dict(month=m, sha256=row["sha256"], **metrics, paired=len(shared))
    for label, table in [("history", h.drop(columns="minutes")), ("orders", g)]:
        path = FOLDER/f"{m}-{label}.parquet"
        table.reset_index().to_parquet(path, compression="zstd", compression_level=5, index=False)
        run[label] = len(table)
        run[label+"_sha256"] = sha(path)
    publish(pd.DataFrame([run]), FOLDER/f"{m}.csv")
    print("Aggregated", m, metrics["buckets"], "bins,", len(shared), "shared clocks,",
          round(time.monotonic()-started, 1), "seconds", flush=True)


def valid(m):
    if not (FOLDER/f"{m}.csv").exists():
        return False
    x = pd.read_csv(FOLDER/f"{m}.csv").iloc[0]
    return x.month == m and all(x[t+"_sha256"] == sha(FOLDER/f"{m}-{t}.parquet")
                                for t in ("history", "orders"))


def run(download=False, only="all"):
    rows = {r["file"][5:12]: r for r in hf() if r["file"].startswith("finn-")}
    subset = []
    for m in MONTHS:
        r = rows[m]
        local = (OLD/r["file"]).exists() or (RAW/r["file"]).exists()
        if only != "all" and local != (only == "local"):
            continue
        if not valid(m):
            source = obtain(r, download, False)
            try:
                extract(r, source)
            finally:
                if isinstance(source, io.BytesIO):
                    source.close()
            del source
            gc.collect()
        assert valid(m)
        subset.append(pd.read_csv(FOLDER/f"{m}.csv"))
    if not subset:
        return
    results = pd.concat(subset, ignore_index=True)
    assert len(results) == len(subset)
    if PIN.exists():
        known = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(results, known[known.month.isin(results.month)].reset_index(drop=True))
    elif only == "all":
        assert results.month.tolist() == MONTHS
        publish(results, FOLDER/PIN.name)
    print("Verified", len(results), "month(s) with", results.buckets.sum(), "five-minute bars", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--only", choices=["all", "local", "remote"], default="all")
    run(**vars(cli.parse_args()))
