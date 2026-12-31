"""Fixed-vintage bar audit for Tokyo and Toronto. No broker or keys.

Use only the ZIP central directory and the complete 5m region. Decode and
CRC check every 5m member. Keep a reduced panel locally, with no fills for
zero-volume/ambiguous buckets. No need for Yahoo requests or redistribution.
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
from scoring import publish

CACHED = CACHE/"pacific"
PIN = HOME/"pacific_inputs.csv"
ARCHIVES = {
    # version, total, directory, first five, exclusive last, members, directory sha256
    "jp": (7, 676790144, 674908350, 454186099, 618158634, 3870,
           "a1f067e4a3cf2755fbbac1f5ee8a2a54521145df357454a83e9e344e2885dca3"),
    "ca": (6, 184149153, 182321015, 111207225, 159629449, 3755,
           "e1a4043d7051f48a2c6eab621a9a473aa4015e52c06f5a42bc90c221e1e69193"),
}
DATA = "https://www.kaggle.com/api/v1/datasets/download/benjaminpo/finance-dataset-intraday-"
US3 = ["XSP.TO", "XQQ.TO", "XSU.TO"]
CANADA = [s+".TO" for s in ("XIU", "XIC", "XMD", "XCS")]
SECTORS = [s+".TO" for s in ("XEG", "XFN", "XIT", "XMA", "XRE", "XST", "XUT")]
FUNDS = US3+CANADA+SECTORS


def weekdays(start, stop, holidays):
    x = pd.bdate_range("2026-"+start, "2026-"+stop)
    return x[~x.strftime("%m-%d").isin(holidays)]


TOKYO = weekdays("07-15", "12-30", "07-20 08-11 09-21 09-22 09-23 10-12 11-03 11-23".split())
T_CAL = weekdays("09-01", "12-31", ["10-12", "12-25", "12-28"])
TORONTO = T_CAL[(T_CAL >= "2026-09-22") & (T_CAL <= "2026-12-30")]
SHORT = pd.Timestamp("2026-12-24")
DATES = {"jp": TOKYO, "ca": TORONTO}
SESSION = {"jp": np.r_[540:690:5, 750:925:5], "ca": np.arange(570, 960, 5)}
TIMEZONE = {"jp": "Asia/Tokyo", "ca": "America/Toronto"}
WINDOW = {"morning": 0, "delayed": 2, "lunch": 30, "post_lunch": 32}


def grid(exchange):
    """Include blank short-day afternoon slots for stable day/bar positions."""
    offsets = SESSION[exchange]
    days = DATES[exchange].tz_localize(TIMEZONE[exchange])
    x = days.repeat(len(offsets))+pd.to_timedelta(np.tile(offsets, len(days)), unit="min")
    return pd.Index(x.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%S%z"))


def cubes(table, exchange, stamps, stats):
    ids = stamps.get_indexer(table.Datetime)
    width = len(SESSION[exchange])
    ok = ids >= 0
    if exchange == "ca":
        ok &= (ids//width != TORONTO.get_loc(SHORT)) | (ids % width < 42)
    subset = table.loc[ok, FIELDS].copy()
    ids = ids[ok]
    subset.columns = subset.columns.str.lower()
    good = valid_ohlc(subset)
    unambiguous = ~pd.Index(ids).duplicated(keep=False)
    used = good & unambiguous
    stats["raw"] += len(table)
    stats["regular"] += len(subset)
    stats["bad_bar"] += int((~good).sum())
    stats["duplicates"] += int((~unambiguous).sum())
    stats["zero_volume"] += int(subset.volume.eq(0).sum())
    stats["kept"] += int(used.sum())
    selected = np.full((len(stamps), 5), np.nan)
    selected[ids[used]] = subset.to_numpy(dtype=float)[used]
    return selected.T.reshape(5, -1, width)


def reduce_cube(name, cube, exchange):
    o, h, _, c, v = cube
    nb, width = o.shape
    last = width-1-np.isfinite(o[:, ::-1]).argmax(axis=1)
    result = dict(symbol=name, day=np.arange(nb, dtype="int16"),
                  bars=np.isfinite(o).sum(axis=1).astype("int16"),
                  last=c[np.arange(nb), last], last_id=last.astype("int16"))
    if exchange == "jp":
        result.update(turnover=np.nansum(c*v, axis=1), prior_end=c[:, 64], noon=c[:, 29])
        for start in WINDOW.values():
            result[f"dv{start}"] = (c[:, start:start+3]*v[:, start:start+3]).sum(axis=1)
            result[f"h{start}"] = h[:, start]
            result[f"c{start}"] = c[:, start]
            result[f"c{start+2}"] = c[:, start+2]
            result[f"v{start+2}"] = v[:, start+2]
            result[f"o{start}"] = o[:, start]
        clocks = [s+j for s in WINDOW.values() for j in (4, 5)]+[63, 64]
    else:
        for i in (0, 1, 11, 12):
            result[f"c{i}"] = c[:, i]
            result[f"v{i}"] = v[:, i]
        clocks = [2, 3, 4, 13, 14, 15, 76, 77]
    for i in clocks:
        result[f"o{i}"] = o[:, i]
        result[f"v{i}"] = v[:, i]
    return pd.DataFrame(result)


def members(index, section, exchange):
    _, _, directory, start, stop, size, _ = ARCHIVES[exchange]
    with zipfile.ZipFile(index) as part:
        files = sorted(part.infolist(), key=lambda p: p.header_offset)
    selected = [j for j, p in enumerate(files) if p.filename.startswith(f"stocks_{exchange}/5m/")]
    assert len(selected) == size and selected == list(range(selected[0], selected[-1]+1))
    assert files[selected[0]].header_offset+directory == start
    assert files[selected[-1]+1].header_offset+directory == stop
    assert len(set(files[j].filename for j in selected)) == size
    yield from decode([files[j] for j in selected], section, directory-start)


def prepare(exchange):
    CACHED.mkdir(exist_ok=True, parents=True)
    version, total, directory, first, end, size, tag = ARCHIVES[exchange]
    url = f"{DATA}{exchange}?datasetVersionNumber={version}"
    source = []
    for portion, lower, upper in (("directory", directory, total), ("five", first, end)):
        data = span(lower, upper, source=url, total=total)
        digest = hashlib.sha256(data.getbuffer()).hexdigest()
        if portion == "directory":
            assert digest == tag
            index = data
        elif PIN.exists():
            pin = pd.read_csv(PIN).set_index(["market", "part"])
            assert digest == pin.at[(exchange, portion), "sha256"]
        data.seek(0)
        source.append(dict(market=exchange, part=portion, version=version, url=url, total=total,
                           offset=lower, bytes=upper-lower, sha256=digest))
        print(exchange, portion, digest, flush=True)
    stamps = grid(exchange)
    assert stamps.is_unique and len(stamps) == len(DATES[exchange])*len(SESSION[exchange])
    stats = Counter()
    groups = []
    seen = set()
    for path, raw in members(index, data, exchange):
        stats["crc_ok"] += 1
        name = path.split("/")[-1].removesuffix(".csv")
        if exchange == "jp" and not re.fullmatch(r"[0-9][0-9A-Z]{3}\.T", name):
            continue
        if exchange == "ca" and name not in FUNDS:
            continue
        assert name not in seen
        seen.add(name)
        table = pd.read_csv(io.BytesIO(raw), usecols=["Datetime", *FIELDS], dtype={"Datetime": str})
        groups.append(reduce_cube(name, cubes(table, exchange, stamps, stats), exchange))
        if len(seen) % 500 == 0:
            print("Aggregated", len(seen), flush=True)
    assert stats["crc_ok"] == size
    if exchange == "jp":
        assert len(seen) == 3863
    else:
        assert seen == set(FUNDS)
    panel = pd.concat(groups, ignore_index=True)
    dest = CACHED/f"{exchange}.parquet"
    panel.to_parquet(dest, compression="zstd", index=False)
    digest = sha(dest)
    for row in source:
        row.update(file=dest.name, panel_sha256=digest, observations=len(panel),
                   tickers=len(seen), **dict(stats))
    publish(pd.DataFrame(source), CACHED/f"{exchange}.csv")
    print(exchange, len(panel), stats, digest, flush=True)


def check(exchange):
    rows = pd.read_csv(CACHED/f"{exchange}.csv")
    assert rows.market.eq(exchange).all() and rows.part.tolist() == ["directory", "five"]
    if PIN.exists():
        p = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(rows, p[p.market.eq(exchange)].reset_index(drop=True))
    assert rows.panel_sha256.eq(sha(CACHED/f"{exchange}.parquet")).all()
    return rows


def verify(download=False, only="both"):
    panels = []
    for e in ARCHIVES:
        if only != "both" and e != only:
            continue
        if download and not (CACHED/f"{e}.csv").exists():
            prepare(e)
        panels.append(check(e))
    if only == "both":
        publish(pd.concat(panels, ignore_index=True), CACHED/PIN.name)
    print("Verified", len(panels), "market snapshots", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--only", choices=["jp", "ca", "both"], default="both")
    verify(**vars(cli.parse_args()))
