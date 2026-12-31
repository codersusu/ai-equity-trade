"""Reduce the two free NYSE Daily TAQ national quote samples in memory.

Use only the public sample directory. No subscription service, symbol order,
fundamental label or strategy results are needed to build these snapshots.
Raw and reduced quote messages stay in a private local cache.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
from http.client import IncompleteRead
import io
import time
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as csv

from inputs import CACHE, HOME, UA, read_url, sha

URL = "https://ftp.nyse.com/Historical%20Data%20Samples/DAILY%20TAQ/"
# Bytes in the public directory; the two days coincide with our M window.
DAYS = {"20260701": (435781, 9576765664), "20260702": (436154, 12744648538)}
FOLDER = CACHE/"taq"
PIN = HOME/"nbbo_inputs.csv"
MB = 1024**2
CLOCKS = (935, 946, 1031, 1555, 1556)
DELAYS = (0, 1, 5, 15)
CUTS = np.array([(hhmm*100+s)*10**9 for hhmm in CLOCKS for s in DELAYS], dtype="int64")
LABELS = {
    "Time": "stamp", "Symbol": "symbol", "Sequence_Number": "seq",
    "Best Bid Quote Condition": "bc", "Best_Bid_Price": "bid", "Best_Bid_Size": "bs",
    "Best_Offer_Quote_Condition": "ac", "Best_Offer_Price": "ask", "Best_Offer_Size": "az",
    "LULD_NBBO_Indicator": "band", "Security_Status_Indicator": "status",
}
HEADER = ("Time|Exchange|Symbol|Bid_Price|Bid_Size|Offer_Price|Offer_Size|Quote_Condition|"
          "Sequence_Number|National_BBO_Ind|FINRA_BBO_Indicator|FINRA_ADF_MPID_Indicator|"
          "Quote_Cancel_Correction|Source_Of_Quote|Best Bid Quote Condition|Best_Bid_Exchange|"
          "Best_Bid_Price|Best_Bid_Size|Best_Bid_FINRA_Market_Maker_ID|Best_Offer_Quote_Condition|"
          "Best_Offer_Exchange|Best_Offer_Price|Best_Offer_Size|Best_Offer_FINRA_Market_Maker_ID|"
          "LULD_Indicator|LULD_NBBO_Indicator|SIP_Generated_Message_Identifier|Participant_Timestamp|"
          "FINRA_ADF_Timestamp|Security_Status_Indicator").split("|")


def fetch_range(url, start, end, size):
    """Retry a failed block atomically. Never mix ranges with full responses."""
    wanted = f"bytes {start}-{end-1}/{size}"
    headers = {"User-Agent": UA, "Range": f"bytes={start}-{end-1}", "Accept-Encoding": "identity"}
    for i in range(5):
        try:
            with urlopen(Request(url, headers=headers), timeout=180) as f:
                if f.status != 206 or f.getheader("Content-Range") != wanted:
                    raise ValueError(f"{url}: expected {wanted}, got {f.getheader('Content-Range')}")
                raw = f.read(end-start+1)
                if len(raw) != end-start:
                    raise OSError("Truncated sample")
                return raw
        except (OSError, IncompleteRead) as exc:
            if i == 4:
                raise
            print("Retry", wanted, type(exc).__name__, flush=True)
            time.sleep(2**(i+1))


class Reader(io.RawIOBase):
    """One range fetch at a time, in parallel with decoding the previous one."""

    def __init__(self, blocks):
        super().__init__()
        self.blocks = iter(blocks)
        self.data = memoryview(b"")
        self.digest = hashlib.sha256()
        self.count = 0

    def readable(self):
        return True

    def readinto(self, dest):
        if not len(self.data):
            block = next(self.blocks, b"")
            self.digest.update(block)
            self.count += len(block)
            self.data = memoryview(block)
        n = min(len(dest), len(self.data))
        dest[:n] = self.data[:n]
        self.data = self.data[n:]
        return n


def ranges(pool, url, size, block=32*MB):
    start = time.monotonic()
    work = pool.submit(fetch_range, url, 0, min(block, size), size)
    for i in range(0, size, block):
        raw = work.result()
        if i+block < size:
            work = pool.submit(fetch_range, url, i+block, min(i+block*2, size), size)
        if i % (block*8) == 0:
            print("read", min(i+block, size)//MB, "of", size//MB, "MiB",
                  "seconds", round(time.monotonic()-start, 1), flush=True)
        yield raw


def trailer(payload, n, day):
    parts = payload.rstrip().split(b"|")
    if len(parts) != n or parts[:2] != [b"END", day.encode()] or any(parts[3:]):
        raise ValueError(f"Unrecognized TAQ footer {payload[:60]}")
    return int(parts[2])


def security(data, day):
    with gzip.GzipFile(fileobj=data) as z:
        raw = z.read().splitlines()
    n = trailer(raw[-1], len(raw[0].split(b"|")), day)
    fields = ["Symbol", "Security_Type", "Test_Symbol_Flag", "Round_Lot", "Tape"]
    src = pd.read_csv(io.BytesIO(b"\n".join(raw[:-1])), sep="|", encoding="latin-1", usecols=fields,
                      keep_default_na=False, dtype=str)
    assert src.Symbol.is_unique and len(src) == n
    src = src.rename(columns=dict(Symbol="symbol", Security_Type="kind",
                                  Test_Symbol_Flag="test", Round_Lot="lot", Tape="tape"))
    src["lot"] = pd.to_numeric(src.lot, errors="raise")
    return src


def interval_heads(payload):
    """Last record by ticker and time bin in a complete block of lines.

    Preserve invalid/crossed/locked states. Filter on execution attributes
    *only* after the strictly preceding message has been identified.
    """
    data = csv.read_csv(pa.BufferReader(payload),
        read_options=csv.ReadOptions(column_names=HEADER, use_threads=False, block_size=len(payload)+1),
        parse_options=csv.ParseOptions(delimiter="|", quote_char=False, ignore_empty_lines=False),
        convert_options=csv.ConvertOptions(include_columns=list(LABELS), strings_can_be_null=False,
              column_types={k: pa.int64() if v in ("stamp", "seq") else pa.string()
                            for k, v in LABELS.items()}))
    n = len(data)
    if n != payload.count(b"\n") or data["Time"].null_count or data["Sequence_Number"].null_count:
        raise ValueError("Invalid date, sequence or quote count")
    codes = data["Symbol"].chunk(0)
    if data["Symbol"].num_chunks != 1:
        raise ValueError("Unexpected block partition")
    ts = data["Time"].to_numpy()
    seq = data["Sequence_Number"].to_numpy()
    same = pc.equal(codes.slice(0, n-1), codes.slice(1)).to_numpy(zero_copy_only=False)
    slot = CUTS.searchsorted(ts, side="right")
    correct = (ts[1:] > ts[:-1]) | ((ts[1:] == ts[:-1]) & (seq[1:] >= seq[:-1]))
    unsorted = int((same & ~correct).sum())
    if not unsorted:
        last = np.r_[~same | (slot[1:] != slot[:-1]), True]
        sel = np.flatnonzero(last & (slot < len(CUTS)))
    else:
        sel = np.flatnonzero(slot < len(CUTS))
    keep = data.take(pa.array(sel)).to_pandas().rename(columns=LABELS)
    keep["slot"] = slot[sel]
    if unsorted:
        keep = latest(keep)
    return keep, n, unsorted


def latest(t):
    use = ["symbol", "slot", "stamp", "seq"]
    order = t.sort_values(use, kind="stable")
    if order.duplicated(use).any():
        order = order.drop_duplicates()
        if order.duplicated(use).any():
            raise ValueError("Conflicting SIP messages at the same sequence and time")
    return order.drop_duplicates(["symbol", "slot"], keep="last")


def extract(raw, day, block=8*MB):
    records, count, unsorted = [], 0, 0
    with gzip.GzipFile(fileobj=raw) as src:
        if src.readline().strip().decode().split("|") != HEADER:
            raise ValueError("Unexpected NBBO header")
        tail = b""
        while piece := src.read(block):
            full = tail+piece
            # Keep the last line even if the trailer ends with a newline.
            split = full.rfind(b"\n", 0, len(full)-1)+1
            if not split:
                tail = full
                continue
            data, tail = full[:split], full[split:]
            q, rows, disorder = interval_heads(data)
            if len(q):
                records.append(q)
            count += rows
            unsorted += disorder
    assert count == trailer(tail, len(HEADER), day)
    rows = latest(pd.concat(records, ignore_index=True)).reset_index(drop=True)
    for k in ["bid", "bs", "ask", "az"]:
        raw_field = rows[k].str.strip().replace("", np.nan)
        rows[k] = pd.to_numeric(raw_field, errors="raise").astype(float)
    for k in ["bc", "ac", "status", "band"]:
        rows[k] = rows[k].str.strip()
    assert (rows.stamp < CUTS[rows.slot]).all()
    return rows, count, unsorted


def collect(day, download=False, resume=False):
    FOLDER.mkdir(parents=True, exist_ok=True)
    target = FOLDER/(day+".parquet")
    mark = FOLDER/(day+".csv")
    files = [f"EQY_US_ALL_{k}_{day}.gz" for k in ("REF_MASTER", "NBBO")]
    ss, nn = DAYS[day]
    if resume and mark.exists() and target.exists():
        a = pd.read_csv(mark)
        if (len(a) != 2 or a.file.to_list() != files or a.url.to_list() != [URL+f for f in files]
                or a.bytes.to_list() != [ss, nn] or not a.panel_sha256.eq(sha(target)).all()):
            raise ValueError(f"{day}: sample identity changed")
        return a
    if not download:
        raise FileNotFoundError(f"Use --download to stream the two July 2026 TAQ samples ({day})")
    master = read_url(URL+files[0], ss)
    meta = security(master, day)
    with ThreadPoolExecutor(1) as pool:
        reader = Reader(ranges(pool, URL+files[1], nn))
        table, lines, unsorted = extract(io.BufferedReader(reader, buffer_size=MB), day)
        assert reader.count == nn
    source_hash = [hashlib.sha256(master.getbuffer()).hexdigest(), reader.digest.hexdigest()]
    if PIN.exists():
        ref = pd.read_csv(PIN).set_index("file")
        if ref.loc[files, "sha256"].to_list() != source_hash:
            raise ValueError("TAQ sample archive changed")
    result = table.merge(meta, on="symbol", how="left", validate="m:1")
    out = result.sort_values(["symbol", "slot"]).reset_index(drop=True)
    out.to_parquet(target, compression="zstd", index=False)
    frame = pd.DataFrame(dict(file=files, url=[URL+f for f in files], bytes=[ss, nn],
                            rows=[len(meta), lines], out_of_order=[0, unsorted],
                            sha256=source_hash, panel_sha256=sha(target)))
    frame.to_csv(mark, index=False)
    print(day, lines, "updates", unsorted, "out of order within blocks", len(out), "changes", flush=True)
    return frame


def build(day=None, download=False, resume=False):
    days = [day] if day else list(DAYS)
    rows = pd.concat([collect(d, download, resume) for d in days], ignore_index=True)
    if PIN.exists():
        ref = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(rows, ref[ref.file.isin(rows.file)].reset_index(drop=True))
    elif not day:
        rows.to_csv(FOLDER/PIN.name, index=False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--day", choices=DAYS)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    build(**vars(cli.parse_args()))
