"""§45. Audit two dated SEC bulk exports without replacing the trading inputs.

With --observations FOLDER, read an existing pair of SEC and ownership
reductions. With --zip or --download, make a new pair in a private folder.
The public register retains fingerprints and counts, never ownership records.
Use --reverse to verify the historical 8-K coverage from both directions.
"""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
import re
import tempfile

import acquire_sec
from inputs import CACHE, HOME, RAW, sha

REGISTER = HOME/"sec_versions.csv"
HISTORY = ("cik", "accessionNumber", "filingDate", "acceptanceDateTime", "form", "items", "primaryDocument")
EARNINGS = re.compile(r"(?:^|,)\s*2\.02\s*(?:,|$)")
SOURCES = ("url", "size", "sha256", "modified", "etag")
FIRST, LAST = "2015-01-01", "2026-03-31"


def canonical(row):
    """JSON array of strings, UTF-8, no insignificant whitespace."""
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def fingerprint(entries):
    """Hash a sorted multiset. The input may repeat, including within a CIK."""
    h = hashlib.sha256()
    for entry in sorted(entries):
        h.update(entry)
        h.update(b"\n")
    return len(entries), h.hexdigest()


def identity_changes(before, after, out):
    """Where did the issuer labels change? No name or current ticker is a signal."""
    def rows(mapping):
        with gzip.open(mapping/"issuers.csv.gz", "rt", encoding="utf-8", newline="") as stream:
            data = list(csv.DictReader(stream))
        index = {x["cik"]: x for x in data}
        assert len(data) == len(index)
        return index

    def names(entry):
        return set(entry.get("current", "").split("|"))-{""}

    def signature(entry):
        return hashlib.sha256(canonical(list(entry.values()))).hexdigest() if entry else ""

    left, right = rows(before), rows(after)
    fields = ("cik", "before_sha256", "after_sha256", "sic_changed", "name_changed",
              "former_changed", "current_changed", "added", "removed")
    with out.open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(fields)
        for cik in sorted(left.keys() | right.keys(), key=int):
            a, b = left.get(cik, {}), right.get(cik, {})
            if a != b:
                writer.writerow([cik, signature(a), signature(b),
                                 *(int(a.get(k) != b.get(k)) for k in ("sic", "name", "former", "current")),
                                 len(names(b)-names(a)), len(names(a)-names(b))])


def summarize(folder):
    sec, owners = (json.loads((folder/(p+"_meta.json")).read_text()) for p in ("sec", "owner"))
    source = {key: sec.get(key, "") for key in SOURCES}
    if not all(source[key] == owners.get(key, "") for key in SOURCES):
        raise ValueError("Mixed source versions")
    def add(key, items):
        n, digest = fingerprint(items)
        source[key+"_rows"] = n
        source[key+"_sha256"] = digest
    history, notice, dates = [], [], []
    with gzip.open(folder/"filings.csv.gz", "rt", encoding="utf-8", newline="") as file:
        reader = csv.reader(file)
        if tuple(next(reader)) != HISTORY:
            raise ValueError("Unexpected submission fields")
        for r in reader:
            if len(r) != 7 or r[4] not in ("10-K", "10-Q", "8-K"):
                raise ValueError("Unexpected filing")
            line = canonical(r)
            history.append(line)
            if r[4] == "8-K":
                dates.append(canonical(r[:4]))
                if EARNINGS.search(r[5]) and FIRST <= r[2] <= LAST:
                    notice.append(line)
    add("history", history)
    add("item202", notice)
    add("eightk_times", dates)
    del history, notice, dates
    with gzip.open(folder/"issuers.csv.gz", "rt", encoding="utf-8", newline="") as file:
        reader = csv.reader(file)
        if next(reader) != ["cik", "sic", "name", "former", "current"]:
            raise ValueError("Unexpected issuer fields")
        add("issuer", [canonical(row) for row in reader])
    for key in ("owner_coverage", "owner_exceptions", "owner_missing"):
        with (folder/(key+".csv")).open(newline="") as file:
            table = csv.reader(file)
            next(table)
            add(key, [canonical(row) for row in table])
    source.update({k: owners[k] for k in ("targets", "matched", "exceptions")})
    if (source["history_rows"] != sec["filing_rows"] or source["issuer_rows"] != sec["issuer_rows"]
            or source["exceptions"] != source["owner_exceptions_rows"]
            or source["targets"]-source["matched"] != source["owner_missing_rows"]):
        raise ValueError("Metadata disagree with extracted rows")
    return source


def calendar_edges(feed, raw, pages=False, download=False):
    """Reconcile the boundary between local acceptance and SEC filing date."""
    import pandas as pd
    from clock_audit import DEST, request_detail
    from notices import as_text
    fields = ["cik", "accession"]
    joined = feed[fields+["local"]].merge(raw, on=fields, how="left", validate="1:1")
    if joined.filingDate.isna().any():
        raise ValueError("A header has no filing-date counterpart")
    h = joined.local.dt.year
    y = joined.filingDate.str[:4].astype(int)
    if not pages:
        labels = pd.read_csv(HOME/"sec_boundaries.csv").set_index("accession", verify_integrity=True)
    edges = joined[((h != y) & ((h >= 2015) | (y >= 2015))) | (joined.filingDate > LAST)]
    rows = []
    for r in edges.sort_values(["local", "accession"]).itertuples():
        if pages:
            row = request_detail(r, download)
            path = DEST/(r.accession+".html")
            hit = re.search(r"Filing Date\s+(\d{4}-\d\d-\d\d)\s+Accepted", as_text(path.read_bytes()))
            if not hit or not row["equal"] or not row["item_202"]:
                raise ValueError(f"Unverified date boundary: {r.accession}")
            when, day, url = row["detail_et"], hit[1], row["url"]
        else:
            label = labels.loc[r.accession]
            when, day, url = label.detail_et, label.detail_date, label.url
        if day != r.filingDate or str(r.local) != when:
            raise ValueError(f"Filing detail does not match: {r.accession}")
        rows.append(dict(cik=r.cik, accession=r.accession, accepted_et=str(r.local), filed=r.filingDate,
                         detail_et=when, detail_date=day, url=url))
    return pd.DataFrame(rows)


def reverse(folder, destination, pages=False, download=False):
    """Join by CIK and accession, then check every ticker-linked omission.

    Inspect future links exclusively as a coverage diagnostic. Neither
    later links nor missing filings are added to the main event sample.
    """
    import pandas as pd
    import insiders
    from clock_audit import releases, request_detail, ZONE, DEST

    bulk = pd.read_csv(folder/"filings.csv.gz", keep_default_na=False, usecols=HISTORY[:-1])
    all_dates = bulk.loc[bulk.form.eq("8-K") & bulk["items"].str.contains(EARNINGS)].drop_duplicates()
    all_dates = all_dates.rename(columns={"accessionNumber": "accession"})
    y = all_dates[all_dates.filingDate.between(FIRST, LAST)]
    keys = ["cik", "accession"]
    observed = releases()
    y = y.merge(observed[keys], on=keys, how="left", validate="1:1", indicator=True)
    links = set()
    for q in insiders.QTRS:
        links.update(pd.read_csv(insiders.DEST/f"{q}-links.csv.gz", usecols=["cik"]).cik)
    y["in_feed"] = y["_merge"].eq("both")
    y["missing"] = ~y.in_feed
    y["ever_link"] = y.cik.isin(links)
    y["missing_with_link"] = y.missing & y.ever_link
    y["filing_year"] = y.filingDate.str[:4].astype(int)
    by_year = y.groupby("filing_year").agg(sec_item_202=("cik", "size"), in_feed=("in_feed", "sum"),
        missing=("missing", "sum"), ever_link=("ever_link", "sum"),
        missing_with_link=("missing_with_link", "sum")).reset_index()
    by_id = y.loc[y.missing].groupby("cik").agg(count=("accession", "size"),
        first=("filingDate", "min"), last=("filingDate", "max"),
        any_symbol_link=("ever_link", "all")).reset_index()
    wanted = y[y.missing_with_link].sort_values(keys)
    checks = pd.read_parquet(RAW/"_acceptance.parquet", columns=["accession", "status"])
    status = checks.set_index("accession", verify_integrity=True).status
    evidence = pd.read_csv(HOME/"results/recovered.csv", keep_default_na=False)
    assert list(wanted.accession) == list(evidence.accession)
    data = []
    if pages:
        DEST.mkdir(exist_ok=True, parents=True)
    edge = calendar_edges(observed, all_dates, pages, download)
    edge.to_csv(destination/"sec_boundaries.csv", index=False)
    if sha(destination/"sec_boundaries.csv") != sha(HOME/"sec_boundaries.csv"):
        raise ValueError("Acceptance-year versus filing-year reconciliation changed")
    for r in wanted.itertuples():
        local = pd.Timestamp(r.acceptanceDateTime).tz_convert(ZONE).tz_localize(None)
        if pages:
            from types import SimpleNamespace
            row = request_detail(SimpleNamespace(cik=r.cik, accession=r.accession, local=local), download)
        else:
            row = evidence.loc[evidence.accession.eq(r.accession)].iloc[0].to_dict()
        if row["cik"] != r.cik or str(local) != row["reported_et"] or not row["equal"] or not row["item_202"]:
            raise ValueError("Unconfirmed recovered release")
        row["vendor_status"] = status.at[r.accession]
        data.append(row)
    for name, result in [("reverse_filing_counts", by_year), ("reverse_issuers", by_id),
                         ("recovered", pd.DataFrame(data))]:
        target = destination/(name+".csv")
        result.to_csv(target, index=False)
        if sha(target) != sha(HOME/"results"/target.name):
            raise ValueError(f"{target.name} changed, inspect the separate files")
    print("Reverse check", len(y), "issuance records,", y.missing.sum(), "absent,",
          len(data), "with a historical ticker link. Detail pages re-read:", pages)


def take(folder, path):
    from owner_clock import scan
    if path:
        raw = path
        meta = dict(url=acquire_sec.BULK, size=path.stat().st_size, sha256=sha(path))
    else:
        raw, meta = acquire_sec.ranges()
    acquire_sec.extract(raw, meta.copy(), folder=folder)
    if not path:
        raw.seek(0)
    scan(raw, meta.copy(), folder=folder)


def compare(actual):
    with REGISTER.open(newline="") as f:
        baseline, repeat = csv.DictReader(f)
    known = next((r for r in (baseline, repeat) if r["sha256"] == actual["sha256"]), None)
    if known is not None:
        assert set(known) == set(actual)
        for key in actual:
            if key not in ("etag", "modified") and str(actual[key]) != known[key]:
                raise ValueError(f"Different reduction of the identical source: {key}")
        print("Matched registered source and reductions", actual["sha256"])
    else:
        print("New source version. No inputs or results replaced.")
    for key in actual:
        if key.endswith("_rows"):
            fields = key[:-5]
            same = str(actual[key]) == baseline[key] and actual[fields+"_sha256"] == baseline[fields+"_sha256"]
            print(fields, actual[key], "same" if same else "different")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--observations", type=Path, help="existing SEC/ownership reduction")
    source.add_argument("--zip", type=Path, help="local submissions.zip")
    source.add_argument("--download", action="store_true", help="fetch a new public snapshot")
    cli.add_argument("--reverse", action="store_true", help="requires the local study inputs")
    cli.add_argument("--pages", action="store_true", help="also read six SEC detail pages")
    cli.add_argument("--previous", type=Path, help="optionally compare against an earlier reduction folder")
    args = cli.parse_args()
    if args.pages and not args.reverse:
        cli.error("--pages requires --reverse")
    CACHE.mkdir(exist_ok=True)
    out = Path(tempfile.mkdtemp(dir=CACHE, prefix="sec-check-"))
    print("Audit folder", out, flush=True)
    if not args.observations:
        take(out, args.zip)
    here = args.observations or out
    result = summarize(here)
    (out/"report.json").write_text(json.dumps(result, indent=2))
    compare(result)
    if args.previous:
        changed = out/"sec_identity_changes.csv"
        identity_changes(args.previous, here, changed)
        print("Issuer comparison matches original pair:",
              sha(changed) == sha(HOME/"sec_identity_changes.csv"))
    if args.reverse:
        reverse(here, out, args.pages, args.download)


if __name__ == "__main__":
    main()
