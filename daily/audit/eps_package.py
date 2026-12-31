"""Narrow EDGAR text-submission fallback for specified 10-Q accessions only."""

import re
from datetime import date, datetime

from .filings import NY
from .sources import require

# These packages were obtained after two link failures and one date conflict.
NO_INDEX = "0001731122-20-000836"
NO_INSTANCE_LINK = "0000318833-19-000041"
CONFLICT = "0001564590-20-038393"
PACKAGES = (NO_INDEX, NO_INSTANCE_LINK, CONFLICT)


def header(raw, row):
    start, boundary, _ = raw.partition(b"</SEC-HEADER>")
    require(boundary and len(start) < 100_000, "missing or excessive package header")
    lines = start.decode("ascii")

    def get(label):
        matches = re.findall(
            r"^[ \t]*" + re.escape(label) + r"[ \t]*([^\r\n]+)", lines, re.MULTILINE
        )
        require(len(matches) == 1, "unexpected header field " + label)
        return matches[0].strip()

    acc = row["accession"]
    require(
        get("ACCESSION NUMBER:") == acc
        and int(get("CENTRAL INDEX KEY:")) == row["cik"]
        and get("CONFORMED SUBMISSION TYPE:") == "10-Q",
        "different submission",
    )
    accepted = datetime.strptime(get("<ACCEPTANCE-DATETIME>"), "%Y%m%d%H%M%S").replace(tzinfo=NY)
    target = date.fromisoformat(get("CONFORMED PERIOD OF REPORT:"))
    filed = date.fromisoformat(get("FILED AS OF DATE:"))
    stamp = date.fromisoformat(get("<SEC-HEADER>" + acc + ".hdr.sgml :"))
    return accepted, filed, target, str(stamp)


def extract(raw, kind):
    require(kind in ("10-Q", "EX-101.INS"), "unsupported package type")
    chunks = raw.split(b"<DOCUMENT>\n<TYPE>" + kind.encode() + b"\n")
    require(len(chunks) == 2, "no unique package section")
    part, end, _ = chunks[1].partition(b"</DOCUMENT>")
    head, tag, body = part.partition(b"<TEXT>")
    require(end and tag and b"<DOCUMENT>" not in part, "truncated package")
    names = re.findall(rb"^<FILENAME>([a-zA-Z0-9._-]+)$", head, re.MULTILINE)
    require(len(names) == 1, "invalid package filename")
    data = body.strip()
    require(data.endswith(b"</TEXT>"), "incomplete text")
    data = data.removesuffix(b"</TEXT>").strip()
    if data.startswith(b"<XBRL>"):
        require(data.endswith(b"</XBRL>"), "unclosed XBRL")
        data = data.removeprefix(b"<XBRL>").removesuffix(b"</XBRL>").strip()
    require(data, "empty package section")
    if kind == "10-Q":
        require(b"<SEQUENCE>1\n" in head, "unexpected primary document")
    return names[0].decode("ascii"), data
