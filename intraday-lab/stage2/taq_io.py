"""Verify NYSE symbology and stream the two public consolidated trade files.

Only six specified minutes are retained. The second series excludes odd-lot
condition codes. A first publication can be a delayed report even after the
condition screen. No quote, price or raw trade file is redistributed.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import io

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.csv as csv

from inputs import HOME, read_url, sha
from nbbo_io import DAYS, FOLDER, MB, Reader, URL, ranges, trailer
from scoring import publish

PIN = HOME/"taq_trade_inputs.csv"
TRADE = {"20260701": 4447875673, "20260702": 4499722373}
CLOCKS = (935, 946, 950, 1031, 1555, 1556)
HEADER = ("Time|Exchange|Symbol|Sale Condition|Trade Volume|Trade Price|Trade Stop Stock Indicator|"
          "Trade Correction Indicator|Sequence Number|Trade Id|Source of Trade|Trade Reporting Facility|"
          "Participant Timestamp|Trade Reporting Facility TRF Timestamp|Trade Through Exempt Indicator").split("|")
FIELDS = {"Time": "stamp", "Symbol": "symbol", "Sale Condition": "condition",
          "Trade Volume": "qty", "Trade Price": "price", "Trade Stop Stock Indicator": "stopped",
          "Trade Correction Indicator": "correction", "Sequence Number": "seq", "Source of Trade": "source"}
INDEX = ["symbol", "hhmm", "sample"]
NS = 10**9


def codes(data, day):
    with gzip.GzipFile(fileobj=data) as z:
        raw = z.read().splitlines()
    n = trailer(raw[-1], len(raw[0].split(b"|")), day)
    fields = ["Symbol", "SIP_Symbol", "Tape", "Security_Type", "Test_Symbol_Flag"]
    source = pd.read_csv(io.BytesIO(b"\n".join(raw[:-1])), sep="|", encoding="latin-1", usecols=fields,
                         keep_default_na=False, dtype=str)
    result = source.rename(columns={"Symbol": "symbol", "SIP_Symbol": "sip", "Tape": "tape",
                                   "Security_Type": "kind", "Test_Symbol_Flag": "test"})
    assert len(result) == n
    for field in ("symbol", "sip"):
        if result[field].eq("").any() or not result[field].is_unique:
            raise ValueError(f"{day}: ambiguous {field}")
    return result


def files(day, kind):
    stem = f"EQY_US_ALL_{kind}_{day}.gz"
    return stem, FOLDER/(stem+".parquet"), FOLDER/(stem+".csv")


def panel(day, kind):
    filename, path, mark = files(day, kind)
    record = pd.read_csv(mark)
    assert len(record) == 1 and record.file.iat[0] == filename
    if sha(path) != record.reduced.iat[0]:
        raise ValueError(f"{filename}: changed cache")
    if PIN.exists():
        ref = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(record, ref[ref.file.eq(filename)].reset_index(drop=True))
    return pd.read_parquet(path)


def symbols(day):
    return panel(day, "REF_MASTER")


def convert(day, raw):
    """Use the master, never strip whitespace to guess the fifth letter."""
    sym = symbols(day)
    merged = raw.merge(sym[["symbol", "sip"]], on="symbol", how="left", validate="m:1")
    out = merged.loc[merged.sip.notna()].copy()
    out["symbol"] = out.pop("sip")
    assert len(out) <= len(raw)
    return out


def subset(t):
    c = t.condition
    allowed = ((t.source.eq("C") & c.str.fullmatch(r"[ EFI]*")) |
               (t.source.eq("N") & c.str.fullmatch(r"[ @FI]*")))
    flag = t.correction.eq("00") & t.stopped.str.strip().ne("Y")
    x = t[flag & allowed].copy()
    assert x.qty.gt(0.).all() and x.price.gt(0.).all() and np.isfinite(x.qty+x.price).all()
    x["odd"] = x.condition.str.contains("I")
    return x[["symbol", "hhmm", "stamp", "seq", "price", "qty", "odd"]]


def reduce_block(body, extra=None):
    types = {k: (pa.int64() if v in ("stamp", "seq") else
                 pa.float64() if v in ("price", "qty") else pa.string()) for k, v in FIELDS.items()}
    table = csv.read_csv(pa.BufferReader(body),
        read_options=csv.ReadOptions(column_names=HEADER, use_threads=False, block_size=len(body)+1),
        parse_options=csv.ParseOptions(delimiter="|", quote_char=False, ignore_empty_lines=False),
        convert_options=csv.ConvertOptions(include_columns=list(FIELDS), strings_can_be_null=False,
                                          column_types=types))
    n = len(table)
    if n != body.count(b"\n") or table["Time"].null_count or table["Sequence Number"].null_count:
        raise ValueError("Malformed trade block")
    times = table["Time"].to_numpy()
    minute = times//(100*NS)
    if extra is not None:
        extra.collect(table, minute)
    ids = np.flatnonzero(np.isin(minute, CLOCKS))
    if not len(ids):
        return None, n, 0, 0
    data = table.take(pa.array(ids)).to_pandas().rename(columns=FIELDS)
    data["hhmm"] = minute[ids]
    valid = subset(data)
    if not len(valid):
        return None, n, len(ids), 0
    compact = []
    for label, sample in [("regular", valid), ("ex_I", valid[~valid.odd])]:
        if not len(sample):
            continue
        r = sample.sort_values(["symbol", "hhmm", "stamp", "seq"], kind="stable")
        chosen = r.drop_duplicates(["symbol", "hhmm"], keep="first")
        compact.append(chosen.assign(sample=label))
    return pd.concat(compact, ignore_index=True), n, len(ids), len(valid)


def trade_trailer(tail, day):
    # The July 1 TRADE file has a 15-column header but a 16-field END
    # line. Only a single trailing empty token is permitted. Keep the
    # date, marker, declared record count and all other fields strict.
    field_count = len(tail.rstrip().split(b"|"))
    width = len(HEADER)+int(field_count == len(HEADER)+1)
    return trailer(tail, width, day)


def extract(raw, day, block=8*MB, *, extra=None):
    parts = []
    count = matched = valid = 0
    with gzip.GzipFile(fileobj=raw) as src:
        if src.readline().strip().decode().split("|") != HEADER:
            raise ValueError("Unexpected TAQ trade header")
        tail = b""
        while piece := src.read(block):
            full = tail+piece
            split = full.rfind(b"\n", 0, len(full)-1)+1
            if not split:
                tail = full
                continue
            body, tail = full[:split], full[split:]
            data, n, k, v = reduce_block(body, extra)
            count += n
            matched += k
            valid += v
            if data is not None:
                parts.append(data)
        assert count == trade_trailer(tail, day)
    marks = pd.concat(parts, ignore_index=True).sort_values(INDEX+["stamp", "seq"], kind="stable")
    first = marks.drop_duplicates(INDEX).reset_index(drop=True)
    first["wait_s"] = first.stamp.mod(100*NS)/NS
    assert first.wait_s.ge(0.).all() and first.wait_s.lt(60.).all()
    assert not first.loc[first["sample"].eq("ex_I"), "odd"].any()
    return first, count, matched, valid


def save(day, kind, download, resume, *, also_open=False):
    filename, dest, mark = files(day, kind)
    n = TRADE[day] if kind == "TRADE" else DAYS[day][0]
    url = URL+filename
    if resume and dest.exists() and mark.exists():
        frame = pd.read_csv(mark)
        got = panel(day, kind)
        assert all([frame.url.iat[0] == url, frame.bytes.iat[0] == n, frame.retained.iat[0] == len(got)])
        return frame
    if not download:
        raise FileNotFoundError(f"{filename}: use --download or --resume")
    extra = None
    if kind == "REF_MASTER":
        data = read_url(url, n)
        reduced = codes(data, day)
        rows = matched = valid = len(reduced)
        fingerprint = hashlib.sha256(data.getbuffer()).hexdigest()
    else:
        if also_open:
            from morning_io import Collector
            extra = Collector()
        with ThreadPoolExecutor(1) as pool:
            reader = Reader(ranges(pool, url, n))
            reduced, rows, matched, valid = extract(io.BufferedReader(reader, buffer_size=MB), day, extra=extra)
            assert reader.count == n
            fingerprint = reader.digest.hexdigest()
    if PIN.exists() and pd.read_csv(PIN).set_index("file").at[filename, "sha256"] != fingerprint:
        raise ValueError(f"{filename}: changed archive")
    if extra is not None:
        extra.release(day, rows, fingerprint)
    reduced.to_parquet(dest, compression="zstd", index=False)
    result = pd.DataFrame([dict(file=filename, url=url, bytes=n, rows=rows, selected_minutes=matched,
                              regular=valid, retained=len(reduced), sha256=fingerprint, reduced=sha(dest))])
    publish(result, mark)
    print(filename, rows, "records", matched, "in scope", valid, "regular", len(reduced), "retained", flush=True)
    return result


def build(day=None, master=False, download=False, resume=False, also_open=False):
    FOLDER.mkdir(exist_ok=True, parents=True)
    kinds = ["REF_MASTER"] if master else ["REF_MASTER", "TRADE"]
    days = [day] if day is not None else list(DAYS)
    refs = [save(d, k, download, resume, also_open=also_open) for k in kinds for d in days]
    frame = pd.concat(refs, ignore_index=True)
    quotes = HOME/"nbbo_inputs.csv"
    if quotes.exists():
        other = pd.read_csv(quotes)
        for f in frame[frame.file.str.contains("REF_MASTER")].itertuples():
            assert other.set_index("file").at[f.file, "sha256"] == f.sha256
    if PIN.exists():
        ref = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(frame, ref[ref.file.isin(frame.file)].reset_index(drop=True))
    elif not day and not master:
        publish(frame, FOLDER/PIN.name)
    print("Verified", len(frame), "TAQ trade or master files", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--day", choices=list(DAYS))
    cli.add_argument("--master", action="store_true")
    cli.add_argument("--also-open", action="store_true", help="collect three opening bins on fresh reads")
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    build(**vars(cli.parse_args()))
