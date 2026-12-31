"""As-of issuer mapping, reporting history and public events.

No present-day symbol table, price outcomes or completed trading days are
used to admit a name. The security set is a historical reporting proxy.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from inputs import HOME, PARENT, sp_inputs
from ledger import CAL
from clock_audit import releases
import fundamentals
import insiders

DAYS = CAL.dates
ORD = DAYS.to_numpy("datetime64[D]").astype("i8")
STRIDE = 100_000
SKIP_SIC = [6722, 6726, 6770]


def sp_members():
    spans_path, changes_path = sp_inputs()
    periods = pd.read_csv(spans_path, keep_default_na=False)
    periods = periods[(periods.start_date <= "2026-03-31") &
                      ((periods.end_date > "2014-12-01") | (periods.end_date == ""))]
    members = pd.DataFrame(False, index=DAYS, columns=sorted(periods.ticker.unique()))
    for r in periods.itertuples():
        active = (DAYS >= r.start_date) & (DAYS < (r.end_date or "2100-01-01"))
        assert not members.loc[active, r.ticker].any()
        members.loc[active, r.ticker] = True
    changes = pd.read_csv(changes_path, parse_dates=["date"], keep_default_na=False)
    changes = changes.sort_values("date")
    assert changes.date.is_unique
    stamps = changes.date.searchsorted(DAYS, side="right")-1
    assert (stamps >= 0).all()
    sets = [set(x.split(",")) for x in changes.tickers]
    for j, k in enumerate(stamps):
        assert sets[k] == set(members.columns[members.values[j]])
    return members


def old_pool():
    names = pd.read_csv(PARENT/"stocks.csv", keep_default_na=False).set_index("symbol")
    assert names.index.is_unique and len(names) == 65
    return sorted(names.index)


def quarters(kind, end, folder, keys, **kw):
    chosen = [k for k in keys if k <= str(pd.Period(end, freq="Q")).lower()]
    frames = [pd.read_csv(folder/f"{k}-{kind}.csv.gz", keep_default_na=False, **kw) for k in chosen]
    return pd.concat(frames, ignore_index=True)


def ownership_availability(records, reviewed=None):
    """Apply the later-of rule to individually checked filing exceptions.

    Current tickers are never an input. Where a single retained link was
    chosen among several filings, delay that link too (conservative).
    """
    if reviewed is None:
        reviewed = pd.read_csv(HOME/"owner_review.csv", keep_default_na=False)
    if not reviewed.accession.is_unique:
        raise ValueError("Repeated ownership review")
    changes = reviewed.set_index("accession")
    affected = records.ACCESSION_NUMBER.isin(changes.index)
    if not affected.any():
        return records
    x = records.loc[affected]
    rows = changes.loc[x.ACCESSION_NUMBER]
    missing = rows.accepted_et.eq("")
    if missing.any():
        # A document missing in both the discovery ZIP and the original
        # archives may have been withdrawn. Remove only that exact link.
        if ("review" not in rows or "usd" in records or
                not rows.loc[missing, "review"].isin(["unavailable", "http_404"]).all() or
                not rows.loc[missing, "sec_timestamp"].eq("").all()):
            raise ValueError("Unresolved ownership date")
        unavailable = rows.index[missing]
        retained = records.loc[~records.ACCESSION_NUMBER.isin(unavailable)]
        return ownership_availability(retained, reviewed)
    filed = pd.to_datetime(rows.file_date, format="%Y-%m-%d")
    when = pd.to_datetime(rows.accepted_et, format="%Y-%m-%d %H:%M:%S").dt.normalize()
    if not np.array_equal(filed.values, x.date.values) or not np.array_equal(rows.cik.values, x.cik.values):
        raise ValueError("Date or issuer mismatch in reviewed ownership filings")
    output = records.copy()
    output.loc[affected, "date"] = np.maximum(when.values, filed.values)
    return output


def links_from_files(end):
    rows = quarters("links", end, insiders.DEST, insiders.QTRS, parse_dates=["date"],
                    usecols=["ACCESSION_NUMBER", "date", "cik", "ticker"])
    return ownership_availability(rows).drop(columns="ACCESSION_NUMBER")


def statement_availability(frame):
    """Use the first calendar date after both filing and actual acceptance.

    SEC can backdate a filing. 'date' denotes last information date, so
    next_trade and both issuer lookups remain strictly after this date.
    """
    frame = frame.copy()
    frame["file_date"] = pd.to_datetime(frame.filed, format="%Y%m%d")
    frame["accepted_date"] = pd.to_datetime(frame.accepted, errors="raise").dt.normalize()
    if frame.accepted_date.isna().any():
        raise ValueError("Check missing statement acceptance")
    frame["date"] = frame[["file_date", "accepted_date"]].max(axis=1)
    return frame


def reports_from_files(end):
    frame = quarters("data", end, fundamentals.DEST, fundamentals.QTRS,
                     dtype={"filed": str, "period": str, "cik": int})
    if not frame.accession.is_unique:
        raise ValueError("Check differences across SEC quarterly snapshots")
    frame = statement_availability(frame)
    for k in ["sic", "current", "year_ago"]:
        frame[k] = pd.to_numeric(frame[k], errors="coerce")
    return frame


def ordinal(series):
    return series.to_numpy("datetime64[D]").astype("int64")


def key(group, day):
    return np.asarray(group, dtype=np.int64)*STRIDE + np.asarray(day, dtype=np.int64)


class Latest:
    """The last observation strictly preceding a calendar date, by key."""

    def __init__(self, group, dates, value):
        self.keys = key(group, dates)
        if not (np.diff(self.keys) > 0).all():
            raise ValueError("Time series must be unique and sorted")
        self.v = np.asarray(value, dtype=np.int64)

    def prior(self, group, day, age):
        query = key(group, day)
        idx = np.searchsorted(self.keys, query, side="left")-1
        lag = query-self.keys[idx]
        valid = (idx >= 0) & (lag > 0) & (lag <= age) & (np.asarray(group) > 0)
        return np.where(valid, self.v[idx], 0), idx


class Identity:
    def __init__(self, links, reports):
        links = links.drop_duplicates(["ticker", "cik", "date"]).copy()
        self.symbols = pd.Index(sorted(links.ticker.unique()))
        links["s"] = self.symbols.get_indexer(links.ticker)+1
        links["day"] = ordinal(links.date)
        by_sym = links.sort_values(["s", "day", "cik"])
        # If two different CIKs claim a symbol on a date it is ambiguous.
        by_sym.loc[by_sym.duplicated(["s", "day"], keep=False), "cik"] = 0
        by_sym = by_sym.drop_duplicates(["s", "day"])
        prior = by_sym.groupby("s")[["cik", "day"]].shift().fillna(0)
        same = by_sym.cik.where(by_sym.cik.eq(prior.cik), 0)
        self.forward = Latest(by_sym.s, by_sym.day, same)
        self.support = prior.day.to_numpy("int64")
        by_cik = links.sort_values(["cik", "day", "s"])
        by_cik.loc[by_cik.duplicated(["cik", "day"], keep=False), "s"] = 0
        by_cik = by_cik.drop_duplicates(["cik", "day"])
        self.reverse = Latest(by_cik.cik, by_cik.day, by_cik.s)
        r = reports.sort_values(["cik", "date", "accession"]).drop_duplicates(
            ["cik", "date"], keep="last")
        sic = r.sic.fillna(0).astype(int)
        self.rpt = Latest(r.cik, ordinal(r.date), sic.where(~sic.isin(SKIP_SIC), 0))

    def resolve(self, sym_id, day):
        cik, idx = self.forward.prior(sym_id, day, 180)
        recent = day-self.support[idx] <= 365
        other, _ = self.reverse.prior(cik, day, 180)
        matched = np.where((sym_id == other) & recent & (sym_id > 0), cik, 0)
        sic, _ = self.rpt.prior(matched, day, 185)
        return matched, sic

    def symbols_for(self, cik, day):
        sid, _ = self.reverse.prior(cik, day, 180)
        issuer, sic = self.resolve(sid, day)
        valid = (cik == issuer) & (cik > 0)
        return np.where(valid, self.symbols.to_numpy()[sid-1], ""), np.where(valid, sic, 0)

    def grid(self, names, date_ids):
        codes = self.symbols.get_indexer(names)+1
        return self.resolve(codes[None, :], ORD[date_ids, None])


def eps_history(reports):
    """Sample standard deviation of up to 8 prior as-filed seasonal changes."""
    data = reports[reports.form.eq("10-Q") & reports.fp.isin(["Q1", "Q2", "Q3"])].copy()
    data = data.sort_values(["cik", "date", "accession"]).drop_duplicates(["cik", "period"])
    data = data.dropna(subset=["current", "year_ago"]).copy()
    data["change"] = data.current-data.year_ago
    # Form each window from scratch: an extreme old EPS can spoil
    # subtractions in an incremental rolling variance after it ages out.
    values = data.groupby("cik", sort=False).change
    samples = pd.concat([values.shift(k) for k in range(1, 9)], axis=1)
    data["scale"] = samples.std(axis=1, ddof=1).where(samples.count(axis=1) >= 6)
    # Tied filing dates use the scale preceding the first filing on that
    # date, even if it is missing. 'groupby.first' would skip a null.
    initial = data.drop_duplicates(["cik", "date"]).set_index(["cik", "date"]).scale
    data["scale"] = initial.reindex(pd.MultiIndex.from_frame(data[["cik", "date"]])).values
    data["score"] = (data.change/data.scale).where(data.scale > 1e-10)
    return data


def eps_events(reports):
    data = eps_history(reports)
    keep = (data.score >= 1) & np.isfinite(data.score)
    return data.loc[keep, ["date", "accession", "cik", "score"]].copy()


def buy_events(end, minimum=100_000):
    data = quarters("purchases", end, insiders.DEST, insiders.QTRS, parse_dates=["date"])
    data = ownership_availability(data)
    data = data.rename(columns={"ACCESSION_NUMBER": "accession", "usd": "score",
                                "ticker": "filed_symbol"})
    return data[data.score >= minimum].copy()


def next_trade(frame):
    t = DAYS.searchsorted(frame.date, side="right")
    z = frame.copy()
    z["i"] = t
    z["reported"] = frame.date.dt.strftime("%Y-%m-%d")
    return z[(z.i > 0) & (z.i < len(DAYS))]


def overnight(table):
    # At exactly 09:15 news has 30 minutes until the signal boundary.
    opens = DAYS+pd.Timedelta(hours=9, minutes=15)
    closes = DAYS+pd.Timedelta(hours=16)
    d = opens.searchsorted(table.local, side="left")
    prev = closes[d-1]
    viable = (d > 0) & (d < len(DAYS)) & (table.local >= prev) & CAL.full[d-1]
    out = table.loc[viable, ["cik", "accession", "local", "vendor_symbol", "ticker_confidence"]].copy()
    out["i"] = d[viable]
    out["reported"] = out.local.dt.strftime("%Y-%m-%d %H:%M:%S")
    out["score"] = 1.
    return out


def events_for(table, kind, book, end):
    frame = table[table.i.between(0, end-1)].copy()
    frame = frame[(DAYS[frame.i] >= "2015-01-01") & CAL.full[frame.i]].copy()
    frame["symbol"], frame["sic"] = book.symbols_for(frame.cik.to_numpy(), ORD[frame.i])
    frame["has_map"] = frame.symbol.ne("")
    frame["reported_active"] = frame.has_map & (frame.sic > 0)
    frame["kind"] = kind
    frame["year"] = DAYS[frame.i].year
    if kind == "buy":
        frame["consistent"] = frame.symbol.eq(frame.filed_symbol)
    elif kind == "results":
        # A diagnostic only. This vendor crosswalk is reconstructed ex post.
        frame["consistent"] = frame.symbol.eq(frame.vendor_symbol)
    else:
        frame["consistent"] = True
    frame["usable"] = frame.reported_active
    if kind == "buy":
        frame["usable"] &= frame.consistent
    counts = frame.groupby("year").agg(releases=("cik", "size"), issuers=("cik", "nunique"),
        mapped=("has_map", "sum"), recent_financials=("reported_active", "sum"),
        same_symbol=("consistent", "sum"), usable=("usable", "sum")).reset_index()
    counts.insert(0, "kind", kind)
    keep = frame[frame.usable].sort_values(["i", "symbol", "score", "accession"],
                                            ascending=[True, True, False, True])
    return keep.drop_duplicates(["i", "symbol"])[
        ["i", "symbol", "kind", "cik", "sic", "score", "accession", "reported"]], counts


@dataclass
class IssuerData:
    identity: Identity
    events: pd.DataFrame
    coverage: pd.DataFrame
    members: pd.DataFrame


def load_issuers(end_date):
    n = len(CAL.before(end_date).dates)
    reports = reports_from_files(end_date)
    book = Identity(links_from_files(end_date), reports)
    groups = {"results": overnight(releases()),
              "eps": next_trade(eps_events(reports)),
              "buy": next_trade(buy_events(end_date))}
    pairs = [events_for(table, kind, book, n) for kind, table in groups.items()]
    events, stats = [pd.concat(x, ignore_index=True) for x in zip(*pairs, strict=True)]
    assert not events.duplicated(["i", "symbol", "kind"]).any()
    return IssuerData(book, events, stats, sp_members())
