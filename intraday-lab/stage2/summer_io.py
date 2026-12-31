"""Read the three frozen historical five-minute vintages using byte ranges."""
import argparse
from collections import Counter
import hashlib
import io
import re
import zipfile

import pandas as pd

from inputs import CACHE, HOME, sha
from later_io import FIELDS, SOURCE, decode, reduce_bars, span, stamps
from market import sessions
from scoring import publish

PIN = HOME/"summer_inputs.csv"
FOLDER = CACHE/"summer"
# Origin, last complete day, total ZIP bytes, directory, US 5-minute
# interval [start, stop), member count. Never use the final partial date.
VINTAGES = {
    7: ("2026-06-02", "2026-07-30", 1649359306, 1639085688, 1382632973, 1584570538, 6103),
    17: ("2026-06-15", "2026-08-12", 1739405415, 1729058081, 1473553775, 1674605825, 6216),
    34: ("2026-07-06", "2026-08-31", 1683767476, 1673368239, 1418935603, 1618803586, 6300),
}


class Tail(io.BytesIO):
    """Retain the original offset of the directory in these ZIP64 files."""
    def __init__(self, total, buf):
        self.offset = total-len(buf)
        assert self.offset >= 0
        super().__init__(buf)

    def seek(self, offset, whence=0):
        pos = offset-self.offset if whence == 0 else offset
        return super().seek(pos, whence)+self.offset

    def tell(self):
        return super().tell()+self.offset


def clock(v):
    start, stop = VINTAGES[v][:2]
    return sessions(start, stop)


def signature(url, v, label, offset, body):
    raw = body.getbuffer()
    d = dict(version=v, part=label, url=url, offset=offset,
             bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    if PIN.exists():
        r = pd.read_csv(PIN).set_index(["version", "part"]).loc[(v, label)]
        if any(r[k] != d[k] for k in ["offset", "url", "bytes", "sha256"]):
            raise ValueError(f"Changed input {v} {label}")
    return d


def reduce(v):
    _, _, total, directory, start, stop, count = VINTAGES[v]
    url = SOURCE.rsplit("=", 1)[0]+f"={v}"
    tail = span(directory, total, source=url, total=total)
    a = signature(url, v, "directory", directory, tail)
    with zipfile.ZipFile(Tail(total, tail.getbuffer())) as archive:
        contents = sorted(archive.infolist(), key=lambda p: p.header_offset)
    chosen = [k for k, p in enumerate(contents) if p.filename.startswith("stocks_us/5m/")]
    assert len(chosen) == count and chosen == list(range(chosen[0], chosen[-1]+1))
    assert contents[chosen[0]].header_offset == start and contents[chosen[-1]+1].header_offset == stop
    use = [contents[k] for k in chosen]
    assert len({p.filename for p in use}) == count
    del contents, archive, tail
    chunk = span(start, stop, source=url, total=total)
    b = signature(url, v, "five", start, chunk)
    cal = clock(v)
    grid = stamps(cal)
    raw, stats = [], Counter()
    for path, content in decode(use, chunk, -start):
        stats["crc_ok"] += 1
        m = re.fullmatch(r"stocks_us/5m/([A-Z]{1,5})\.csv", path)
        if not m:
            continue
        x = pd.read_csv(io.BytesIO(content), usecols=["Datetime", *FIELDS], dtype={"Datetime": str})
        raw.append(reduce_bars(x, m[1], grid, stats, cal))
        if len(raw) % 1000 == 0:
            print(v, "aggregated", len(raw), flush=True)
    t = pd.concat(raw, ignore_index=True)
    symbols = t.symbol.nunique()
    assert stats["crc_ok"] == count and symbols == len(raw) == count-3
    assert len(t) == symbols*int(cal.full.sum()) and not t.duplicated(["symbol", "day"]).any()
    path = FOLDER/f"{v}.parquet"
    t.to_parquet(path, compression="zstd", index=False)
    qa = dict(version=v, first=VINTAGES[v][0], last=VINTAGES[v][1], tickers=symbols,
              days=int(cal.full.sum()), panel_rows=len(t), **stats)
    qa_path = FOLDER/f"{v}_quality.csv"
    publish(pd.DataFrame([qa]), qa_path)
    for info, output in [(a, qa_path), (b, path)]:
        info.update(file=output.name, reduced=sha(output))
    publish(pd.DataFrame([a, b]), FOLDER/f"{v}.csv")
    print("Quality", qa, flush=True)


def prepare(download=False, resume=False):
    FOLDER.mkdir(exist_ok=True, parents=True)
    parts = []
    for v in VINTAGES:
        log = FOLDER/f"{v}.csv"
        if download and (not resume or not log.exists()):
            reduce(v)
        frame = pd.read_csv(log)
        assert frame.version.eq(v).all() and frame.part.to_list() == ["directory", "five"]
        for row in frame.itertuples():
            assert row.file in (f"{v}.parquet", f"{v}_quality.csv")
            if sha(FOLDER/row.file) != row.reduced:
                raise ValueError(f"Changed output {v} {row.file}")
        parts.append(frame)
    manifest = pd.concat(parts, ignore_index=True)
    if PIN.exists():
        pd.testing.assert_frame_equal(manifest, pd.read_csv(PIN))
    else:
        publish(manifest, FOLDER/PIN.name)
    print("Verified", len(manifest), "prior intraday sections")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    prepare(**vars(cli.parse_args()))
