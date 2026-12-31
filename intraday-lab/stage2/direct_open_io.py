"""Version-matched direct 15-minute observations for plan §34.

The original 5-minute files remain immutable. For Toronto, re-read the
pinned 5-minute region to compare the component bars' first prices.
"""
import argparse
from collections import Counter
import hashlib
import io
import re
import zipfile

import numpy as np
import pandas as pd

from inputs import CACHE, HOME, sha
from later_io import span, decode, FIELDS
from market import valid_ohlc
import pacific_io as p
from scoring import publish

PIN = HOME/"direct_open_inputs.csv"
FOLDER = CACHE/"direct_open"
SPAN = {"jp": (1786, 79368769), "ca": (1789, 26785911)}
STARTS = {"jp": [0, 30], "ca": [0, 9]}


def sample(table, exchange, stamps, starts, symbol, counts):
    a = stamps.get_indexer(table.Datetime)
    t = table.loc[a >= 0, FIELDS].copy()
    a = a[a >= 0]
    t.columns = t.columns.str.lower()
    good = valid_ohlc(t)
    ambiguous = pd.Index(a).duplicated(keep=False)
    ok = good & ~ambiguous
    counts["raw"] += len(table)
    counts["requested_rows"] += len(t)
    counts["invalid"] += int((~good).sum())
    counts["duplicates"] += int(ambiguous.sum())
    counts["kept"] += int(ok.sum())
    v = np.full((len(stamps), 3), np.nan)
    v[a[ok]] = t[["open", "close", "volume"]].to_numpy(dtype=float)[ok]
    values = v.reshape(len(p.DATES[exchange]), len(starts), 3)
    r = dict(symbol=symbol, day=np.arange(len(values), dtype="int16"))
    for j, i in enumerate(starts):
        for k, field in enumerate(("open", "close", "volume")):
            r[f"{field}{i}"] = values[:, j, k]
    return pd.DataFrame(r)


def companion(table, name, grid, stats):
    cube = p.cubes(table, "ca", grid, stats)
    o, _, _, c, v = cube
    x = p.reduce_cube(name, cube, "ca")
    for start in STARTS["ca"]:
        x[f"o{start}"] = o[:, start]
        x[f"c{start+2}"] = c[:, start+2]
        x[f"dv{start}"] = (c[:, start:start+3]*v[:, start:start+3]).sum(axis=1)
    return x


def prepare(exchange):
    FOLDER.mkdir(exist_ok=True, parents=True)
    version, total, directory, five_start, five_end, expected, tag = p.ARCHIVES[exchange]
    url = f"{p.DATA}{exchange}?datasetVersionNumber={version}"
    old = pd.read_csv(p.PIN).set_index(["market", "part"])
    source = []

    def get(group, lo, hi, digest=None):
        data = span(lo, hi, source=url, total=total)
        value = hashlib.sha256(data.getbuffer()).hexdigest()
        if digest:
            assert digest == value
        if PIN.exists():
            assert pd.read_csv(PIN).set_index(["market", "part"]).at[(exchange, group), "sha256"] == value
        source.append(dict(market=exchange, part=group, url=url, offset=lo, bytes=hi-lo, sha256=value))
        data.seek(0)
        return data

    tail = get("directory", directory, total, tag)
    with zipfile.ZipFile(tail) as z:
        members = sorted(z.infolist(), key=lambda item: item.header_offset)
    chosen = [i for i, t in enumerate(members) if t.filename.startswith(f"stocks_{exchange}/15m/")]
    first, end = SPAN[exchange]
    assert len(chosen) == expected and chosen == list(range(chosen[0], chosen[-1]+1))
    assert members[chosen[0]].header_offset+directory == first
    assert members[chosen[-1]+1].header_offset+directory == end
    data = get("direct", first, end)
    blocks = []
    stats = Counter()
    grid = p.grid(exchange)
    starts = STARTS[exchange]
    targets = pd.Index(grid.to_numpy().reshape(len(p.DATES[exchange]), -1)[:, starts].ravel())
    seen = set()
    for path, raw in decode([members[i] for i in chosen], data, directory-first):
        stats["crc_ok"] += 1
        name = path.split("/")[-1].removesuffix(".csv")
        if exchange == "jp" and not re.fullmatch(r"[0-9][0-9A-Z]{3}\.T", name):
            continue
        if exchange == "ca" and name not in p.FUNDS:
            continue
        assert name not in seen
        seen.add(name)
        table = pd.read_csv(io.BytesIO(raw), usecols=["Datetime", *FIELDS], dtype={"Datetime": str})
        blocks.append(sample(table, exchange, targets, starts, name, stats))
        if len(seen) % 750 == 0:
            print(exchange, len(seen), flush=True)
    assert expected == stats["crc_ok"]
    b = pd.concat(blocks, ignore_index=True)
    c = pd.read_parquet(p.CACHED/f"{exchange}.parquet")
    assert set(b.symbol) == set(c.symbol)
    pd.testing.assert_frame_equal(b[["symbol", "day"]], c[["symbol", "day"]])
    if exchange == "ca":
        extra = get("five", five_start, five_end, old.at[("ca", "five"), "sha256"])
        x = []
        audit = Counter()
        for path, raw in p.members(tail, extra, "ca"):
            name = path.split("/")[-1].removesuffix(".csv")
            if name in p.FUNDS:
                table = pd.read_csv(io.BytesIO(raw), usecols=["Datetime", *FIELDS], dtype={"Datetime": str})
                x.append(companion(table, name, grid, audit))
        r = pd.concat(x, ignore_index=True)
        pd.testing.assert_frame_equal(r[list(c)], c, check_exact=True)
        b = pd.concat([b, r[[k for k in r if k not in c]]], axis=1)
    dest = FOLDER/f"{exchange}.parquet"
    b.to_parquet(dest, compression="zstd", index=False)
    digest = sha(dest)
    for row in source:
        row.update(file=dest.name, panel_sha256=digest, observations=len(b), tickers=len(seen), **dict(stats))
    publish(pd.DataFrame(source), FOLDER/f"{exchange}.csv")
    print(exchange, len(b), stats, flush=True)


def check(place):
    p.check(place)
    token = pd.read_csv(FOLDER/f"{place}.csv")
    assert token.market.eq(place).all() and token.panel_sha256.eq(sha(FOLDER/f"{place}.parquet")).all()
    if PIN.exists():
        a = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(token, a[a.market.eq(place)].reset_index(drop=True))
    return token


def run(download=False):
    data = []
    for exchange in p.ARCHIVES:
        if download and not (FOLDER/f"{exchange}.csv").exists():
            prepare(exchange)
        data.append(check(exchange))
    publish(pd.concat(data, ignore_index=True), FOLDER/PIN.name)
    print("Verified direct opens", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    run(cli.parse_args().download)
