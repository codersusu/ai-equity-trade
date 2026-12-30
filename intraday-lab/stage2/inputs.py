"""Retrieve pinned public inputs. No account or API keys. Default to offline."""
import argparse
import csv
import hashlib
from http.client import IncompleteRead
import io
from pathlib import Path
import sys
import time
from urllib.request import Request, urlopen

from acquire_sec import CACHE, HOME, UA

PARENT = HOME.parent
sys.path.insert(0, str(PARENT))
import sources  # noqa: E402

OLD = PARENT/".cache"/"raw"
RAW = CACHE/"raw"


def records(path):
    with (HOME/path).open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


def hf():
    return records("hf_inputs.csv")


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_url(url, size=None):
    for i in range(5):
        try:
            sink = io.BytesIO()
            request = Request(url, headers={"User-Agent": UA})
            with urlopen(request, timeout=300) as res:
                while part := res.read(1024**2):
                    sink.write(part)
            if size is not None and sink.tell() != int(size):
                raise IOError("Truncated input")
            sink.seek(0)
            return sink
        except (OSError, IncompleteRead) as e:
            if i == 4:
                raise
            print("Retry", getattr(e, "code", "transport"), url.split("/")[-1], flush=True)
            time.sleep(max(int(getattr(e, "headers", {}).get("Retry-After", "0")), 5*2**i))


def obtain(row, download=False, persist=True):
    path = RAW/row["file"]
    if (OLD/path.name).exists():
        path = OLD/path.name
    if path.exists():
        digest = sha(path)
    else:
        if not download:
            raise FileNotFoundError(path)
        data = read_url(row["url"], row.get("bytes", row.get("reference_bytes")))
        digest = hashlib.sha256(data.getbuffer()).hexdigest()
    if digest != row["sha256"]:
        raise ValueError(f"{path.name} SHA-256 mismatch: {digest}")
    if not path.exists():
        if not persist:
            return data
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.getbuffer())
    return path


def sp_inputs(download=False):
    return [obtain(r, download) for r in records(PARENT/"archive_inputs.csv")
            if r["used_for"] == "membership"]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    args = cli.parse_args()
    print(sp_inputs(args.download))
    for row in hf():
        if not row["file"].startswith("finn-"):
            print(obtain(row, args.download), flush=True)
