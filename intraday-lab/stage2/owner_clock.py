"""Check the actual accepted dates attached to retained ownership filings.

Use the bulk ZIP as a discovery index. Confirm delayed filing exceptions on
the actual public SEC document page before adapting a signal timestamp.
The published exception list, not the changing ZIP, is the frozen input.
"""
import argparse
from datetime import datetime
import hashlib
import json
import re
import time
from urllib.request import Request, urlopen
from pathlib import Path
import zipfile
from zoneinfo import ZoneInfo

import pandas as pd

from acquire_sec import BULK, ranges
from clock_audit import DEST, ZONE, request_detail
from inputs import CACHE, UA
import insiders

TZ = ZoneInfo(ZONE)


def targets():
    links = []
    for q in insiders.QTRS:
        for folder in ("links", "purchases"):
            rows = pd.read_csv(insiders.DEST/f"{q}-{folder}.csv.gz", usecols=["ACCESSION_NUMBER", "date", "cik"])
            rows["kind"] = folder
            links.append(rows)
    frame = pd.concat(links, ignore_index=True).rename(columns={"ACCESSION_NUMBER": "accession"})
    unique = frame[["accession", "date", "cik"]].drop_duplicates()
    assert unique.accession.is_unique
    return frame, unique


def scan(source, meta, *, folder=CACHE):
    frames, unique = targets()
    wanted = dict(zip(unique.accession, unique.date, strict=True))
    found, exceptions = set(), {}
    for_print = len(wanted)
    print("Inspecting", for_print, "distinct original documents", flush=True)
    with zipfile.ZipFile(source) as arc:
        for i, member in enumerate(arc.infolist()):
            if i % 200000 == 0:
                print(i, "of", len(arc.filelist), len(found), len(exceptions), flush=True)
            if not member.filename.startswith("CIK") or not member.filename.endswith(".json"):
                continue
            block = json.loads(arc.read(member))
            records = block.get("filings", {}).get("recent", block)
            if not records.get("form"):
                continue
            for j, a in enumerate(records["accessionNumber"]):
                if a in found or a not in wanted:
                    continue
                if records["form"][j] not in ("3", "4", "5"):
                    continue
                when = records["acceptanceDateTime"][j]
                if not when:
                    continue
                found.add(a)
                filed = records["filingDate"][j]
                if when[:10] > wanted[a] or filed != wanted[a]:
                    d = datetime.fromisoformat(when).astimezone(TZ).replace(tzinfo=None)
                    if d.date().isoformat() > wanted[a] or filed != wanted[a]:
                        exceptions[a] = (filed, when, str(d))
    unique["observed"] = unique.accession.isin(found)
    unique["unusual"] = unique.accession.isin(exceptions)
    joined = frames.merge(unique, validate="m:1")
    counts = joined.groupby(["kind", joined.date.str[:4]]).agg(records=("accession", "size"),
        matched=("observed", "sum"), flagged=("unusual", "sum")).reset_index()
    counts.to_csv(folder/"owner_coverage.csv", index=False)
    print(counts.to_string(index=False), flush=True)
    print(len(found), "found", len(exceptions), "exceptions", flush=True)
    tmp = pd.DataFrame([(k, *v) for k, v in exceptions.items()],
                     columns=["accession", "sec_filed", "sec_when", "local"])
    tmp = tmp.merge(unique[["accession", "date", "cik"]], validate="1:1").sort_values("accession")
    tmp.to_csv(folder/"owner_exceptions.csv", index=False)
    unique[~unique.observed].to_csv(folder/"owner_missing.csv", index=False)
    meta.update(targets=for_print, matched=len(found), exceptions=len(exceptions))
    (folder/"owner_meta.json").write_text(json.dumps(meta, indent=2))


def check(download):
    DEST.mkdir(parents=True, exist_ok=True)
    table = pd.read_csv(CACHE/"owner_exceptions.csv")
    missing = pd.read_csv(CACHE/"owner_missing.csv")
    missing = missing.assign(sec_filed="", sec_when="", local="")[table.columns]
    table = pd.concat([table, missing], ignore_index=True)
    if len(table) > 2500:
        raise ValueError("Check batch and timestamp format first")
    rows = []
    for r in table.itertuples():
        data = request_detail(r, download)
        rows.append(dict(accession=r.accession, cik=r.cik, file_date=r.date, sec_file_date=r.sec_filed,
            sec_timestamp=r.sec_when, accepted_et=data["detail_et"],
            matches=int(data["equal"]) if r.sec_when else "", url=data["url"]))
        if len(rows) % 25 == 0:
            print(len(rows), sum(t["matches"] or 0 for t in rows), flush=True)
        # Unlike a date exception, an absent document may also be absent
        # on the public detail server; never infer its publication time.
        if r.sec_filed and len(rows) >= 3 and not any(t["accepted_et"] for t in rows[-3:]):
            raise ValueError("Check SEC detail-page availability")
    if rows:
        result = pd.DataFrame(rows)
        result.to_csv(CACHE/"owner_review.csv", index=False)
        print(len(result), sum(t["matches"] or 0 for t in rows), result.accepted_et.ne("").sum(), flush=True)


def resolve_missing(download):
    """Treat 0101-01-01 on a withdrawn filing page as unknown. Try header."""
    dates = pd.read_csv(CACHE/"owner_review.csv", keep_default_na=False)
    dates["review"] = "page"
    for r in dates.itertuples():
        if r.accepted_et and r.accepted_et[:4] >= "2003":
            continue
        path = DEST/(r.accession+".header.json")
        url = r.url.replace("-index.html", ".txt")
        if not path.exists():
            if not download:
                raise FileNotFoundError(path)
            stamp = ""
            try:
                with urlopen(Request(url, headers={"User-Agent": UA}), timeout=45) as f:
                    data = f.read(12_000)
                hit = re.search(rb"<ACCEPTANCE-DATETIME>([0-9]{14})", data)
                if hit and hit[1][:4] >= b"2003" and r.accession.encode() in data:
                    stamp = str(datetime.strptime(hit[1].decode(), "%Y%m%d%H%M%S"))
                status = "header" if stamp else "unavailable"
            except OSError as err:
                status = "http_"+str(getattr(err, "code", 0))
            path.write_text(json.dumps(dict(accepted=stamp, status=status)))
            time.sleep(.85)
        extra = json.loads(path.read_text())
        dates.loc[r.Index, ["accepted_et", "review", "url"]] = [extra["accepted"], extra["status"], url]
    print(dates.review.value_counts(), flush=True)
    dates.to_csv(CACHE/"review_final.csv", index=False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--fetch", action="store_true")
    source.add_argument("--zip", type=Path)
    source.add_argument("--details", action="store_true")
    source.add_argument("--headers", action="store_true")
    args = cli.parse_args()
    if args.headers:
        resolve_missing(True)
    elif args.details:
        check(True)
    elif args.fetch:
        scan(*ranges())
    else:
        with args.zip.open("rb") as f:
            ident = hashlib.file_digest(f, "sha256").hexdigest()
        scan(args.zip, dict(url=BULK, size=args.zip.stat().st_size, sha256=ident))
