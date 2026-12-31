"""Cross-check ten historical evidence files in the release without downloads.

This reconciles records, not the contents of unpublished SEC source documents.
For the optional source scan and historical version comparison use sec_history.py.
"""
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DATA = ROOT/"results"


def read(name, folder=DATA):
    with (folder/(name+".csv")).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def checksum(rows):
    encoded = sorted(json.dumps(r, separators=(",", ":"), ensure_ascii=False) for r in rows)
    return hashlib.sha256("".join(row+"\n" for row in encoded).encode()).hexdigest()


def unique(rows):
    keys = [r["accession"] for r in rows]
    assert len(set(keys)) == len(keys)
    assert all(re.fullmatch(r"\d{10}-\d\d-\d{6}", k) for k in keys)


def by_year():
    forward, reverse = read("bulk_comparison"), read("reverse_filing_counts")
    targets, recovered = read("reverse_issuers"), read("recovered")
    issues, sample = read("filing_conflicts"), read("filing_sample", ROOT)
    unique(issues)
    unique(recovered)
    unique(sample)
    assert len(sample) == 90
    for r in issues+sample+recovered:
        assert r["reported_et"] == r["detail_et"] and r["equal"] == r["item_202"] == "1"
        key = r["accession"].replace("-", "")
        assert r["url"].endswith("/"+r["cik"]+"/"+key+"/"+r["accession"]+"-index.html")
    for r in issues:
        stamp = datetime.fromisoformat(r["sec_zip"]).replace(tzinfo=None)
        assert stamp == datetime.fromisoformat(r["reported_et"])
    conflicts = Counter(r["reported_et"][:4] for r in issues)
    assert len(issues) == 161 and sum(r["header_window"] != r["zip_window"] for r in issues) == 132
    assert {r["year"] for r in forward} == {str(y) for y in range(2015, 2027)}
    # One acceptance at year-end was registered in the following year.
    # Other transfers at the sample cutoff do not cancel within this study.
    edges = read("sec_boundaries", ROOT)
    unique(edges)
    transfers = Counter()
    for r in edges:
        assert r["filed"] == r["detail_date"] and r["accepted_et"] == r["detail_et"]
        assert r["accepted_et"][:10] < r["filed"]
        a = r["accession"]
        assert r["url"].endswith("/"+r["cik"]+"/"+a.replace("-", "")+"/"+a+"-index.html")
        if "2015-01-01" <= r["accepted_et"][:10] <= "2026-03-31":
            transfers[r["accepted_et"][:4]] += 1
        if "2015-01-01" <= r["filed"] <= "2026-03-31":
            transfers[r["filed"][:4]] -= 1
    assert len(edges) == 4 and sum(transfers.values()) == 3
    for r in forward:
        assert int(r["mislabelled_et"]) == conflicts[r["year"]]
        assert int(r["releases"]) == int(r["same_utc"])+conflicts[r["year"]]
        assert int(r["other_or_missing"]) == 0
        assert int(r["later"]) <= int(r["statement"]) == int(r["knowledge_equals_header"])
    assert [r["year"] for r in forward] == [r["filing_year"] for r in reverse]
    for x, y in zip(forward, reverse, strict=True):
        assert int(y["sec_item_202"]) == int(y["in_feed"])+int(y["missing"])
        assert int(y["missing_with_link"]) <= int(y["missing"])
        assert int(x["releases"])-int(y["in_feed"]) == transfers[x["year"]]
    assert sum(int(x["sec_item_202"]) for x in reverse) == 206934
    assert sum(int(x["missing"]) for x in reverse) == sum(int(x["count"]) for x in targets) == 3120
    assert len(targets) == len({r["cik"] for r in targets}) == 14
    linked = {x["cik"]: x for x in targets if x["any_symbol_link"] == "True"}
    assert len(recovered) == sum(int(x["missing_with_link"]) for x in reverse) == len(linked) == 2
    for r in recovered:
        x = linked[r["cik"]]
        assert r["vendor_status"] == "unparsed" and int(x["count"]) == 1
        assert x["first"] == x["last"] == r["reported_et"][:10]


def documentation():
    sample = read("document_sample")
    band = read("form4_cutoff")
    unique(sample)
    unique(band)
    assert len(sample) == 90 and len(band) == 878
    quarters = {f"{yr}q{q}" for yr in range(2015, 2027)
                for q in range(1, 5) if (yr, q) <= (2026, 1)}
    assert {(r["quarter"], r["kind"]) for r in sample} == {(q, k) for q in quarters for k in ("eps", "buy")}
    for r in sample+band:
        assert r["status"] == "ok" and r["date_ok"] == r["issuer_flag_ok"] == "1"
    passed = Counter()
    for r in sample:
        # Only the displayed cents survive for the buy sample, so preserve
        # ambiguity within one cent of the original 0.011 comparison.
        if r["kind"] == "buy":
            diff = abs(Decimal(r["check"])-Decimal(r["bulk"]))
            if diff == 0 or diff > Decimal(".021"):
                assert int(r["value_ok"]) == int(diff == 0)
        else:
            assert int(r["value_ok"]) == int(tuple(map(json.loads, r["check"].split("/")))
                                             == tuple(map(json.loads, r["bulk"].split("/"))))
        passed[r["kind"]] += int(r["value_ok"])
    assert passed == {"eps": 42, "buy": 27}
    counts = Counter()
    for r in band:
        x, y, z = (Decimal(r[name]) for name in ("bulk_usd", "xml_usd", "cent_price_usd"))
        assert 99900 <= x <= 100100
        assert int(r["bulk_include"]) == int(x >= 100000)
        assert int(r["xml_include"]) == int(y >= 100000)
        assert int(r["cents_explain"]) == int(abs(z-x) < Decimal(".011"))
        counts[(x >= 100000, y >= 100000)] += 1
    assert counts == {(False, False): 414, (True, False): 31, (False, True): 9, (True, True): 424}


def ownership(first):
    events = read("owner_review", ROOT)
    unique(events)
    timing = ZoneInfo("America/New_York")
    flagged, missing = [], []
    for r in events:
        a, c, d = (r[key] for key in ("accession", "cik", "file_date"))
        if r["review"] == "page":
            iso = r["sec_timestamp"]
            t = datetime.fromisoformat(iso).astimezone(timing).replace(tzinfo=None)
            assert str(t) == r["accepted_et"] and r["matches"] == "1"
            assert str(t.date()) > d or d != r["sec_file_date"]
            flagged.append([a, r["sec_file_date"], iso, str(t), d, c])
        else:
            assert r["review"] in ("http_404", "unavailable") and not r["accepted_et"]
            missing.append([a, d, c, "False", "False"])
    counts = read("owner_coverage")
    total = sum(int(r["records"]) for r in counts)
    assert total == 950716+108133
    assert total-sum(int(r["matched"]) for r in counts) == len(missing) == 13
    assert len(flagged) == 71 and int(first["targets"])-int(first["matched"]) == len(missing)
    for name, rows in [("owner_exceptions", flagged), ("owner_missing", missing),
                       ("owner_coverage", [list(r.values()) for r in counts])]:
        assert checksum(rows) == first[name+"_sha256"]
        assert len(rows) == int(first[name+"_rows"])


def identity(first, second):
    changes = read("sec_identity_changes", ROOT)
    issuers = {r["cik"] for r in changes}
    assert len(issuers) == len(changes) == 5
    for r in changes:
        assert r["before_sha256"] != r["after_sha256"]
        assert all(re.fullmatch(r"[a-f0-9]{64}", r[side+"_sha256"]) for side in ("before", "after"))
    assert first["issuer_rows"] == second["issuer_rows"] == "76883"
    assert first["issuer_sha256"] != second["issuer_sha256"]
    assert sum(int(r["current_changed"]) for r in changes) == 4
    assert sum(int(r["added"])+int(r["removed"]) > 0 for r in changes) == 3
    assert sum(int(r["name_changed"]) for r in changes) == 1
    assert sum(int(r["sic_changed"]) for r in changes) == 1
    import gzip
    with gzip.open(ROOT/"filing_days.csv.gz", "rt", newline="") as stream:
        linked = Counter(r["cik"] for r in csv.DictReader(stream) if r["cik"] in issuers)
        assert linked == {"1574235": 43}
    with gzip.open(DATA/"test/release_primary.csv.gz", "rt", newline="") as stream:
        assert not any(row["cik"] in issuers for row in csv.DictReader(stream))


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    first, second = read("sec_versions", ROOT)
    assert first["sha256"] != second["sha256"] and first["size"] != second["size"]
    for field in ("history", "item202", "eightk_times", "owner_coverage",
                  "owner_exceptions", "owner_missing"):
        assert first[field+"_rows"] == second[field+"_rows"]
        assert first[field+"_sha256"] == second[field+"_sha256"]
    assert all(first[k] == second[k] for k in ("targets", "matched", "exceptions"))
    for file in ("owner_meta.json", "sec_meta.json"):
        raw = json.loads((DATA/file).read_text())
        for key, value in raw.items():
            label = "history_rows" if key == "filing_rows" else key
            assert str(value) == first[label], key
    assert int(first["item202_rows"]) == 206934+1  # A repeated filing, before deduplication
    by_year()
    documentation()
    ownership(first)
    identity(first, second)
    print("Reconciled the ten archived evidence files, 161 time conflicts, 90 document samples,"
          " 878 amount checks and 84 ownership exceptions or missing records.")


if __name__ == "__main__":
    main()
