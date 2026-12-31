"""Optional source audit of the frozen corporate disclosure directory.

The research uses only SEC filing-index facts. Preserve the earlier
clock-audit cache and its narrower date boundary without modification.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path

from acquire_sec import CACHE, HOME, extract, ranges

FOLDER = CACHE/"material"
PIN = HOME/"material_meta.json"
FIRST, LAST = "2011-12-01", "2026-12-23"


def run(download=False, archive=None):
    if (archive is None) == (not download):
        raise ValueError("Select exactly one of --download or --zip")
    FOLDER.mkdir(exist_ok=True, parents=True)
    if download:
        data, info = ranges()
    else:
        with archive.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        data = archive
        info = dict(size=archive.stat().st_size, sha256=digest)
    if PIN.exists() and info["sha256"] != json.loads(PIN.read_text())["sha256"]:
        raise ValueError("Changed SEC directory, use the frozen facts or the original ZIP")
    info.update(first=FIRST, last=LAST)
    extract(data, info, folder=FOLDER, start=FIRST, end=LAST)
    with gzip.open(FOLDER/"filings.csv.gz", "rb") as stream:
        info["filings_uncompressed_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    if PIN.exists():
        ref = json.loads(PIN.read_text())
        assert all(ref[k] == info[k] for k in info)
    else:
        (FOLDER/PIN.name).write_text(json.dumps(info, indent=2)+"\n")
    print("Record stream checked", info["filing_rows"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--download", action="store_true")
    source.add_argument("--zip", type=Path, dest="archive")
    run(**vars(cli.parse_args()))
