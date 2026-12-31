"""Independent September–December stock check. Inputs only, no returns.

A versioned ZIP contains seven bar sizes. Read its directory and the entire
contiguous five-minute section, including out-of-scope tickers. Verify CRCs
and exact byte ranges. Persist only compact data locally. No credentials.
"""
import argparse
from collections import Counter
import hashlib
import io
import re
import time
from urllib.request import Request, urlopen
import zipfile

import numpy as np
import pandas as pd

from inputs import CACHE, HOME, UA, read_url, sha
import fundamentals
import insiders
from market import sessions, valid_ohlc
from scoring import publish

SOURCE = "https://www.kaggle.com/api/v1/datasets/download/benjaminpo/finance-dataset-intraday?datasetVersionNumber=89"
TOTAL = 2_295_782_686
DIRECTORY, BEGIN, END = 2_292_697_748, 1_603_638_911, 2_148_312_949
DEST = CACHE/"later"
MANIFEST = HOME/"later_inputs.csv"
CAL = sessions("2026-07-21", "2026-12-22")
FIELDS = ["Open", "High", "Low", "Close", "Volume"]
SEC = {q+"-"+kind: (url, size)
       for q, a, b in [("2026q2", 11498860, 60419016), ("2026q3", 8660776, 65148008)]
       for kind, url, size in [
           ("links", f"https://www.sec.gov/files/datastandardsinnovation/data/insider-transactions-data-sets/{q}_form345.zip", a),
           ("data", fundamentals.BASE+q+".zip", b)]}


def span(start, end, *, source=SOURCE, total=TOTAL):
    """Exclusive end. Reject silent truncation and whole-file responses."""
    result = io.BytesIO()
    for lo in range(start, end, 32*1024**2):
        hi = min(end, lo+32*1024**2)-1
        wanted = f"bytes {lo}-{hi}/{total}"
        for i in range(5):
            try:
                req = Request(source, headers={"User-Agent": UA, "Range": f"bytes={lo}-{hi}"})
                with urlopen(req, timeout=220) as r:
                    if r.status != 206 or r.headers.get("Content-Range", "") != wanted:
                        raise IOError("Unexpected range")
                    part = r.read(hi-lo+2)
                    if len(part) != hi-lo+1:
                        raise IOError("Truncated intraday sample")
                    result.write(part)
                break
            except OSError:
                if i == 4:
                    raise
                time.sleep(3*2**i)
        print("Read", lo, hi, flush=True)
    return result


def metadata(group, url, start, body):
    values = body.getbuffer()
    record = dict(group=group, url=url, offset=start, bytes=len(values),
                  sha256=hashlib.sha256(values).hexdigest())
    if MANIFEST.exists():
        target = pd.read_csv(MANIFEST).set_index("group").loc[group]
        if any(record[k] != target[k] for k in ("url", "offset", "bytes", "sha256")):
            raise ValueError(f"{group} has changed")
    body.seek(0)
    return record


def quarters():
    for key, (url, size) in SEC.items():
        dest = DEST/(key+".csv.gz")
        data = read_url(url, size)
        info = metadata(key, url, 0, data)
        with zipfile.ZipFile(data) as arc:
            if key.endswith("links"):
                x, _, _ = insiders.extract(arc)
            else:
                x = fundamentals.extract(arc)
        insiders.write_csv(x, dest)
        info.update(file=dest.name, reduced=sha(dest), rows=len(x))
        publish(pd.DataFrame([info]), DEST/(key+".csv"))
        print(key, len(x), flush=True)


def members(index, section):
    # zipfile can locate the central directory in a detached tail. Only
    # access individual members after translating their original offsets.
    with zipfile.ZipFile(index) as part:
        contents = sorted(part.infolist(), key=lambda a: a.header_offset)
    chosen = [j for j, p in enumerate(contents) if p.filename.startswith("stocks_us/5m/")]
    assert len(chosen) == 6559 and chosen == list(range(chosen[0], chosen[-1]+1))
    assert contents[chosen[0]].header_offset+DIRECTORY == BEGIN
    assert contents[chosen[-1]+1].header_offset+DIRECTORY == END
    assert len({contents[j].filename for j in chosen}) == len(chosen)
    yield from decode([contents[j] for j in chosen], section, DIRECTORY-BEGIN)


def decode(entries, section, offset):
    for p in entries:
        section.seek(p.header_offset+offset)
        # Parse only the local file name and extra length, not an arbitrary
        # extraction path. Size and CRC come from the central directory.
        header = section.read(30)
        if header[:4] != b"PK\x03\x04" or p.compress_type != zipfile.ZIP_DEFLATED:
            raise ValueError(p.filename)
        name = section.read(int.from_bytes(header[26:28], "little"))
        if name.decode("utf-8") != p.filename:
            raise ValueError("Inconsistent ZIP names")
        section.seek(int.from_bytes(header[28:30], "little"), 1)
        import zlib
        raw = zlib.decompress(section.read(p.compress_size), -15)
        assert len(raw) == p.file_size and zlib.crc32(raw) == p.CRC
        yield p.filename, raw


def stamps(cal=CAL):
    d = cal.dates[cal.full].tz_localize("America/New_York")+pd.Timedelta(hours=9, minutes=30)
    offsets = pd.to_timedelta(np.arange(78)*5, unit="min")
    return pd.Index((d.repeat(78)+np.tile(offsets, len(d))).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%S%z"))


def reduce_bars(x, name, grid, stats, cal=CAL):
    """Keep 5-minute prices for the fixed clocks and independent daily totals."""
    stats["rows"] += len(x)
    a = grid.get_indexer(x.Datetime)
    t = x.loc[a >= 0, FIELDS].copy()
    a = a[a >= 0]
    t.columns = t.columns.str.lower()
    good = valid_ohlc(t)
    unique = ~pd.Index(a).duplicated(keep=False)
    stats["in_scope_rows"] += len(a)
    stats["invalid"] += int((~good).sum())
    stats["duplicate_rows"] += int((~unique).sum())
    ok = good & unique
    stats["used"] += int(ok.sum())
    cube = np.full((len(grid), len(FIELDS)), np.nan, dtype=float)
    cube[a[ok], :] = t.to_numpy(dtype=float)[ok]
    o, h, _, c, v = cube.T.reshape(5, -1, 78)
    bars = np.isfinite(o).sum(axis=1)
    final = 77-np.isfinite(o[:, ::-1]).argmax(1)
    return pd.DataFrame(dict(symbol=name, day=np.flatnonzero(cal.full).astype("int16"),
        bars=bars.astype("int16"), dollars=np.nansum(c*v, axis=1),
        dv15=(c[:, :3]*v[:, :3]).sum(axis=1), o0=o[:, 0], h5=h[:, 0], c4=c[:, 0], c14=c[:, 2],
        cap15=np.floor(v[:, 2]*.01), close=c[:, -1], o20=o[:, 4], v20=v[:, 4], o25=o[:, 5],
        v25=v[:, 5], x385=o[:, -1], v385=v[:, -1], last=c[np.arange(len(final)), final]))


def panel():
    index = span(DIRECTORY, TOTAL)
    idx = metadata("directory", SOURCE, DIRECTORY, index)
    section = span(BEGIN, END)
    five = metadata("five", SOURCE, BEGIN, section)
    grid = stamps()
    assert len(grid) == CAL.full.sum()*78 and grid.is_unique
    stats = Counter()
    seen, groups = [], []
    for stem, data in members(index, section):
        stats["crc_ok"] += 1
        match = re.fullmatch(r"stocks_us/5m/([A-Z]{1,5})\.csv", stem)
        if not match:
            continue
        name = match[1]
        x = pd.read_csv(io.BytesIO(data), usecols=["Datetime", *FIELDS], dtype={"Datetime": str})
        seen.append(name)
        groups.append(reduce_bars(x, name, grid, stats))
        if len(seen) % 500 == 0:
            print("Aggregated", len(seen), flush=True)
    assert len(seen) == len(set(seen)) == 6556
    frame = pd.concat(groups, ignore_index=True)
    dest = DEST/"intraday.parquet"
    frame.to_parquet(dest, compression="zstd", index=False)
    idx.update(file=dest.name, reduced=sha(dest), rows=len(seen))
    five.update(file=dest.name, reduced=sha(dest), rows=len(frame))
    publish(pd.DataFrame([idx, five]), DEST/"data.csv")
    publish(pd.DataFrame([dict(**stats, tickers=len(seen))]), DEST/"counts.csv")
    print(stats, len(frame), flush=True)


def prepare(download=False, resume=False):
    DEST.mkdir(parents=True, exist_ok=True)
    if download:
        if not resume or any(not (DEST/(k+".csv")).exists() for k in SEC):
            quarters()
        if not resume or not (DEST/"counts.csv").exists():
            panel()
    parts = [pd.read_csv(DEST/(k+".csv")) for k in [*SEC, "data"]]
    info = pd.concat(parts, ignore_index=True)
    assert list(info.group) == [*SEC, "directory", "five"]
    for row in info.itertuples():
        if sha(DEST/row.file) != row.reduced:
            raise ValueError(f"Bad local file {row.file}")
    if MANIFEST.exists():
        pd.testing.assert_frame_equal(pd.read_csv(MANIFEST), info)
    else:
        publish(info, DEST/MANIFEST.name)
    print("Verified", len(info), "later inputs", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    prepare(**vars(cli.parse_args()))
