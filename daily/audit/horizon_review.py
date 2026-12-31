"""Verify original XBRL contexts and investigate the prespecified prospectus cases."""

import re
from collections import defaultdict
from decimal import Decimal as D
from zipfile import ZipFile

from lxml import etree, html

from .horizon_filings import LINKS
from .horizon_inputs import HEADING, index_label, table, years_in_heading
from .horizon_stats import status
from .sources import require

INSTANCE = "http://www.xbrl.org/2003/instance"
RR = {"http://xbrl.sec.gov/rr/2010-02-28", "http://xbrl.sec.gov/rr/2018-01-31"}
# Transcriptions of selected rows from separately filed prospectuses. Only
# row-identifying labels and percentages. Check the sequence, not a document-wide
# search for a convenient number. No repair is applied to any aggregate.
PRINTED = {
    "2011_all_one_high": ("returnbeforetaxes", "65.74 61.79", 0),
    "2011_all_one_near_half": ("beforetaxes", "50.06 -1.08 2.28", 0),
    "2011_all_ten_high_1": ("beforetaxes", "42.34 25.08 28.95", 2),
    "2011_all_ten_high_2": ("classabeforetaxes", "20.22 11.52 28.56", 2),
    "2011_all_ten_high_3": ("returnbeforetaxes", "53.33 23.85 28.45", 2),
    "2011_all_ten_median": ("returnsbeforetaxesclassa", "-0.38 2.90 3.70", 2),
    "2011_index_1_high": ("sp500index", "22.57 2.18", 0),
    "2011_index_1_low": ("sp500totalreturnindex", "6.54 5.17", 0),
    "2011_low_ten": ("returnbeforetaxes", "-99.63 -98.94 -97.01", 2),
    "2011_sp_one_near_half": ("beforetaxes", "49.62 -5.02 -0.53", 0),
    "2011_sp_ten_median": ("classareturnbeforetaxes", "7.30 1.41 2.10", 2),
    "2021_high_five_2": ("returnbeforetaxes", "29.24 7.27 7.66", 1),
}
PRINTED["2011_sp_ten_high_1"] = PRINTED["2011_all_ten_high_1"]


def labels(path, selected):
    with ZipFile(path) as z:
        names = table(z, "scn", "adsh seriesid classid seriesname classname ticker")
        return {
            (a, s, c): {"series_name": n, "class_name": cl, "ticker": ticker}
            for a, s, c, n, cl, ticker in names
            if (a, s, c) in selected
        }


def contexts(root):
    output = {}
    for el in root.findall(f"{{{INSTANCE}}}context"):
        key = el.get("id")
        require(key and key not in output, "missing or duplicate XML context")
        axes = {}
        for d in el.findall(".//{*}explicitMember"):
            name = d.get("dimension").split(":")[-1]
            require(name not in axes, "repeated dimension")
            axes[name] = d.text.split(":")[-1].removesuffix("Member")
        require(not el.findall(".//{*}typedMember"), "unreviewed typed dimension")
        output[key] = (
            axes,
            el.findtext("{*}period/{*}startDate"),
            el.findtext("{*}period/{*}endDate"),
        )
    return output


def unit_names(root):
    units = set()
    for unit in root.findall(f"{{{INSTANCE}}}unit"):
        children = unit.findall(f"{{{INSTANCE}}}measure")
        if len(children) == 1:
            el = children[0]
            text = el.text.split(":")
            if text[-1] == "pure" and el.nsmap.get(text[0] if len(text) > 1 else None) == INSTANCE:
                units.add(unit.get("id"))
    return units


def matches(axes, r, index):
    # The series and optional document are checked on both captions and numbers.
    expected = {"LegalEntityAxis": r.series}
    if r.doc:
        expected["DocumentInformationDocumentAxis"] = r.doc
    if not index or "ProspectusShareClassAxis" in axes:
        expected["ProspectusShareClassAxis"] = r.cl
    if index:
        name = axes.get("PerformanceMeasureAxis", "")
        if not index_label(name):
            return False
        expected["PerformanceMeasureAxis"] = name
    return axes == expected


def original(root, cs, units, r, h, end, index):
    hits = []
    captions = set()
    bars = []
    tag = f"AverageAnnualReturnYear{h:02d}"
    for x in root:
        key = x.get("contextRef")
        if not key:
            continue
        name = etree.QName(x)
        if name.namespace not in RR:
            continue
        axes, st, en = cs[key]
        if (
            axes.get("LegalEntityAxis") != r.series
            or axes.get("DocumentInformationDocumentAxis", "") != r.doc
        ):
            continue
        field = name.localname
        if field in HEADING:
            captions.update(years_in_heading(x.text or ""))
        if re.fullmatch("AnnualReturn[0-9]{4}", field):
            bars.append(int(field[-4:]))
        if field == tag and matches(axes, r, index):
            require(x.get("unitRef") in units, "not a pure ratio")
            hits.append((x, axes, st, en))
    require(captions == {str(end)} and max(bars, default=-1) == end, "period clues not reproduced")
    require(len(hits) == 1, "original numeric context ambiguous")
    x, axes, st, en = hits[0]
    value = r.comparator[h] if index else r.items[h].value
    require(D(x.text) == value, "archive amount differs from original")
    info = {
        "context_period": [st, en],
        "measure": axes.get("PerformanceMeasureAxis"),
        "xml_precision": x.get("decimals"),
        "tag": tag,
        "ratio": str(value),
    }
    return info, x.get("contextRef")


def text(node):
    return " ".join(" ".join(node.itertext()).replace("\u200b", "").split())


def normalized(s):
    # Accounting negatives in the selected Nuveen rows include extra spaces.
    s = re.sub(r"\(\s*(\d+\.\d+)\s*\)", r"-\1", s)
    return re.sub("[^a-z0-9.-]", "", s.lower())


def separate(key, plain):
    label, numbers, i = PRINTED[key]
    prefix = label + (r"[a-z]{0,60}" if "_index_" in key else "")
    target = prefix + re.escape(numbers.replace(" ", "")) + r"(?!\.)"
    require(len(re.findall(target, plain)) == 1, "printed row not unique: " + key)
    return D(numbers.split()[i]) / 100


def inline_tree(tree):
    by_key = defaultdict(list)
    for x in tree.iter("ix:nonfraction"):
        field = x.get("name", "").split(":")[-1]
        if field.startswith("AverageAnnualReturnYear"):
            by_key[x.get("contextref"), field].append(x)
    return by_key


def inline(cells, ctx, tag, index, h):
    hits = cells.get((ctx, tag), [])
    require(len(hits) == 1, "inline context missing or ambiguous")
    node = hits[0]
    require(node.get("scale") == "-2" and node.get("sign", "") in {"", "-"}, "check inline scale")
    value = D(node.get("sign", "") + text(node)) / 100
    rows = node.xpath("ancestor::tr[1]")
    require(len(rows) == 1, "not an inline table value")
    row = rows[0]
    line = normalized(text(row))
    if not index:
        require(
            any(s in line for s in ("beforetax", "nasdaq-1002xstrategyfund", "portfolio")),
            "unrecognized printed fund label: " + line[:60],
        )
        return value, {}
    options = {
        "russell1000growthindex": "Russell 1000 Growth",
        "russell1000valueindex": "Russell 1000 Value",
        "classw": "Class W",
    }
    matches = [name for slug, name in options.items() if line.startswith(slug)]
    require(len(matches) == 1, "unresolved benchmark label")
    sheets = row.xpath("ancestor::table[1]")
    require(len(sheets) == 1, "missing table")
    sp = [
        text(tr) for tr in sheets[0].xpath(".//tr") if normalized(text(tr)).startswith("sp500index")
    ]
    require(len(sp) == 1, "printed S&P row missing")
    fields = re.findall(r"(\d+\.\d+)\s*%", sp[0])
    require(len(fields) >= 3, "S&P comparison not legible")
    return value, {
        "printed_label": matches[0],
        "sp_printed_ratio": str(D(fields[{1: 0, 10: 2}[h]]) / 100),
    }


def inspect(paths, cases, names):
    rows = {}
    parser = etree.XMLParser(no_network=True, resolve_entities=False, remove_comments=True)
    for a, (xp, doc) in paths.items():
        root = etree.parse(str(xp), parser).getroot()
        cs = contexts(root)
        units = unit_names(root)
        web = html.fromstring(doc.read_bytes(), parser=html.HTMLParser(no_network=True))
        if a in LINKS:
            plain = normalized(text(web))
        else:
            cells = inline_tree(web)
        for key, (r, h) in cases.items():
            if r.sub.acc != a:
                continue
            end = int(key[:4]) - 1
            index = "_index_" in key
            info, ctx = original(root, cs, units, r, h, end, index)
            detail = {}
            if a in LINKS:
                shown = separate(key, plain)
                if index:
                    detail = {"printed_label": "S&P 500"}
            else:
                shown, detail = inline(cells, ctx, info["tag"], index, h)
            rows[key] = {
                "accession": a,
                "series": r.series,
                "class": r.cl,
                "document": r.doc,
                **names[a, r.series, r.cl],
                **info,
                "printed_ratio": str(shown),
                **detail,
                "printed_number_agrees": shown == D(info["ratio"]),
                "ten_year_fund_bars": status(r, end),
            }
    require(rows.keys() == cases.keys(), "missing case")
    return rows
