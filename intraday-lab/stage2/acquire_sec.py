"""SEC nightly bulk submission history -> dated, relevant filing metadata.

Large bulk export is rotated nightly. Pass --zip to use a retained copy,
or --fetch (per-ETag, validated ranges in memory). Raw input is never uploaded.
The small in-scope frozen event panel is the audit input for simulations.
"""
import argparse
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import time
from urllib.request import Request, urlopen
import zipfile

HOME = Path(__file__).resolve().parent
CACHE = HOME / ".cache"
BULK = "https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip"
UA = "Independent financial research (https://github.com/codersusu/ai-equity-trade)"
FIRST_DATE, LAST_DATE = "2014-10-01", "2026-04-04"


def ranges():
    data = io.BytesIO()
    size = None
    h = hashlib.sha256()
    etag = modified = None
    while data.tell() != size:
        lo = data.tell()
        hi = min(lo + 32*1024**2, size or 1024**2)-1
        for attempt in range(5):
            try:
                req = Request(BULK, headers={"User-Agent": UA, "Range": f"bytes={lo}-{hi}"})
                with urlopen(req, timeout=180) as r:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", r.headers["Content-Range"])
                    assert match and (lo, hi) == tuple(map(int, match.groups()[:2]))
                    if not lo:
                        etag, size = r.headers["ETag"], int(match[3])
                        modified = r.headers["Last-Modified"]
                    if etag != r.headers["ETag"] or size != int(match[3]):
                        raise ValueError("SEC export rotated during download")
                    part = r.read()
                    if len(part) != hi-lo+1:
                        raise IOError("Truncated SEC data")
                    data.write(part)
                    h.update(part)
                    print(data.tell(), "/", size, flush=True)
                    time.sleep(0.35)
                    break
            except OSError as err:
                print(err, flush=True)
                if attempt == 4:
                    raise
                time.sleep(5*2**attempt)
    return data, dict(url=BULK, size=size, sha256=h.hexdigest(), modified=modified, etag=etag)


def extract(data, meta, *, folder=CACHE, start=FIRST_DATE, end=LAST_DATE):
    with zipfile.ZipFile(data) as arc, \
            gzip.open(folder/"filings.csv.gz", "wt", encoding="utf-8", newline="") as out, \
            gzip.open(folder/"issuers.csv.gz", "wt", encoding="utf-8", newline="") as issue:
        entries = csv.writer(out)
        labels = csv.writer(issue)
        fields = ["accessionNumber", "filingDate", "acceptanceDateTime", "form", "items", "primaryDocument"]
        entries.writerow(["cik", *fields])
        labels.writerow(["cik", "sic", "name", "former", "current"])
        count = firms = 0
        for i, member in enumerate(arc.infolist()):
            if i % 100000 == 0:
                print(i, "of", len(arc.filelist), count, flush=True)
            match = re.fullmatch(r"CIK(\d{10})(-submissions-\d+)?\.json", member.filename)
            if not match:
                continue
            cik = int(match[1])
            block = json.loads(arc.read(member))
            records = block.get("filings", {}).get("recent", block)
            if "filings" in block:
                assert cik == int(block["cik"])
                if block.get("sic") or block["tickers"] or "8-K" in records["form"]:
                    labels.writerow([cik, block.get("sic", ""), block["name"],
                                     "|".join(f["name"] for f in block["formerNames"]),
                                     "|".join(block["tickers"])])
                    firms += 1
            if not records.get("form"):
                continue
            for j, form in enumerate(records["form"]):
                if form not in ("8-K", "10-Q", "10-K"):
                    continue
                if start <= records["filingDate"][j] <= end:
                    entries.writerow([cik]+[records[f][j] for f in fields])
                    count += 1
    meta.update(issuer_rows=firms, filing_rows=count)
    (folder/"sec_meta.json").write_text(json.dumps(meta, indent=2))
    print(meta, flush=True)


if __name__ == "__main__":
    pars = argparse.ArgumentParser(description=__doc__)
    source = pars.add_mutually_exclusive_group(required=True)
    source.add_argument("--fetch", action="store_true")
    source.add_argument("--zip", type=Path)
    opt = pars.parse_args()
    CACHE.mkdir(exist_ok=True)
    if opt.fetch:
        extract(*ranges())
    else:
        with opt.zip.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        extract(opt.zip, dict(url=BULK, size=opt.zip.stat().st_size, sha256=digest))
