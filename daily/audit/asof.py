"""Small US historical information contract. Metadata first, payload read only after selection.

No market data feed, model, execution or holdout-unlocking function. The caller must
supply trustworthy source versions, clocks and an index physically separated from any
held-out data. This example does not protect against a malicious input manifest.
"""

import hashlib
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from . import design
from .sources import require

NY = ZoneInfo("America/New_York")
YEARS = design.read_draft()["calendar_years"]
require(
    YEARS["walk_forward"][1] < YEARS["restricted"][0] == 2022,
    "review restricted period before updating the contract",
)
PayloadReader = Callable[[str], bytes]


def instant(t):
    require(
        isinstance(t, datetime) and t.tzinfo is not None and t.utcoffset() is not None,
        "timestamp must carry a UTC offset",
    )
    utc = t.astimezone(UTC)
    require(
        utc.astimezone(t.tzinfo).replace(tzinfo=None) == t.replace(tzinfo=None),
        "nonexistent local timestamp",
    )
    return utc


def year(t):
    return instant(t).astimezone(NY).year


@dataclass(frozen=True)
class Field:
    provider: str
    security_id: str
    item: str
    effective: datetime

    def __post_init__(self):
        require(
            all(
                isinstance(x, str) and x.strip()
                for x in (self.provider, self.security_id, self.item)
            ),
            "incomplete identifier",
        )
        object.__setattr__(self, "effective", instant(self.effective))


@dataclass(frozen=True)
class Revision:
    field: Field
    number: int
    published: datetime
    received: datetime
    validated: datetime | None
    content_sha256: str | None  # None only for a withdrawal, never an unknown value.

    def __post_init__(self):
        require(type(self.number) is int and self.number > 0, "invalid source revision")
        require(isinstance(self.field, Field), "invalid field")
        published, received = instant(self.published), instant(self.received)
        require(published <= received, "received before publication")
        if self.validated is not None:
            require(received <= instant(self.validated), "validated before receipt")
        require(
            self.content_sha256 is None or re.fullmatch(r"[a-f0-9]{64}", self.content_sha256),
            "invalid payload fingerprint",
        )


@dataclass(frozen=True)
class Observation:
    status: str
    revision: int | None = None
    payload: bytes | None = None


def _lookup(index: Iterable[Revision], key: Field, cutoff: datetime, read: PayloadReader):
    # A rejected revision is held pending until resolved by a new authoritative record.
    if key.effective >= cutoff:
        return Observation("not_effective")
    require(year(key.effective) >= YEARS["warmup"][0], "outside study history")
    seen = [r for r in index if r.field == key and instant(r.received) < cutoff]
    if not seen:
        return Observation("unseen")
    version = max(r.number for r in seen)
    latest = [r for r in seen if r.number == version]
    identities = {(instant(r.published), r.content_sha256) for r in latest}
    require(len(identities) == 1, "conflicting metadata for the same source revision")
    if not any(r.validated is not None and instant(r.validated) < cutoff for r in latest):
        return Observation("pending", version)
    sha = latest[0].content_sha256
    if sha is None:
        return Observation("withdrawn", version)
    content = read(sha)
    require(
        isinstance(content, bytes) and hashlib.sha256(content).hexdigest() == sha,
        "historical payload changed",
    )
    return Observation("available", version, content)


def feature(index: Iterable[Revision], key: Field, decision: datetime, read: PayloadReader):
    """Use the original prediction clock, not the later training or valuation time."""
    cutoff = instant(decision)
    require(
        YEARS["development"][0] <= year(cutoff) <= YEARS["walk_forward"][1],
        "decision outside development or rolling evidence",
    )
    return _lookup(index, key, cutoff, read)


def label(
    index: Iterable[Revision],
    target: Field,
    read: PayloadReader,
    *,
    predicted: datetime,
    fit: datetime,
    purge_from: datetime,
    validation_year: int,
):
    """Read an already completed outcome as of a historical model fit.

    The caller chooses and logs purge_from on the appropriate session calendar.
    A target ending at or after this boundary is not admitted for training.
    """
    lo, hi = YEARS["walk_forward"]
    require(
        type(validation_year) is int and lo <= validation_year <= hi,
        "not a rolling validation year",
    )
    start = datetime(validation_year, 1, 1, tzinfo=NY).astimezone(UTC)
    signal, cutoff, purge = map(instant, (predicted, fit, purge_from))
    require(
        year(signal) >= YEARS["development"][0] and signal < purge <= cutoff <= start,
        "invalid annual training clocks",
    )
    require(target.effective > signal, "outcome must end after the prediction")
    if target.effective >= purge:
        return Observation("purged")

    # Forecasts announced before the outcome cannot be used as realized labels.
    def realized():
        for r in index:
            if r.field == target and instant(r.received) < cutoff:
                require(
                    instant(r.published) >= target.effective, "outcome disclosed before realization"
                )
                yield r

    return _lookup(realized(), target, cutoff, read)
