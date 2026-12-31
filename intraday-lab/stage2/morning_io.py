"""Consolidated opening bars to check the data that trigger a decision.

This companion to taq_io reads the same stream when --also-open is used
on a fresh build. An isolated run checks only the opening cache. Published
data are aggregate comparisons, not quotes, tapes or security price files.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import io

import numpy as np
import pandas as pd
import pyarrow as pa

from inputs import HOME, sha
from nbbo_io import DAYS, FOLDER, MB, Reader, URL, ranges
from scoring import publish
import taq_io as tape

PIN = HOME/"taq_open_inputs.csv"
LABELS = ["regular", "ex_I", "open", "open_ex_I"]
GROUP = ["symbol", "part"]


def files(day):
    return FOLDER/f"morning_{day}.parquet", FOLDER/f"morning_{day}.csv"


def reduced(data, minute):
    selected = (minute >= 930) & (minute < 945)
    rows = np.flatnonzero(selected)
    if not len(rows):
        return None, 0
    x = data.take(pa.array(rows)).to_pandas().rename(columns=tape.FIELDS)
    x["part"] = (minute[rows]-930)//5
    cond = x.condition
    allowed = ((x.source.eq("C") & cond.str.fullmatch(r"[ EFIO]*")) |
               (x.source.eq("N") & cond.str.fullmatch(r"[ @FIO]*")))
    flag = x.correction.eq("00") & x.stopped.str.strip().ne("Y")
    x = x.loc[flag & allowed].copy()
    if not len(x):
        return None, len(rows)
    assert x.qty.gt(0.).all() and x.price.gt(0.).all() and np.isfinite(x.qty+x.price).all()
    # Daily TAQ 4.3 change log: the SIP can report fractional shares from
    # 2026-02-23. Preserve these in five-minute sums before flooring a cap.
    x["fractional"] = x.qty.mod(1).ne(0)
    x["odd"] = x.condition.str.contains("I")
    x["opening"] = x.condition.str.contains("O")
    x = x.sort_values(["stamp", "seq"], kind="stable")
    piece = x.groupby(GROUP+["odd", "opening"], sort=False).agg(
        fs=("stamp", "first"), fa=("seq", "first"), first=("price", "first"),
        ls=("stamp", "last"), la=("seq", "last"), last=("price", "last"),
        high=("price", "max"), volume=("qty", "sum"), trades=("qty", "size"),
        fractional=("fractional", "sum"))
    return piece.reset_index(), len(rows)


def bars(selected):
    """The latest start of an interval does not identify its last trade."""
    assert not selected.empty
    start = selected.sort_values(["fs", "fa"]).drop_duplicates(GROUP)
    end = selected.sort_values(["ls", "la"]).drop_duplicates(GROUP, keep="last")
    amounts = selected.groupby(GROUP, sort=True).agg(
        high=("high", "max"), volume=("volume", "sum"), trades=("trades", "sum"),
        fractional=("fractional", "sum"))
    result = amounts.join(start.set_index(GROUP)[["fs", "first"]]).join(end.set_index(GROUP)[["ls", "last"]])
    assert (result.fs <= result.ls).all() and (result.high >= result["last"]).all()
    assert result.high.ge(result["first"]).all() and result.notna().all().all()
    assert result.volume.gt(0.).all() and result.fractional.le(result.trades).all()
    return result.reset_index()


class Collector:
    def __init__(self):
        self.parts = []
        self.scope = 0

    def collect(self, table, minute):
        frame, n = reduced(table, minute)
        self.scope += n
        if frame is not None:
            self.parts.append(frame)

    def finish(self):
        data = pd.concat(self.parts, ignore_index=True)
        result = []
        for tag in LABELS:
            mask = ~data.opening | tag.startswith("open")
            if tag.endswith("ex_I"):
                mask &= ~data.odd
            result.append(bars(data[mask]).assign(variant=tag))
        return pd.concat(result, ignore_index=True)

    def release(self, day, count, fingerprint):
        data = self.finish()
        dest, mark = files(day)
        fname = tape.files(day, "TRADE")[0]
        if PIN.exists() and pd.read_csv(PIN).set_index("file").at[fname, "sha256"] != fingerprint:
            raise ValueError(f"{fname}: trade source changed")
        data.to_parquet(dest, compression="zstd", index=False)
        activity = data.groupby("variant").trades.sum()
        assert 0 < activity.ex_I <= activity.regular <= activity.open <= self.scope < count
        assert activity.ex_I <= activity.open_ex_I <= activity.open
        result = pd.DataFrame([dict(file=fname, url=URL+fname, bytes=tape.TRADE[day], rows=count,
            first15=self.scope, **activity.to_dict(), fractional=data.loc[data.variant.eq("open"), "fractional"].sum(),
            bars=len(data), sha256=fingerprint, panel_sha256=sha(dest))])
        publish(result, mark)
        print(day, len(data), "bars", self.scope, "opening messages", flush=True)
        return result


def confirmed(day):
    panel, mark = files(day)
    frame = pd.read_csv(mark)
    fname = tape.files(day, "TRADE")[0]
    assert len(frame) == 1 and frame.file.iat[0] == fname
    assert frame.url.iat[0] == URL+fname and frame.bytes.iat[0] == tape.TRADE[day]
    assert frame.panel_sha256.iat[0] == sha(panel)
    if PIN.exists():
        ref = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(frame, ref[ref.file.eq(fname)].reset_index(drop=True))
    if tape.PIN.exists():
        original = pd.read_csv(tape.PIN).set_index("file")
        for field in ("sha256", "url", "bytes", "rows"):
            assert original.at[fname, field] == frame[field].iat[0]
    assert len(pd.read_parquet(panel, columns=["symbol"])) == frame.bars.iat[0]
    return frame


def process(day, download, resume):
    if resume and all(x.exists() for x in files(day)):
        return confirmed(day)
    if not download:
        raise FileNotFoundError("Use taq_io --also-open with --download or re-read via morning_io --download")
    n = tape.TRADE[day]
    url = URL+tape.files(day, "TRADE")[0]
    extra = Collector()
    with ThreadPoolExecutor(1) as pool:
        reader = Reader(ranges(pool, url, n))
        _, lines, _, _ = tape.extract(io.BufferedReader(reader, buffer_size=MB), day, extra=extra)
        assert reader.count == n
    extra.release(day, lines, reader.digest.hexdigest())
    return confirmed(day)


def build(day=None, download=False, resume=False):
    FOLDER.mkdir(exist_ok=True, parents=True)
    records = [process(d, download, resume) for d in ([day] if day is not None else DAYS)]
    result = pd.concat(records, ignore_index=True)
    if not day:
        if PIN.exists():
            pd.testing.assert_frame_equal(result, pd.read_csv(PIN))
        else:
            publish(result, FOLDER/PIN.name)
    print("Verified", len(result), "consolidated opening panels", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--day", choices=list(DAYS))
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    build(**vars(cli.parse_args()))
