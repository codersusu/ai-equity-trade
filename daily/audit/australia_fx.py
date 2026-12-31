"""Read the H.10 weekly calendar and distinguish observation, release and update dates."""

import hashlib
import json
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

from lxml import html

from . import calendars
from .sources import require

SYD = ZoneInfo("Australia/Sydney")
NY = calendars.NY
FIRST = date(2010, 1, 1)
STOP = date(2022, 1, 1)
FED = "https://www.federalreserve.gov/releases/h10/"
STATIC = {"dates": FED + "releaseDates.json", "history": FED + "hist/dat00_al.htm"}
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
FULLDATE = r"([A-Z][a-z]+)\s+([0-9]{1,2}),\s*([0-9]{4})"


def h10_url(issue):
    require(FIRST <= issue < STOP, "out-of-period release")
    return f"{FED}{issue:%Y%m%d}/"


def stamp(data):
    """Fingerprint for the scoped fields, never a replacement for the raw hash."""
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def month_ends(path):
    events = calendars.read_sessions(path, FIRST, STOP)
    last = {}
    for d, (opened, closed) in events.items():
        review = datetime.combine(d, time(23, 30), SYD)
        require(
            opened.astimezone(SYD).date() == d and closed < review, "unexpected session boundaries"
        )
        last[d.year, d.month] = review
    require(len(last) == 144, "missing month")
    return list(last.values())


def directory(path):
    days = []
    for year in json.loads(path.read_bytes()):
        y = int(year["yearValue"])
        if not FIRST.year <= y < STOP.year:
            continue
        for row in year["Months"]:
            for token in row["Dates"]:
                d = datetime.strptime(token, "%Y%m%d").date()
                require(d.year == y and token[:6] == row["MonthValue"], "release date directory")
                days.append(d)
    require(days and len(days) == len(set(days)), "missing or duplicated release date")
    return sorted(days)


def clock(releases, review):
    require(review.tzinfo is not None, "zoned review required")
    times = (datetime.combine(d, time(16, 15), NY) for d in releases)
    published = max((t for t in times if t <= review), default=None)
    require(
        published is not None and review - published < timedelta(days=10), "check release calendar"
    )
    return published.date()


def label(text):
    m, d, y = text
    return date(int(y), MONTHS.index(m.capitalize()) + 1, int(d))


def unique(values, name):
    require(len(values) == 1, f"need one {name}")
    return values[0]


def fields(row):
    return [" ".join(x.text_content().split()) for x in row.xpath("./th|./td")]


def preformat(content):
    labels = unique(re.findall(r"^ +COUNTRY +UNIT +(.+)$", content, re.MULTILINE), "fixed heading")
    headings = re.split(r"\s{2,}", labels.strip())
    line = unique(
        [s for s in content.splitlines() if s.lstrip().startswith("*AUSTRALIA")], "fixed AUD"
    )
    require(
        " ".join(line[:25].split()) == "*AUSTRALIA DOLLAR" and len(line.rstrip()) <= 90,
        "pre format",
    )
    # Old reports use blank 13-character cells for holidays, including on Friday.
    return headings, [line[t : t + 13].strip() for t in range(25, 90, 13)]


def tabular(doc):
    records = [fields(row) for row in doc.xpath("//tr")]
    headings = unique([r for r in records if r[:2] == ["COUNTRY", "CURRENCY"]], "table heading")
    aus = unique([r for r in records if r[:2] == ["*AUSTRALIA", "DOLLAR"]], "AUD row")
    return headings[2:], aus[2:]


def normalize(text):
    if not text or text == "ND":
        return None
    require(re.fullmatch(r"[0-9]\.[0-9]{4}", text) and D(text) > 0, "unrecognized AUD rate")
    return text


def weekday_dates(issue, names):
    first = issue - timedelta(days=issue.weekday() + 7)
    days = [first + timedelta(days=i) for i in range(5)]
    require(len(names) == 5, "week must have five cells")
    for d, n in zip(days, names, strict=True):
        token = re.fullmatch(r"([A-Za-z]{3})\.?\s+([0-9]{1,2})", n)
        require(
            token and token[1] == MONTHS[d.month - 1][:3] and int(token[2]) == d.day,
            f"unverified week for {issue}",
        )
    return days


def weekly(path, issue):
    doc = html.fromstring(path.read_bytes())
    text = " ".join(" ".join(doc.xpath("//text()")).split())
    printed = label(
        unique(re.findall("Release Date: " + FULLDATE, text, re.IGNORECASE), "printed date")
    )
    updated = label(
        unique(re.findall("Last update: " + FULLDATE, text, re.IGNORECASE), "update date")
    )
    require(updated >= printed, "update precedes release")
    require("* U.S. dollars per currency unit" in text, "unverified direction")
    pre = doc.xpath("//pre")
    labels, amounts = preformat(unique(pre, "text block").text_content()) if pre else tabular(doc)
    days = weekday_dates(issue, labels)
    cells = {str(d): normalize(v) for d, v in zip(days, amounts, strict=True)}
    require(any(cells.values()), "no AUD rate on release")
    return {"release": str(printed), "update": str(updated), "USD_per_AUD": cells}


def history(path):
    doc = html.fromstring(path.read_bytes())
    require(
        "(Rates in U.S. dollars per Australian dollar)" in doc.text_content(), "history direction"
    )
    block = unique(doc.xpath('//table[@class="pubtables"]'), "country history")
    data = {}
    for tr in block.xpath(".//tr"):
        r = fields(tr)
        if not r or r == ["Date", "Rate"]:
            continue
        require(len(r) == 2 and re.fullmatch(r"\d{1,2}-[A-Z]{3}-\d{2}", r[0]), "unknown date")
        d, m, y = r[0].split("-")
        year = 2000 + int(y)
        if not FIRST.year <= year < STOP.year:
            continue
        day = date(year, [a[:3].upper() for a in MONTHS].index(m) + 1, int(d))
        require(day.weekday() < 5 and day not in data, "duplicate or weekend H.10")
        data[day] = normalize(r[1])
    dates = [FIRST + timedelta(days=i) for i in range((STOP - FIRST).days)]
    require(sorted(data) == [d for d in dates if d.weekday() < 5], "incomplete history labels")
    return data


def record(review, issue, info, history):
    require(info["release"] == str(issue), "release mismatch")
    d = max(date.fromisoformat(k) for k, v in info["USD_per_AUD"].items() if v is not None)
    value = info["USD_per_AUD"][str(d)]
    same = history.get(d)
    end = max(k for k, v in history.items() if v and datetime.combine(k, time(12), NY) <= review)
    observed = history[end]
    update = date.fromisoformat(info["update"])
    require(d <= end <= review.date(), "order of observations")
    return {
        "sydney": review.isoformat(),
        "review_et": review.astimezone(NY).isoformat(),
        "issue": str(issue),
        "updated": str(update),
        "updated_before_review_et_date": update < review.astimezone(NY).date(),
        "quoted": str(d),
        "quote_age_dates": (review.date() - d).days,
        "release_age_dates": (review.date() - issue).days,
        "publication_lag_dates": (issue - d).days,
        "scheduled_usd_per_aud": value,
        "history_same_date": same,
        "latest_observation": str(end),
        "later_history_usd_per_aud": observed,
        "observation_minus_release_bp": str(round(10000 * (D(observed) / D(value) - 1), 6)),
    }
