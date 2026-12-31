"""Retrieve pinned public inputs. No account or API keys. Default to offline."""
import argparse
import csv
import hashlib
from http.client import IncompleteRead
import io
import sys
import time
from urllib.request import Request, urlopen

from acquire_sec import CACHE, HOME, UA

PARENT = HOME.parent
sys.path.insert(0, str(PARENT))
import sources as sources  # noqa: E402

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
    """Keep the received prefix on a dropped large public archive.

    Only append for the same strong ETag and the exact missing byte range.
    A server that sends a full 200 instead starts a new buffer. The caller
    still checks the entire archive's frozen SHA-256 before processing it.
    """
    size = int(size) if size is not None else None
    sink, tag = io.BytesIO(), None
    for i in range(5):
        try:
            headers = {"User-Agent": UA}
            start = sink.tell()
            if size and tag and 0 < start < size:
                headers.update({"Range": f"bytes={start}-{size-1}", "If-Range": tag})
            else:
                start = 0
            request = Request(url, headers=headers)
            with urlopen(request, timeout=300) as res:
                etag = res.headers.get("ETag", "")
                if res.status == 200:
                    sink = io.BytesIO()
                    tag = etag if etag.startswith('"') and etag.endswith('"') else None
                elif not (res.status == 206 and start and tag == etag
                          and res.headers.get("Content-Range") == f"bytes {start}-{size-1}/{size}"):
                    tag = None
                    raise IOError("Mismatch in resumed input")
                while part := res.read(1024**2):
                    sink.write(part)
                    if size is not None and sink.tell() > size:
                        raise IOError("Longer than published input")
            if size is not None and sink.tell() != size:
                raise IOError("Truncated input")
            sink.seek(0)
            return sink
        except (OSError, IncompleteRead) as e:
            if i == 4:
                raise
            print("Retry", getattr(e, "code", "transport"), url.split("/")[-1],
                  "at", sink.tell() if tag and size and sink.tell() < size else 0, flush=True)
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
