# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#     "fonttools==4.61.1",
#     "reportlab==4.4.9",
#     "pillow==13.0.0",
#     "charset-normalizer==3.5.2",
#     "lxml==6.1.1",
# ]
# ///
"""Render the first discussion PDF from repository evidence, without raw market data.

Run from daily/ with uv run tools/brief.py, or install the packages above and
run python tools/brief.py. Use --check to compare with the committed PDF.
No credentials, browser or network calls are used by the renderer.
See README.md for the required Noto packages and limits of this snapshot.
"""

import argparse
import json
import os
import re
import sys
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont as Collection
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics as fm
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

base = Path(__file__).resolve().parents[1]
# This is a fixed report. Future work does not move its source references.
sha = "2fcb6417692f106f58215602858baeaace3a1883"
GIT = "https://github.com/codersusu/ai-equity-trade"
font_root = Path("/usr/share/fonts")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def setup_fonts(tmp):
    """Use the Simplified Chinese faces, convert cubic outlines and subset locally."""
    raw = Path(__file__).read_text(encoding="utf-8")
    chars = (set(map(ord, raw)) | set(range(32, 127))) - {9, 10, 13, 0xA0}
    for typ, style, face in (
        ("Sans", "Regular", "R"),
        ("Sans", "Bold", "B"),
        ("Serif", "Bold", "H"),
    ):
        path = font_root / "opentype/noto" / f"Noto{typ}CJK-{style}.ttc"
        with Collection(path, fontNumber=2) as f:
            src = f.getBestCmap()
            require(not (chars - src.keys()), f"Check glyph coverage of {path}")
            cmap = {n: src[n] for n in sorted(chars)}
            order = [".notdef"] + sorted(set(cmap.values()))
            fb = FontBuilder(f["head"].unitsPerEm, isTTF=True)
            fb.setupGlyphOrder(order)
            fb.setupCharacterMap(cmap)
            gs = f.getGlyphSet()
            glyphs = {}
            for name in order:
                pen = TTGlyphPen(None)
                gs[name].draw(Cu2QuPen(pen, max_err=0.7, reverse_direction=True))
                glyphs[name] = pen.glyph()
            fb.setupGlyf(glyphs)
            fb.setupHorizontalMetrics({g: f["hmtx"][g] for g in order})
            fb.setupHorizontalHeader(ascent=880, descent=-120)
            name = "ResearchBriefSC" + face
            fb.setupNameTable(
                {
                    "familyName": name,
                    "styleName": "Regular",
                    "psName": name,
                    "uniqueFontIdentifier": name,
                    "fullName": name,
                    "copyright": f["name"].getDebugName(0),
                    "licenseDescription": f["name"].getDebugName(13) or "SIL Open Font License 1.1",
                    "licenseInfoURL": "https://openfontlicense.org/",
                }
            )
            fb.setupOS2(
                sTypoAscender=880, sTypoDescender=-120, usWinAscent=1160, usWinDescent=288, fsType=0
            )
            fb.setupPost()
            # Copy the original face's timestamps instead of the generation time.
            fb.font.recalcTimestamp = False
            fb.font["head"].created = f["head"].created
            fb.font["head"].modified = f["head"].modified
            target = tmp / f"{face}.ttf"
            fb.save(target)
            fm.registerFont(TTFont(face, str(target)))
    for face, filename in [
        ("I", "NotoSans-Regular"),
        ("K", "NotoSans-Bold"),
        ("N", "NotoSansMono-Regular"),
        ("G", "NotoSerif-Bold"),
    ]:
        fm.registerFont(TTFont(face, str(font_root / "truetype/noto" / f"{filename}.ttf")))


# External links also occur in the four core files and their citation registry.
SOURCES = {
    "ag_000135720420000015_doc": "https://www.sec.gov/Archives/edgar/data/1357204/000135720420000015/dnkn-20191228x10k.htm",
    "ag_000167398520000009_doc": "https://www.sec.gov/Archives/edgar/data/1673985/000167398520000009/asix-20191231.htm",
    "agtransition": "https://storage.fasb.org/ASU%202018-11.pdf",
    "alpauct": "https://docs.alpaca.markets/docs/orders-at-alpaca",
    "asness": "https://pages.stern.nyu.edu/~lpederse/papers/ValMomEverywhere.pdf",
    "auc_aud": "https://www.federalreserve.gov/releases/h10/hist/dat00_al.htm",
    "auc_swmin": "https://help.selfwealth.com.au/hc/en-au/articles/360031496691-What-is-the-minimum-trade-value-I-can-buy",
    "auc_swpr": "https://www.selfwealth.com.au/pricing",
    "auc_swr2": "https://help.selfwealth.com.au/hc/en-au/articles/360040402972-Am-I-an-Australian-Resident-for-tax-purposes",
    "aucrel_20200427": "https://www.federalreserve.gov/releases/h10/20200427/",
    "bmk_rcre": "https://ideas.repec.org/p/nbr/nberwo/18050.html",
    "cl2": "https://link.springer.com/article/10.1057/jam.2013.11",
    "clp": "https://openaccess.city.ac.uk/id/eprint/17842/",
    "cpifrednotes": "https://fred.stlouisfed.org/series/CPIAUCNS",
    "datus": "https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins/fractional-share-investing-buying-slice-instead-whole-share",
    "epasecf": "https://www.sec.gov/corpfin/cf-manual/topic-13",
    "epsv_000162828018011119_doc": "https://www.sec.gov/Archives/edgar/data/922521/000162828018011119/a10q-q22018.htm",
    "epsv_000162828019010762_doc": "https://www.sec.gov/Archives/edgar/data/922521/000162828019010762/a10q-q22019.htm",
    "esmadataguide": "https://www.esma.europa.eu/publications-and-data/databases-and-registers",
    "esmarev2019": "https://www.esma.europa.eu/press-news/esma-news/esma-publishes-updated-results-annual-transparency-calculations-equity-and",
    "esmarevjuly": "https://www.esma.europa.eu/press-news/esma-news/update-annual-equity-transparency-calculations-%E2%80%93-application-tick-size-regime",
    "esmarevjune": "https://www.esma.europa.eu/press-news/esma-news/mifid-ii-esma-makes-available-updated-results-annual-transparency-calculations",
    "esmarevmarch": "https://www.esma.europa.eu/press-news/esma-news/mifid-ii-esma-makes-available-results-annual-transparency-calculations-equity",
    "faber2007": "https://mebfaber.com/wp-content/uploads/2016/05/SSRN-id962461.pdf",
    "ffIntl3": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_3developed.html",
    "ffMdef": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_factors.html",
    "ff_mom": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_mom_factor.html",
    "fidefrac": "https://www.fidelity.com/trading/fractional-shares",
    "fm1act": "https://www.sec.gov/files/form-n-1a.pdf",
    "fr_nasdouble": "https://www.govinfo.gov/content/pkg/FR-2017-08-25/pdf/2017-17999.pdf",
    "fr_ptturn98": "https://www.govinfo.gov/content/pkg/FR-1998-03-23/pdf/98-7070.pdf",
    "gp": "https://mysimon.rochester.edu/novy-marx/research/OSoV.pdf",
    "gpb1": "https://ideas.repec.org/a/eee/jfinec/v117y2015i2p225-248.html",
    "ibkrfees": "https://www.interactivebrokers.com/en/pricing/commissions-stocks.php",
    "ibkrfx": "https://www.interactivebrokers.com/en/pricing/commissions-spot-currencies.php",
    "ibkrinterest": "https://www.interactivebrokers.com/en/accounts/fees/pricing-interest-rates.php",
    "ibrcalc": "https://www.interactivebrokers.com/en/pricing/pricing-calculations-int.php",
    "indus": "https://ideas.repec.org/a/bla/jfinan/v54y1999i4p1249-1290.html",
    "insf4": "https://www.sec.gov/files/form4.pdf",
    "insfile_month_11_07": "https://www.sec.gov/Archives/edgar/data/1312109/0001312109-19-000010.txt",
    "insfile_month_11_18": "https://www.sec.gov/Archives/edgar/data/1372299/0001192482-19-000441.txt",
    "insfile_month_12_07": "https://www.sec.gov/Archives/edgar/data/1448705/0001553350-19-001245.txt",
    "investorT": "https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins/new-t1-settlement-cycle-what-investors-need-know-investor-bulletin",
    "jorda2": "https://www.frbsf.org/wp-content/uploads/wp2017-25.pdf",
    "jpm18list": "https://www.jpx.co.jp/english/markets/statistics-equities/price/00-archives-08.html",
    "jpu18qa": "https://www.jpx.co.jp/english/equities/improvements/unit/02.html",
    "jpuout": "https://www.jpx.co.jp/english/listing/stocks/delisted/archives-08.html",
    "jputarget": "https://www.jpx.co.jp/english/equities/improvements/unit/p6b22i00000036ja-att/nlsgeu000001nx7a.xls",
    "jpxm19": "https://www.jpx.co.jp/english/markets/statistics-equities/price/00-archives-07.html",
    "jt93w": "https://www.bauer.uh.edu/rsusmel/phd/jegadeesh-titman93.pdf",
    "jxeu": "https://data-api.ecb.europa.eu/service/data/EXR/D.JPY+USD.EUR.SP00.A?startPeriod=1999-01-01&endPeriod=2011-12-31&format=csvdata",
    "jxfrench": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_developed.html",
    "jxnyfred": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXJPUS&cosd=1990-12-01&coed=2011-12-31",
    "llmlookp": "https://arxiv.org/pdf/2309.17322",
    "momint": "https://ideas.repec.org/a/eee/jfinec/v105y2012i3p457-472.html",
    "monwfee": "https://info.monex.co.jp/wankabu/tesuryou.html",
    "monwrule": "https://info.monex.co.jp/wankabu/rule.html",
    "ms16k8ex": "https://www.sec.gov/Archives/edgar/data/789019/000119312516651176/d232602dex991.htm",
    "ms17k8ex": "https://www.sec.gov/Archives/edgar/data/789019/000119312517247395/d410488dex991.htm",
    "mtum_20201123": "https://www.sec.gov/Archives/edgar/data/1100663/000168386320014630/f7469d1.htm",
    "mxcfalo": "https://rpc.cfainstitute.org/research/financial-analysts-journal/2002/the-statistics-of-sharpe-ratios",
    "mxes2": "https://arxiv.org/pdf/cond-mat/0104295",
    "ndlpr": "https://www.sharadar.com/subscribe",
    "p_AMOM_2020": "https://www.sec.gov/Archives/edgar/data/1547950/000121390020023946/s127084_497k.htm",
    "pf_ann": "https://www.sec.gov/Archives/edgar/data/1547950/000121390021035250/s132352_ncsr.htm",
    "pf_mnn": "https://www.sec.gov/Archives/edgar/data/1100663/000119312521288828/d181988dncsr.htm",
    "rm01event": "https://www.sec.gov/Archives/edgar/data/1253317/000117184319007575/f8k_111519.htm",
    "rm19noticeidx": "https://www.sec.gov/Archives/edgar/data/1483195/000135445719000627/0001354457-19-000627-index.html",
    "rr_guide": "https://www.sec.gov/dera/data/rr1.pdf",
    "rr_page": "https://www.sec.gov/data-research/sec-markets-data/mutual-fund-prospectus-riskreturn-summary-data-sets",
    "rrgugg": "https://www.sec.gov/Archives/edgar/data/1064046/000119312521144383/d17081d485bpos.htm",
    "rrimom": "https://www.sec.gov/Archives/edgar/data/1592900/000182912621000103/alphaarchitecttrust_485bpos.htm",
    "rrimomxml": "https://www.sec.gov/Archives/edgar/data/1592900/000182912621000516/cik0001592900-20210125.xml",
    "rrultra": "https://www.sec.gov/Archives/edgar/data/1174610/000168386321005292/pt-20210923.htm",
    "rv_corsiw": "https://ideas.repec.org/a/oup/jfinec/v7y2009i2p174-196.html",
    "rv_pat": "https://ideas.repec.org/a/eee/econom/v160y2011i1p246-256.html",
    "secFSD": "https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets",
    "secftd": "https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data",
    "secind": "https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security",
    "secmethod": "https://www.sec.gov/marketstructure/mar_methodology.html",
    "sfdef2": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_me_inv.html",
    "sfdef4": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_developed.html",
    "sixdev": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_momentum_developed.html",
    "sx2_20161014": "https://www.sec.gov/Archives/edgar/data/1064641/000119312516738686/d270636d497.htm",
    "sx2_20161206": "https://www.sec.gov/Archives/edgar/data/1064641/000119312516786454/d235287dncsr.htm",
    "sx2_20180619": "https://www.sec.gov/Archives/edgar/data/1064641/000119312518196887/d578872d497.htm",
    "sx2_20181204": "https://www.sec.gov/Archives/edgar/data/1064641/000119312518342039/d623019dncsr.htm",
    "sx_ass": "https://ideas.repec.org/a/oup/rfinst/v22y2009i9p3329-3365.html",
    "trA_20181119_2": "https://www.treasurydirect.gov/instit/annceresult/press/preanre/2018/A_20181119_2.pdf",
    "usvol2015": "https://www.sec.gov/marketstructure/research/equity_market_volatility.pdf",
}

W, H = A4
L = 42
R = W - L
U = R - L
PAPER = "#FCFBF7"
INK = "#142F2D"
GREEN = "#006C61"
MOSS = "#27675D"
LIGHT = "#E2F0EA"
RULE = "#CBD8D3"
SUB = "#47645F"
CIN = "#AA4528"
GOLD = "#EFBA70"
WHITE = "#FFFFFF"
PINE = "#0F3C36"
GREY = "#E9ECE7"
PALE = "#F8EBDF"


def ref(k):
    if k.startswith("!"):
        name = k[1:]
        require((base / name.split("#")[0]).is_file(), f"Missing source {name}")
        return GIT + "/blob/" + sha + "/daily/" + name
    if k.startswith("@"):
        return data["sources"][k[1:]]["url"]
    return SOURCES[k]


# Keep the release and its chart inputs in sync. Normalize Git line endings.
PINNED = {
    "asof_fixture": "98cbf064c7e632ca5894266d840a47b00175ef2c8f45ca7ade3065af0a1e74aa",
    "asset_dates": "7900c07092ddf15a0d870a4d1f6250428d2037269e61ae61b90cf5107ad712cb",
    "australia": "9b598807d0e1bda12d2ec101f271135fe8291154b80b195511f9bfd7098b1fc1",
    "basket_activity": "e7f4f9cafc87837f6367ba3e09eadb7aeb0ddfd594a5cb768d997fe88d7237cc",
    "basket_budget": "68233d921123d507e46c860f932f9457149915dee6fa09b89676326c82554621",
    "basket_rounding": "44823f7a9462ad143c0573fd5f826e7541fdc47cdc204ca77479cedf82241b91",
    "cash_fixture": "4aa94eef9add2f3e6c9435be6bc65fa4f091f4e23e757aefc6871e330d57eca0",
    "continuity_register": "7df84f2600f5cc2a1fe0c354d4b4c383bb37cba2e6de28b3cf9fd19b01a63066",
    "distribution_budget": "f914d047be4ec54c5fafb79f175ad274fa660263d89c627793a3b8b0803f4dbd",
    "eps_vintages": "7e9fd7a744f092671bfea89e5876201809480d25b9efafeef2a41492f182112e",
    "etf_scale": "25402f4ec8445253963dbce110f5baffe963c7c49029415a801d5cb229162e40",
    "fixed_fee": "b6ae9e4748be0e73e354063c745250ad1620f2c212955f2954c1514db69956b6",
    "fractional_budget": "1252cb4ea051b674290949185930eee30480114f202e2d4e1b9e65f61c872555",
    "fund_continuity": "d2848fe266019acd1b10f6e095fa1c6b4b4bc24b544be759312554613486f071",
    "fund_horizons": "eaa7433a8483d71d5388ac7a0fc37adf1281d33164b190012867596e034e5ca4",
    "holdings_frequency": "bc0c231aa4d26841d9e5b7dd5315f941520c57eddc5b225141a63ba1cf74b4f2",
    "inference": "d37c34603ed27bac220f18c96e59c1c89e8afcb73795141e0d8389b0524869b2",
    "inference_challenge": "b676bac256c8705216e6a624bd10bcddfd7c3329f7ee1f0427b86fa25b052ee5",
    "japan_transition": "4174546e0d6af2fc28e4b7708cb815be4fd9af642b66ea9eaeb44fa4fc1ee5cc",
    "limit_clock": "c1021cbcb8fe6d6668fba0129f75f80421028973d5468fbac93d5f296940a77c",
    "market_horizons": "5717d254620dbe842ad7253628c7f129cd42736e11fe77598e783ba7b3046d21",
    "market_score": "54999a6645ca3e44c5fbd4d1645f5c0672530a335fe0820d577b06f52c9bee39",
    "panel_coverage": "fdb3cdaaf7b147f490f9a59e6105246e984e8afeb7bf530e8ef3f3b72a802597",
    "paper_frequency": "f5ee3e71783bf183e811f27e67ebaa7200865b630dfcd3ff1c59ac258b479388",
    "published_styles": "8696ee1c9a0b46e356888a15ecc2d11820997ca0b1265d18ee229c66b6790d15",
    "reading_crosscheck": "dc1ee37300a4195e9a49fc1d5177878a8f6ae580329ad18828f1cedf4c448b37",
    "reading_provenance": "bd2df7e86328d02a96a077f6bc92bc3c09fc7077449969b113607e71021b0a33",
    "reading_results": "cbfdb676d25e17f41b546ab1f1de1f0c3548fa02fb27662d27624c427925a769",
    "removal": "01b21556b529a621f9947a90eb1441aeafc48e359131f262b3489599f49ba42e",
    "replication_results": "bd9975c0cf1f5940eec6f6ddc349925b987aaa832002a667da0f435c145d121b",
    "risk_refresh": "5a9edd44efe9362c150fed45fb03129019e5f9b202cc09344fb791ea2e995563",
    "round1": "3e8d216276911a93e786d486cfbf644d590664b5005016d6569ff277d5e001c0",
    "route_results": "cfdf99dd9f978efd42b12914e016f9c17291473033f2c00c403d34610b410a05",
    "route_support": "25e6d9adcf25659cf2bf1e9a79cb4c1f7def2898af826eece638f671087805b7",
    "sector_snapshot": "8de2dbe74cf752ef4d5a878a98dd53da56af2a19521a1bbacd9de04e97425b74",
    "sector_transition": "1ea0f6d178340330f986eaea277f3c02d5826630ae1cf1967ef5e3063fcd5177",
    "settlement_clock": "2b3599f15888cb76be8d215b488529c20a996ff85258e19d72f1eedd92cf83ca",
    "style_loadings": "a9edba5429e52b133452e81bf666e4b5feff378176be6a79cfe7c538bdb6c8d3",
    "yen_translation": "6f867ca59fd70610ba9fb09c02b55205b3f644b0655224b1b2df34fd1f78cb6d",
}


def checked_bytes(path, expected):
    value = path.read_bytes().replace(b"\r\n", b"\n")
    require(
        sha256(value).hexdigest() == expected,
        f"{path.name} changed. Build the first report from its original release.",
    )
    return value


def result(name):
    return json.loads(checked_bytes(base / "evidence" / (name + ".json"), PINNED[name]))


data = result("round1")


def draw(c, interest):
    ev = data["checks"]
    refs = {
        row["url"]
        for row in map(json.loads, (base / "evidence/references.jsonl").read_bytes().splitlines())
    }
    require(set(SOURCES.values()) <= refs, "Source missing from the round-one registry")
    mskeys = [
        ("美国", "US"),
        ("日本", "Japan"),
        ("欧洲", "Europe"),
        ("亚太除日本", "Asia_Pacific_ex_Japan"),
    ]
    c.setTitle("AI 股票量化研究 | 第一轮决策简报")
    c.setAuthor("AI Equity Trade")
    c.setSubject("个人现金账户、跨日持仓与无杠杆策略的研究提案")
    c.setCreator("AI Equity Trade · 研究项目")

    def setc(x):
        c.setFillColor(HexColor(x))

    def box(x, y, w, h, co):
        setc(co)
        c.rect(x, H - y - h, w, h, stroke=0, fill=1)

    def line(a, b, x, y, co=RULE, th=0.7, dash=0):
        c.saveState()
        c.setStrokeColor(HexColor(co))
        c.setLineWidth(th)
        if dash:
            c.setDash(dash, dash)
        c.line(a, H - b, x, H - y)
        c.restoreState()

    def dot(x, y, r, co):
        setc(co)
        c.circle(x, H - y, r, fill=1, stroke=0)

    def width(t, f, fs):
        return fm.stringWidth(str(t), f, fs)

    page = 0
    links = 0

    def text(x, y, t, size=11, f="R", col=INK, align="l", url="", maxw=None):
        nonlocal links
        assert t.strip()
        for glyph in t:
            assert fm.getFont(f).face.charToGlyph.get(ord(glyph), 0), (page, glyph, f, t)
        w = width(t, f, size)
        if maxw is not None and w > maxw + 0.1:
            raise ValueError(("line width", page, t, w, maxw))
        if align == "c":
            x -= w / 2
        if align == "r":
            x -= w
        if x < -0.05 or x + w > W + 0.1 or (x < L - 0.1 or x + w > R + 0.1) and y > 2:
            raise ValueError(("margin", page, x, x + w, t))
        setc(col)
        c.setFont(f, size)
        c.drawString(x, H - y, t)
        if url:
            c.linkURL(
                ref(url),
                (x - 1, H - y - size * 0.27, x + w + 1, H - y + size),
                relative=0,
                thickness=0,
            )
            links += 1
        return x + w

    def wrap(s, fs, face, mw):
        # Match signs, decimal points, grouped thousands and percentages before soft wrapping.
        raw = re.findall(r"[+−±-]?[0-9A-Za-z]+(?:[./,\-][0-9A-Za-z]+)*[%]?|.", s)
        chunks = []
        for t in raw:
            if chunks and (t in "，。；！）》？%、·”」）¹²：" or chunks[-1][-1] in "（「《“"):
                chunks[-1] += t
            else:
                chunks.append(t)
        # Do not split short expressions here. Single ideographs still have plenty of possible breaks.
        toks = []
        for part in chunks:
            if toks and part in ("万", "亿") and re.fullmatch(r"[+−-]?\d+(?:\.\d+)?", toks[-1]):
                toks[-1] += part
            else:
                toks.append(part)
        cost = [0.0]
        for t in toks:
            cost.append(cost[-1] + width(t, face, fs))
        # Penalise tiny last lines and prefer full clauses. Keep the minimum number of lines.
        best = {len(toks): (0, 0, [])}
        for i in range(len(toks) - 1, -1, -1):
            if toks[i] == " ":
                best[i] = best[i + 1]
                continue
            opt = []
            for j in range(i + 1, len(toks) + 1):
                used = cost[j] - cost[i]
                if used > mw + 0.01:
                    break
                if toks[j - 1] == " ":
                    continue
                if j not in best:
                    continue
                take = "".join(toks[i:j])
                n, more, path = best[j]
                slack = 1 - used / mw
                if not n:
                    value = 40 * max(0, slack - 0.60) ** 2
                else:
                    value = 7.5 * slack**2
                    if take[-1] in "。？！":
                        value -= 0.26
                    elif take[-1] in "，、":
                        value -= 0.11
                    if take[-1] in "的第和与再按从取占每及或约比":
                        value += 0.17
                    if (
                        toks[j]
                        in ["年", "月", "日", "倍", "次", "人", "份", "项", "股", "档", "个", "处"]
                        or toks[j] == " "
                        and j + 1 < len(toks)
                        and toks[j + 1]
                        in [
                            "年",
                            "月",
                            "日",
                            "倍",
                            "次",
                            "人",
                            "份",
                            "项",
                            "股",
                            "档",
                            "个",
                            "处",
                            "美",
                        ]
                    ):
                        value += 0.48
                opt.append((n + 1, value + more, [take] + path))
            if opt:
                best[i] = min(opt)
        return best[0][-1]

    def para(x, y, s, w=U, fs=11.2, lh=18.4, col=INK, f="R", end=None):
        lines = wrap(s, fs, f, w)
        for i, t in enumerate(lines):
            text(x, y + i * lh, t, fs, f, col, maxw=w + 0.1)
        last = y + (len(lines) - 1) * lh
        if end and last > end + 0.5:
            raise ValueError(("line count", page, last, end, lines))
        return last

    def titleline(y, key, caption, co=GREEN):
        text(L, y, key, 10, "K", co)
        text(L + 30, y, caption, 13.3, "B", INK, maxw=U - 30)

    def begin(tag, title, subtitle):
        nonlocal page
        page += 1
        c.bookmarkPage("page" + str(page))
        c.addOutlineEntry(title, "page" + str(page))
        box(0, 0, W, H, PAPER)
        for i in range(3):
            box(L + i * 5.2, 37 - i * 3.5, 3.8, 5 + i * 3.5, GREEN if i != 1 else CIN)
        text(L + 24, 41, "AI EQUITY TRADE", 9.4, "K", INK)
        text(L + 119, 41, "/   第一轮研究", 9.2, "B", SUB)
        text(L + 194, 41, "目录", 9.4, "B", GREEN)
        if page != 2:
            line(L + 194, 44, L + 213, 44, "#90B4A9", 0.55)
            c.linkRect("", "page2", (L + 186, H - 50, L + 229, H - 26), relative=0, thickness=0)
        text(R, 41, tag, 9.3, "B", GREEN, "r")
        line(L, 54, R, 54)
        text(L, 102, title, 24.3, "H", INK, maxw=U)
        para(L, 132, subtitle, fs=11.4, lh=18.5, col=SUB, end=151)

    def foot(links1, cap="", right=""):
        if cap:
            para(L, 746, cap, w=U, fs=8.6, lh=13, col=SUB, end=761)
        y = 781
        line(L, 768, R, 768)
        x = text(L, y, "资料", 8.4, "B", SUB) + 11
        for label, k in links1:
            b = text(x, y, label, 8.35, "R", GREEN, url=k)
            line(x, y + 2, b, y + 2, "#90B4A9", 0.5)
            x = b + 13
        line(L, 794, R, 794)
        text(L, 811, "2026.12.31    /    " + sha[:8], 8.4, "N", SUB)
        text(W / 2, 811, right or "研究提案   ·   未运行策略收益回测", 8.3, "R", SUB, "c")
        text(R, 811, f"{page:02d}   /   50", 8.6, "K", GREEN, "r")
        c.showPage()

    def labelrow(y, lab, s, sub=None, space=122, stop=None):
        text(L, y, lab, 11.4, "B", INK, maxw=space - 8)
        a = para(L + space, y, s, w=U - space, fs=10.95, lh=17.1, col=INK, end=stop)
        if sub:
            a = para(L + space, a + 18.5, sub, w=U - space, fs=9.7, lh=15.8, col=SUB, end=stop)
        return a

    def capnote(y, title, content, h=82, warn=False):
        box(L, y, U, h, PALE if warn else LIGHT)
        box(L, y, 3, h, CIN if warn else GREEN)
        text(L + 15, y + 22, title, 11.6, "B", CIN if warn else GREEN, maxw=U - 30)
        para(L + 15, y + 43, content, w=U - 31, fs=10.55, lh=16.95, col=INK, end=y + h - 10)

    def table(y, cols, keys, rows, step=31, highlight=-1, split=0, fs=11.1):
        # left aligned first column, numeric values right
        box(L, y - 16, U, 23, LIGHT)
        for j, (k, x) in enumerate(zip(keys, cols)):
            text(x, y, k, 9.8, "B", GREEN, "l" if j <= split else "r")
        for i, row in enumerate(rows):
            yi = y + (i + 1) * step
            for j, (v, x) in enumerate(zip(row, cols)):
                text(
                    x,
                    yi,
                    v,
                    fs,
                    "B" if j <= split or j == highlight else "R",
                    GREEN if j == highlight else INK,
                    "l" if j <= split else "r",
                )
            line(L, yi + 10, R, yi + 10)

    def rownum(y, num, title, body, stop, wide=30):
        text(L, y, num, 10, "K", GREEN)
        text(L + wide, y, title, 12.2, "B", INK, maxw=U - wide)
        return para(L + wide, y + 21, body, w=U - wide, fs=10.9, lh=17.5, col=SUB, end=stop)

    def page_01():
        """先验证能否执行，再评估超额收益"""
        begin(
            "方向选择",
            "先验证能否执行，再评估超额收益",
            "用三种本金、同一组可观察信息，判断个人投资者值得为选股和择时多付多少成本。日频指每天最多做一次常规决策，持仓可以跨周、跨月。",
        )
        box(L, 179, U, 129, PINE)
        text(L + 18, 207, "第一轮建议", 10.7, "B", GOLD)
        text(L + 18, 241, "先检验宽基 ETF 择时，再检验个股动量", 18.4, "H", WHITE, maxw=U - 36)
        para(
            L + 18,
            269,
            "两条路线都先用美股现金账户，不加杠杆。日本用于检验换一个市场后假设是否成立。只有数据、费用和风险证据都过关，才讨论模拟交易。",
            w=U - 36,
            fs=10.8,
            lh=17.9,
            col="#E1F2EC",
            end=291,
        )
        titleline(347, "01", "三种本金各回答一个问题")
        labelrow(
            377,
            "1,000 美元",
            "整股能否表达风险目标？先对比宽基 ETF 的单位价格、费用和碎股限制，避免在买不起的股票上报告收益。",
            space=105,
            stop=401,
        )
        line(L, 411, R, 411)
        labelrow(
            436,
            "10,000 美元",
            "择时能否优于持股比例相近的固定配置？同时报告买入持有，拆开择时能力和降低市场敞口的效果。",
            space=105,
            stop=459,
        )
        line(L, 469, R, 469)
        labelrow(
            494,
            "100,000 美元",
            "选股能否在扣除换手、数据费和集中风险后，仍优于可买的指数或动量基金？策略与基准使用同一账户限制。",
            space=105,
            stop=519,
        )
        line(L, 529, R, 529)
        titleline(560, "02", "年化 50% 和 100% 意味着什么")
        para(
            L,
            586,
            "十年后，资金分别要变成约 57.7 倍和 1,024 倍。若其中两年各跌 30%，另外八年每年须分别赚约 81.5% 和 160.0%。",
            fs=11.2,
            lh=18.5,
            end=606,
        )
        para(
            L,
            634,
            "作为数量级参照，Jordà 等汇总 16 国非等长历史样本，1870 至 2015 年股票名义几何均值为 8.55%。币种和投资条件有差异，无法直接用作本项目的美元基准。",
            fs=10.8,
            lh=17.4,
            col=SUB,
            end=655,
        )
        box(L, 676, U, 46, LIGHT)
        text(L + 14, 704, "保留挑战目标，暂不给收益承诺，也不按目标反复调参。", 12.15, "B", GREEN)
        foot(
            [
                ("项目与复核步骤", "!README.md"),
                ("Jordà 等，表 3", "jorda2"),
                ("复利算术", "!audit/design.py"),
                ("完整结果", "!RESULTS.md"),
            ],
            "本轮用公开文件、交易日历和人造情景检验研究方法。策略收益回测 0 项，终检 0 次，采购与实盘交易均为 0。",
        )

    def page_02():
        """这份研究可以怎样读"""
        begin(
            "目录  /  按问题查阅",
            "这份研究可以怎样读",
            "只想讨论总体方案，先读下方四页。需要追查数字时，点页码或标题跳转。每页左上角的目录可以返回这里，页脚列出依据。",
        )

        def jump(x0, y0, x1, y1, p):
            c.linkRect("", "page" + str(p), (x0, H - y1, x1, H - y0), relative=0, thickness=0)

        for i, (no, txt) in enumerate(
            [
                (9, "比较哪两条规则"),
                (13, "多久检查一次"),
                (23, "小账户能买几只"),
                (50, "何时继续或停止"),
            ]
        ):
            bw = (U - 21) / 4
            x = L + i * (bw + 7)
            box(x, 172, bw, 72, PINE if i == 0 else LIGHT)
            text(x + 10, 199, f"{no:02d}", 16, "K", GOLD if i == 0 else GREEN)
            text(x + 10, 226, txt, 10.6, "B", WHITE if i == 0 else INK, maxw=bw - 16)
            jump(x, 172, x + bw, 244, no)
        coll = [
            [
                (1, "方向和三档本金"),
                (3, "十年年化 50% 有多罕见"),
                (4, "幸存者和失去记录的基金"),
                (5, "亏损后的回本幅度"),
                (6, "四地市场的回撤与恢复"),
                (7, "危机月份的四地表现"),
                (8, "日本股票与日元的影响"),
                (9, "宽基择时与个股选股"),
                (10, "多空动量与仅买赢家"),
                (11, "领先市场与风险敞口"),
                (12, "价值和动量会一起跌吗"),
                (13, "信号、检查和交易日"),
                (14, "相同信号，改变观察日"),
                (15, "每天更新风险预测"),
                (16, "卖出后的交收时钟"),
                (17, "可买余额与账面权益"),
                (18, "现金利息和短债"),
                (19, "单笔分红能买一股吗"),
                (20, "趋势产品状态与换手"),
                (21, "十年运行费用的门槛"),
                (22, "一千美元与整股约束"),
                (23, "历史股价和三十个仓位"),
                (24, "共用余款与单股上限"),
                (25, "碎股、零股和交易限制"),
                (26, "十万本金和小单竞价量"),
            ],
            [
                (27, "行业基金里的集中风险"),
                (28, "行业变更和实物分派"),
                (29, "开盘成交与竞价限制"),
                (30, "重新报价与现金缺口"),
                (31, "数据时点和证券代码"),
                (32, "修订与撤回如何处理"),
                (33, "单价和连续股价"),
                (34, "退市、并购和对价"),
                (35, "高管买入申报"),
                (36, "毛利率与申报覆盖"),
                (37, "月末标签与年初资产"),
                (38, "八个市场的交易时钟"),
                (39, "东京每手股数和合股"),
                (40, "澳洲建仓最低金额"),
                (41, "欧洲名册中的交易场所"),
                (42, "计价货币与交易税"),
                (43, "两只动量基金的持仓"),
                (44, "观察间隔与实际换手"),
                (45, "AI 阅读公告实验"),
                (46, "两个财报季的复核"),
                (47, "减少 AI 请求的代价"),
                (48, "每股收益版本和重列"),
                (49, "运气与多重检验"),
                (50, "验证期和停止条件"),
            ],
        ]
        for j, items in enumerate(coll):
            x = L + j * (U + 24) / 2
            w = (U - 24) / 2
            for i, (no, what) in enumerate(items):
                y = 277 + i * 17.96
                text(x, y, f"{no:02d}", 9.65, "K", GREEN)
                text(
                    x + 27,
                    y,
                    what,
                    10.5,
                    "B" if no in (1, 9, 13, 23, 27, 38, 43, 50) else "R",
                    INK,
                    maxw=w - 27,
                )
                line(x, y + 8, x + w, y + 8, RULE, 0.4)
                jump(x, y - 12, x + w, y + 5.9, no)
        assert sorted(p for group in coll for p, _ in group) == [1] + list(range(3, 51))
        foot(
            [
                ("项目首页", "!README.md"),
                ("文献与方案", "!RESEARCH.md"),
                ("实验与结果", "!RESULTS.md"),
                ("取得数据", "!DATA.md"),
                ("待讨论规则", "!spec/round2.json"),
            ],
            "阅读顺序不代表预设结论。公开市场、基金披露、合成实验和个人账户的假设测算分开列示。",
        )

    def page_03():
        """单年赚五成和十年年化五成有多远"""
        begin(
            "挑战目标  /  公开基金的实际披露",
            "单年赚五成和十年年化五成有多远",
            "从美国证监会的两个年度档案抽取基金税前总回报。每个系列固定一个份额类别。包括行业、债券、境外与杠杆产品，无法代表美股无杠杆策略。",
        )
        rr = result("fund_horizons")["checks"]
        cohorts = rr["archives_by_filing_year"]
        series = cohorts["2021"]["all"]["common_class"]
        assert all(i["n"] == 4465 for i in series.values())
        titleline(190, "01", "同一批 4,465 个系列，达到年化 50% 的有多少")
        for i, (k, t) in enumerate([("1", "过去一年"), ("5", "过去五年"), ("10", "过去十年")]):
            x = L + i * U / 3
            n = series[k]["at_least_50pct"]
            assert n == [149, 1, 1][i]
            box(x, 208, U / 3 - 1 if i != 2 else U / 3, 88, PINE if i else LIGHT)
            text(x + 14, 232, t, 10.5, "B", WHITE if i else GREEN)
            g = text(x + 14, 279, str(n), 32, "G", WHITE if i else GREEN)
            text(g + 6, 279, "个", 11.4, "B", GOLD if i else GREEN)
        para(
            L,
            320,
            "按同时有三档数据的同一份额比较。区间均在 2020 年末结束。五年和十年达到门槛的都是 TQQQ。不能推断当年 149 个赢家今后能有多少持续获胜。",
            fs=10.4,
            lh=16.5,
            col=SUB,
            end=341,
        )
        titleline(377, "02", "放宽条件，只要求披露十年回报")
        rows = []
        for y in ["2011", "2021"]:
            z = cohorts[y]["all"]["available"]["10"]
            rows.append(
                [str(int(y) - 10) + " 至 " + str(int(y) - 1), format(z["n"], ",")]
                + [f"{100 * float(z[x]):.2f}%" for x in ("median", "p99", "max")]
            )
        table(
            413,
            [L + 8, L + 183, L + 294, L + 394, R - 9],
            ["十年区间", "系列数", "中位数", "99 分位", "最高"],
            rows,
            step=31,
            highlight=4,
        )
        para(
            L,
            509,
            "前一个十年的前三名集中于黄金和俄罗斯。后一个十年的前三名都以纳斯达克 100 为基准，追求单日费前 3 倍、2 倍、2 倍回报。历史赢家面临的风险高度集中。",
            fs=10.9,
            lh=17.7,
            end=532,
        )
        para(
            L,
            565,
            "TQQQ 的原表确认十年年化 50.42%，最差季度为 −47.81%。季度损失不能替代最大回撤，说明书也明确警示单日可能损失全部本金。",
            fs=10.9,
            lh=17.7,
            end=588,
        )
        capnote(
            620,
            "如果只读机器标签，会出现一个五年年化 727% 的产品",
            "同一份额的招募书原表写的是 7.27%。另有四个标普 500 对照值实际贴在其他指数或份额行上。核对了 28 处极值、门槛附近和普通样本。只有回到原表才能分辨这些问题。",
            100,
            True,
        )
        foot(
            [
                ("两期原始档案", "rr_page"),
                ("TQQQ 说明书", "rrultra"),
                ("两倍策略", "rrgugg"),
                ("IMOM 原表", "rrimom"),
                ("对应标签", "rrimomxml"),
                ("逐项复核", "!evidence/fund_horizons.json"),
            ],
            "已关闭或合并的基金可能缺失，个别系列可继承历史。样本不能给出个人投资者达到目标的概率，也不能据此推算未来回报。",
        )

    def page_04():
        """十年后，能追到多少原来的份额"""
        begin(
            "挑战目标  /  幸存者偏差",
            "十年后，能追到多少原来的份额",
            "2011 年有 4,556 个系列披露了上年的回报。每个系列固定一个份额类别，再查 2021 年档案中同一注册人、系列和份额的十年回报。",
        )
        r1 = result("fund_continuity")["2010_one_to_2020_ten"]
        r2 = result("continuity_register")
        rem = r1["start"]
        levels = [rem]
        for g in [
            ("series_absent",),
            ("class_absent", "registrant_mismatch"),
            ("no_eligible_scn",),
            ("no_dated_one_year",),
            ("no_ten_in_first_dated",),
        ]:
            rem -= sum(r1["status"].get(v, 0) for v in g)
            levels.append(rem)
        assert (
            levels == [4556, 2823, 2755, 2541, 1961, 1959]
            and r1["bounds"]["50pct"]["known_hits"] == 0
        )
        titleline(190, "01", "每一步保留下来的原份额数")
        text(R, 190, "2011 年档案追至 2021 年档案", 9.6, "B", SUB, "r")
        for idx, (val, lab) in enumerate(
            zip(
                levels,
                [
                    "披露一年回报",
                    "原系列仍在",
                    "原注册人和份额都在",
                    "符合报送条件",
                    "有指定年份回报",
                    "同时披露十年回报",
                ],
            )
        ):
            y = 224 + idx * 32
            xx = L + 124
            ww = U - 180
            shade = GREEN if idx == 5 else "#729B91"
            text(L, y, lab, 10.48, "B" if idx in [0, 5] else "R", GREEN if idx == 5 else INK)
            box(xx, y - 10, ww, 10, GREY)
            box(xx, y - 10, ww * val / levels[0], 10, shade)
            text(R - 2, y, f"{val:,}", 11.1, "K", GREEN if idx == 5 else INK, "r")
        para(
            L,
            419,
            "仅 43.00% 可匹配。这 1,959 个份额的十年年化回报均未达到 50%。TQQQ 虽在早期名册里，却没有合格的 2010 年全年回报，未进入起点样本。",
            fs=10.95,
            lh=17.6,
            end=442,
        )
        line(L, 459, R, 459)
        titleline(489, "02", "用另一份 SEC 名册复核缺失和错配")
        assert (
            r2["earlier"]["membership"]["series_2021"]["all_three"]
            - r2["earlier_by_rr_status"]["matched"]["membership"]["series_2021"]["all_three"]
            == 988
        )
        assert r2["earlier_ticker_to_last"]["linkage"]["one_wrong"] == 117
        labelrow(
            524,
            "988 / 2,597",
            "未找到十年回报的份额中，有 988 个仍能在 2021 年 7 月名册中找到原注册人、系列和份额。两套资料的范围和日期不同。",
            space=97,
            stop=552,
        )
        line(L, 560, R, 560)
        labelrow(
            587,
            "117 / 1,982",
            "1,982 个早期代码在 2021 年名册中只有一个匹配。其中 117 个对应的身份不同，有些可能涉及承接或换类。",
            space=97,
            stop=613,
        )
        capnote(
            640,
            "为什么不能把达标个数换算成成功概率",
            "只看期末仍有报告的产品，容易遗漏关闭或合并的基金。目录中仍有记录，也不保证产品还在运作。要先查清缺失、清算与份额转换，才谈得上从起点评价业绩。",
            87,
            True,
        )
        foot(
            [
                ("SEC 字段说明", "rr_guide"),
                ("2021 年名册", "@series_2021"),
                ("入选条件", "!spec/fund_continuity.json"),
                ("双向核对", "!evidence/fund_continuity.json"),
                ("目录交叉验证", "!evidence/continuity_register.json"),
            ],
            "基金种类与费用不同。这个起点资料在后续申报时才可用，不能提前用于 2011 年初选股。",
        )

    def page_05():
        """涨了 56.57%，为什么还亏 63.62%"""
        begin(
            "风险与恢复  /  已公布的基金回报",
            "涨了 56.57%，为什么还亏 63.62%",
            "以 2000 年 9 月底为 100，按 SPY 和 QQQ 财务摘要逐年连乘。只看三个 9 月财年末，无法反映年内最深的跌幅。",
        )
        titleline(190, "01", "同样从 100 出发，收复损失的难度不同")
        for j, (name, co) in enumerate([("SPY", GREEN), ("QQQ", CIN)]):
            x = R - 118 + 63 * j
            box(x, 182, 8, 8, co)
            text(x + 13, 190, name, 10.05, "K", co)
        x0 = L + 90
        x1 = R - 58
        for val in (0, 25, 50, 75, 100):
            x = x0 + (x1 - x0) * val / 100
            text(x, 220, str(val), 8.35, "N", SUB, "c")
            line(x, 227, x, 402, RULE, 0.7, 2 if val in (25, 50, 75) else 0)
        levels = {"SPY": 100.0, "QQQ": 100.0}
        for y, year in enumerate((2000, 2001, 2002, 2003)):
            cy = 247 + 45 * y
            text(L, cy + 4, str(year) + " 年 9 月", 10.7, "B", INK)
            for j, (name, co) in enumerate([("SPY", GREEN), ("QQQ", CIN)]):
                if y > 0:
                    levels[name] *= (
                        1
                        + ev["published_benchmarks"][name]["annual_financial_highlights_bp"][
                            str(year)
                        ]
                        / 10000
                    )
                y1 = cy - 7 + 14 * j
                x2 = x0 + (x1 - x0) * levels[name] / 100
                box(x0, y1 - 4, x2 - x0, 8, co)
                text(x2 + 6, y1 + 3.1, f"{levels[name]:.2f}", 9.2, "K", co)
        para(
            L,
            429,
            "QQQ 先跌 67.32%，次年再跌 28.89%。此时只剩约 23.24，要涨约 330.32% 才能回到 100。第三年涨幅虽超过 50%，期末仍只有 36.38。",
            fs=10.95,
            lh=17.6,
            end=448,
        )
        line(L, 469, R, 469)
        titleline(500, "02", "同一只基金，十年结果也会受起点影响")
        labelrow(
            530,
            "截至 2010 年 9 月",
            "SPY 年报公布的十年累计为 −4.79%，年化 −0.49%。",
            space=128,
            stop=532,
        )
        labelrow(
            563,
            "截至 2011 年 9 月",
            "十年累计为 +30.99%，年化 +2.74%。两段共用九年。",
            space=128,
            stop=565,
        )
        para(
            L,
            599,
            "将十年区间后移一年，只换掉了一个年度回报。选择有利的起点就能改变结果的符号。验证要按事先确定的年份报告，保留期末仍未恢复的损失。",
            fs=10.8,
            lh=17.4,
            col=SUB,
            end=619,
        )
        capnote(
            646,
            "原报的局部证据能用，完整业绩仍有矛盾",
            "两只基金共 28 组比较，12 组在舍入范围内无法对齐。QQQ 同年两栏就有 9 个基点的分歧。六个长区间的自行拼接全部暂缓，未用作可交易基准。",
            79,
            True,
        )
        foot(
            [
                ("SPY 早期年报", "@spy_annual_2003"),
                ("QQQ 早期年报", "@qqq_annual_2005"),
                ("SPY 2010", "@spy_annual_2010"),
                ("SPY 2011", "@spy_annual_2011A"),
                ("核查程序", "!audit/benchmark_reports.py"),
            ],
            "只比较固定区间开头的年度财务摘要与 SPY 分别刊出的十年数字。未用日线、竞价或个人分红到账假设，不能当作交易结果。",
        )

    def page_06():
        """按月决策，为什么仍要每天看风险"""
        begin(
            "风险尺度  /  四个市场",
            "按月决策，为什么仍要每天看风险",
            "用 Kenneth French 研究库发表的美元市场回报比较同一段历史。四个地区在 1991 至 2011 年间，有 39 个月同时低于各自峰值至少两成。",
        )
        mh = result("market_horizons")
        titleline(190, "01", "只看年末，最深跌幅会少看多少")
        for j, (name, co) in enumerate([("年末", GREEN), ("月末", CIN)]):
            x = R - 111 + 60 * j
            box(x, 182, 8, 8, co)
            text(x + 13, 190, name, 10.05, "B", co)
        x0 = L + 90
        x1 = R - 47
        for val in (0, 15, 30, 45, 60):
            x = x0 + (x1 - x0) * val / 62
            text(x, 218, str(val) + "%", 8.4, "N", SUB, "c")
            line(x, 226, x, 402, RULE, 0.7, 2 if val else 0)
        for i, (k, name) in enumerate(
            [
                ("US", "美国"),
                ("Japan", "日本"),
                ("Europe", "欧洲"),
                ("Asia_Pacific_ex_Japan", "亚太除日本"),
            ]
        ):
            y = 246 + 44.5 * i
            text(L, y + 3, name, 10.7, "B", INK)
            for j, (step, co) in enumerate([("december", GREEN), ("monthly", CIN)]):
                loss = mh["common"][k]["nominal"][step]["deepest"]["loss_pct"]
                x = x0 + (x1 - x0) * loss / 62
                yy = y - 6.7 + j * 13.4
                box(x0, yy - 3.8, x - x0, 7.6, co)
                text(x + 6, yy + 3, f"{loss:.2f}%", 9.12, "K", co)
        para(
            L,
            423,
            "同一条美国市场序列，按月看见的最大回撤深了 12.22 个百分点。月末本身也会漏掉月内低点。交易可以不频繁，仍要逐日核算净值和持有风险。",
            fs=10.95,
            lh=17.6,
            end=443,
        )
        line(L, 464, R, 464)
        titleline(493, "02", "美元账户赚钱，购买力仍可能下降")
        para(
            L,
            519,
            "美国 1926 年 7 月至 2011 年 12 月，共 907 段滚动十年。50 段美元金额减少，134 段购买力下降。两者方向相反的有 122 段。",
            fs=10.95,
            lh=17.6,
            end=538,
        )
        for j, (num, lab, co) in enumerate(
            [("103", "账面增加，购买力下降", CIN), ("19", "账面减少，购买力增加", GREEN)]
        ):
            x = L + j * (U + 10) / 2
            box(x, 556, (U - 10) / 2, 56, PALE if j == 0 else LIGHT)
            text(x + 14, 591, num, 20.0, "K", co)
            text(x + 66, 588, lab, 10.65, "B", INK)
        capnote(
            632,
            "恢复时间也要分别报告",
            "按美国消费篮子衡量，日本市场从 1994 年 6 月高点到 2011 年 12 月仍未回本，历时至少 210 个月。这是等待时间的下限，无法据此认定永久亏损。",
            96,
        )
        foot(
            [
                ("美国市场定义", "ffMdef"),
                ("其他地区定义", "ffIntl3"),
                ("美国 CPI", "cpifrednotes"),
                ("事前范围", "!spec/market_horizons.json"),
                ("完整结果", "!evidence/market_horizons.json"),
            ],
            "购买力以美国 CPI-U 衡量。滚动区间高度重叠。美国长样本只有八个完整不重叠十年，共同区间只有两个。这些是市场统计，无法估计个人成功率。",
        )

    def page_07():
        """美股急跌，其他市场能保护本金吗"""
        begin(
            "历史风险  /  四地同月",
            "美股急跌，其他市场能保护本金吗",
            "统一使用 1991 至 2011 年的美元市场研究组合。先比较同一段 252 个月的风险，再看美国股市表现最差的 13 个月。",
        )
        titleline(190, "01", "考虑收益的时间关联，领先顺序可能改变")
        ms = result("market_score")
        mrows = []
        for label, k in mskeys:
            v = ms["windows"]["common"][k]
            mrows.append(
                [
                    label,
                    f"{v['compound_annual_pct']:.2f}%",
                    f"{v['annualized_market_vol_pct']:.2f}%",
                    f"−{v['monthly_peak_to_trough']['loss_pct']:.2f}%",
                    f"{v['sharpe']:.3f}".replace("-", "−"),
                    f"{v['serial_sensitivity']:.3f}".replace("-", "−"),
                ]
            )
        table(
            227,
            [L + 8, L + 148, L + 227, L + 309, L + 392, R - 8],
            ["地区", "复合年化", "年化波动", "月末回撤", "夏普比率", "考虑自相关"],
            mrows,
            25,
            3,
        )
        para(
            L,
            360,
            "两种夏普比率都扣除同月短票收益。考虑月度自相关后，美国与亚太除日本的次序互换。差距很小，不足以据此挑选市场。",
            fs=10.6,
            lh=17,
            end=398,
        )
        titleline(427, "02", "美国最差的 13 个月，12 个月四地全跌")
        qmonths = ms["us_lowest_13"]["negative_markets_per_month"]
        assert (
            len(qmonths) == 13
            and qmonths["200811"] == 3
            and sum(q == 4 for q in qmonths.values()) == 12
        )
        assert ms["us_lowest_13"]["on_these_months"]["Japan"]["negative"] == 12
        mchartx = L + 72
        mbar = (U - 72) / 13
        for i, (region, k) in enumerate(mskeys):
            y = 467 + i * 28
            text(L, y + 16, region, 10, "B", INK)
            for j, d in enumerate(sorted(qmonths)):
                x = mchartx + mbar * j
                positive = d == "200811" and k == "Japan"
                if not i:
                    text(x + mbar / 2, 458, d[2:4] + "/" + d[4:], 8.4, "N", SUB, "c")
                box(x + 1, y, mbar - 2, 25, GREEN if positive else PALE)
                text(
                    x + mbar / 2,
                    y + 17,
                    "+" if positive else "−",
                    12,
                    "B",
                    WHITE if positive else CIN,
                    "c",
                )
        para(
            L,
            600,
            "横轴为年 / 月。唯一的加号出现在 2008 年 11 月，日本市场以美元计上涨 0.08%。",
            fs=10.4,
            lh=17,
            end=612,
        )
        capnote(
            625,
            "海外市场可以用来检验方法能否迁移",
            "这些月份是事后按美国市场跌幅选出的，同一场危机可能占多个月。无法据此预测下一次危机，也不能排除其他月份的分散收益。",
            95,
            True,
        )
        foot(
            [
                ("计算规则", "!spec/market_score.json"),
                ("逐项结果", "!evidence/market_score.json"),
                ("夏普比率", "mxcfalo"),
                ("尾部损失", "mxes2"),
            ],
            "月末回撤只比较月末高点和此后月末低点。观察窗口相同，各地的收盘日与时刻仍有差别。数值为公开市场组合，未扣交易费用。",
        )

    def page_08():
        """微涨的那个月，日本股票在涨吗"""
        begin(
            "历史风险  /  日元换算",
            "微涨的那个月，日本股票在涨吗",
            "2008 年 11 月，美国股市重挫，日本组合按美元计上涨 0.08%。保留同一批股票与同一个月，只改变计价单位。",
        )
        titleline(190, "01", "汇率足以改变盈亏方向")
        fy = result("yen_translation")["clocks"]
        for i, (k, label) in enumerate(
            [("yen", "折算为日元"), ("currency", "日元兑美元"), ("usd", "美元原报")]
        ):
            x = L + ((U + 21) / 3) * i
            v = fy["fed"]["windows"]["common"]["november_2008_pct"][k]
            box(x, 213, (U - 42) / 3, 91, LIGHT if i != 2 else PINE)
            text(
                x + 12,
                238,
                label + "   " + f"{v:+.2f}%".replace("-", "−"),
                10.3,
                "B",
                GREEN if i != 2 else GOLD,
            )
            text(
                x + 12,
                284,
                f"{1 + v / 100:.6f}",
                20,
                "G",
                CIN if not i else GREEN if i == 1 else WHITE,
            )
            if i != 2:
                text(x + ((U - 42) / 3) + 10.5, 281, ["×", "="][i], 14, "B", SUB, "c")
        para(
            L,
            332,
            "按未取整收益加 1，得到增长倍数。日元相对美元升值，抵消了折成日元后组合的跌幅。换用欧洲央行的交叉汇率，组合当月仍跌 2.50%。",
            fs=10.6,
            lh=17,
            end=370,
        )
        titleline(397, "02", "两个时期的日元表现差别也很大")
        yr = []
        for k, label in [
            ("early", "1991 至 1999 年"),
            ("later", "2000 至 2011 年"),
            ("common", "全期"),
        ]:
            v = fy["fed"]["windows"][k]
            yr.append(
                [label]
                + [
                    f"{v[t]['cagr_pct']:+.2f}%".replace("-", "−")
                    for t in ("published_usd", "translated_jpy", "currency_usd_per_yen")
                ]
                + [str(v["usd_to_yen"]["sign_changed"]) + " / " + str(v["usd_to_yen"]["months"])]
            )
        table(
            432,
            [L + 8, L + 193, L + 287, L + 380, R - 8],
            ["期间", "原报美元年化", "换算日元年化", "日元升值年率", "月涨跌换向"],
            yr,
            27,
            2,
        )
        para(
            L,
            548,
            "纽约汇率改用每月倒数第二次有效报价，日元换算年化从 −2.57% 变为 −2.50%，但有 15 个月换了正负号。两种取价下，美元美股最差的 13 个月里，折算日元的日本组合全跌。",
            fs=10.6,
            lh=17,
            end=596,
        )
        capnote(
            617,
            "以美元账户的实际净值作为比较终点",
            "同时保留本币和换汇两笔记录。参考汇率与东京收盘时刻不同，以上只是计价敏感性，无法还原当地原始收益或推算外汇对冲效果。",
            99,
            True,
        )
        foot(
            [
                ("市场说明", "jxfrench"),
                ("美联储日值", "jxnyfred"),
                ("欧洲央行", "jxeu"),
                ("资料口径", "!spec/yen_translation.json"),
                ("复算", "!evidence/yen_translation.json"),
            ],
            "公开市场组合含分红。日元兑美元仅表示价格变化，未计利息。主要参考汇率取每个月内最后一个可用纽约中午报价，由本研究换算。",
        )

    def page_09():
        """择时与选股，要分别证明什么"""
        begin(
            "两条优先假设",
            "择时与选股，要分别证明什么",
            "主规则先写下来，再检验成本和风险。两条路线都可能受趋势影响，组合起来未必能降低风险。",
        )

        def concept(y, tag, t, amount):
            box(L, y - 23, 28, 29, PINE)
            text(L + 14, y - 3, tag, 11.8, "K", WHITE, "c")
            text(L + 39, y - 2, t, 15, "H", INK)
            text(R, y - 2, amount, 10.4, "B", GREEN, "r")

        concept(200, "A", "SPY 与现金之间切换", "主要账户    10,000 美元")
        labelrow(
            232,
            "规则",
            "每月末收盘资料齐备后，用含分红的 SPY 指数与含当月的十个月末均值比较。高于均值持有，低于均值转现金，相等时维持。",
            space=78,
            stop=269,
        )
        labelrow(
            284,
            "对照",
            "主对照采用开发期月末目标为持股的比例，冻结为股票权重。另用开发期波动率比确定相近风险的固定权重，再比 SPY、QQQ 买入持有和现金。",
            space=78,
            stop=319,
        )
        labelrow(
            337,
            "否决条件",
            "若回撤变小只因股票持得少，且净增长不及相似敞口的固定组合，不认定有择时优势。特别检查震荡反复交易和卖出后快速反弹。",
            space=78,
            stop=372,
        )
        line(L, 381, R, 381)
        concept(425, "B", "只买流动性好的中期赢家", "主要账户    100,000 美元")
        labelrow(
            457,
            "规则",
            "每月从当时合格的普通股中按成交额选至多 500 只，按过去 12 个月中剔除最近 1 个月的总回报排序。首次选前 30 名。之后保留仍在前 45 名者，按名次补足。",
            space=78,
            stop=493,
        )
        labelrow(
            519,
            "约束",
            "上市历史至少 13 个完整交易月，价格至少 5 美元，近 60 日成交额中位数至少 2,000 万美元。成员变化时重算等额目标，买不起留现金。",
            space=78,
            stop=555,
        )
        labelrow(
            577,
            "对照",
            "主比较为同账户 SPY 买入持有。另比同一股票池等权、不设保留区和可买到的动量基金 MTUM。核查行业、因子与少数赢家的贡献。",
            space=78,
            stop=613,
        )
        capnote(
            637,
            "同一套执行约束",
            "收盘信息不能按该次收盘价成交。只用已结算现金和已知价格确定数量，最早在下一合格时段成交。缺竞价、成交量或停牌证据时，保留未成交和延迟情景。",
            84,
        )
        foot(
            [
                ("Faber 均线", "faber2007"),
                ("Jegadeesh & Titman 1993", "jt93w"),
                ("French 动量定义", "ff_mom"),
                ("方案全文", "!RESEARCH.md"),
            ],
            "论文中的同收盘成交、期货多空或机构执行结果不能照搬。主比较之外的参数变化事先登记，只用于检验稳健性。",
        )

    def page_10():
        """只买赢家，能拿到多空动量的收益吗"""
        begin(
            "动量证据  /  四地公开组合",
            "只买赢家，能拿到多空动量的收益吗",
            "2000 至 2011 年的公开研究组合里，多空因子和大盘赢家相对市场的表现相差很大。下图使用已发布的月度分组，未模拟个人选股。",
        )
        titleline(187, "01", "月度收益差的算术均值，单位为基点")
        box(L, 206, 10, 9, PINE)
        text(L + 16, 214, "多空动量因子", 10.1, "B", INK)
        box(L + 133, 206, 10, 9, "#BA6141")
        text(L + 149, 214, "大盘赢家减市场", 10.1, "B", INK)
        text(R, 214, "100 个基点等于 1 个百分点", 9.5, "R", SUB, "r")
        fourareas = ev["published_momentum"]["regions"]
        zero = L + 180
        scale = (U - 234) / 80
        for value in (-20, 0, 20, 40, 60, 80):
            x = zero + value * scale
            line(x, 238, x, 446, RULE if value else SUB, 0.62 if value else 0.95)
            text(x, 461, str(value).replace("-", "−"), 9, "N", SUB, "c")
        for i, (k, name) in enumerate(
            [
                ("US", "美国"),
                ("Japan", "日本"),
                ("Europe", "欧洲"),
                ("Asia_Pacific_ex_Japan", "亚太除日本"),
            ]
        ):
            r = fourareas[k]
            assert r["full"]["months"] == 144 and r["within_rounding"]
            vals = r["full"]["avg_monthly_difference_bp"]
            cy = 261 + i * 53
            text(L, cy + 4, name, 11.1, "B", INK, maxw=84)
            for y, label, col in [(cy - 14, "posted", PINE), (cy + 2, "BW-M", "#BA6141")]:
                v = vals[label]
                w = abs(v) * scale
                box(zero if v >= 0 else zero - w, y, w, 11, col)
                text(
                    zero + v * scale + (5 if v >= 0 else -5),
                    y + 9,
                    f"{v:.1f}".replace("-", "−"),
                    9.6,
                    "B",
                    col,
                    "l" if v >= 0 else "r",
                )
        para(
            L,
            492,
            "每个地区 144 个月。多空用大小盘赢家的平均收益减去大小盘输家的平均收益。实际只买大盘赢家，既没有做空贡献，规模暴露也不同。",
            fs=10.6,
            lh=16.8,
            col=SUB,
            end=512,
        )
        line(L, 531, R, 531)
        titleline(559, "02", "以美国为例，换一个对照就会改变判断")
        para(
            L,
            586,
            "大盘赢家月均比市场高约 7.5 个基点，却比大盘中间组低约 9.3 个基点。前一个差值的月均标准误为 17.4 个基点。逐一删去任意一年，余下均值介于 −0.5 到 17.1 个基点。",
            fs=10.9,
            lh=17.4,
            end=622,
        )
        capnote(
            650,
            "2009 年 4 月的强反弹",
            "当月美国多空因子为 −34.36 个百分点，大盘赢家落后市场 7.76 个百分点。大部分多空损失来自此前的输家大幅跑赢市场。两项差额都不能当作账户回撤。",
            79,
            True,
        )
        foot(
            [
                ("美国定义", "ff_mom"),
                ("海外分组", "sixdev"),
                ("事前范围", "!spec/factor_audit.json"),
                ("计算方法", "!audit/factor_audit.py"),
                ("完整结果", "!RESULTS.md"),
            ],
            "资料来自 Kenneth French 数据库。使用美元计量，未扣交易摩擦。地区断点和市场不同，历史数据会修订。未按本图选择最优市场。",
        )

    def page_11():
        """领先市场，能说明选股能力吗"""
        begin(
            "动量证据  /  收益归因",
            "领先市场，能说明选股能力吗",
            "2000 至 2011 年，美国公开的大盘赢家组合比市场每月多约 7.5 个基点。对同一组回报换几种风险对照，看看还有多少无法解释。",
        )
        titleline(190, "01", "美国的领先在校正风格后消失")
        ld = result("style_loadings")["regions"]

        def m_signed(val):
            return f"{val:+.2f}".replace("-", "−")

        ldrows = []
        for nm, k in mskeys:
            t = ld[k]["targets"]["big_winner_less_bill"]["windows"]["full"]
            ldrows.append(
                [nm, m_signed(t["ff5"]["winner_minus_comparator_bp"])]
                + [
                    m_signed(t[col]["intercept_bp"])
                    for col in ("market", "ff3", "ff5", "ff5_mom", "ff5_small")
                ]
            )
        table(
            227,
            [L + 8, L + 144, L + 211, L + 266, L + 328, L + 410, R - 8],
            ["地区", "减去市场", "只控市场", "三因子", "五因子", "再加动量", "改用小盘动量"],
            ldrows,
            26,
            5,
        )
        para(
            L,
            368,
            "单位为基点 / 月。第一列数字用五因子文件的市场值。其余数字是各模型的截距。最后一列把动量项改为小盘赢家减小盘输家，减少与待解释组合的直接重叠。",
            fs=10.6,
            lh=17,
            end=414,
        )
        titleline(440, "02", "美国的每月 7.54 个基点如何分解")
        ldv = ld["US"]["targets"]["big_winner_less_bill"]["windows"]["full"]["ff5_mom"]
        for i, (k, title) in enumerate(
            [
                ("mkt", "市场额外敞口"),
                ("smb", "规模"),
                ("hml", "价值"),
                ("rmw", "盈利"),
                ("cma", "投资"),
                ("mom", "动量"),
                ("resid", "截距"),
            ]
        ):
            x = L + U * i / 7
            n = ldv["contribution_to_difference_bp"].get(k, ldv["intercept_bp"])
            text(x + U / 14, 470, title, 9.3, "B", SUB, "c", maxw=U / 7 - 3)
            if n > 0:
                box(x + 14, 519 - n * 4.6, U / 7 - 28, n * 4.6, GREEN)
            else:
                box(x + 14, 519, U / 7 - 28, -n * 4.6, CIN)
            text(x + U / 14, 581, m_signed(n), 10.7, "B", GREEN if n > 0 else CIN, "c")
        line(L, 519, R, 519, SUB, 0.65)
        para(
            L,
            605,
            "市场系数为 1.084。对照扣掉市场本身，六项合计约 +16.06，再加截距 −8.52。",
            fs=10.5,
            lh=16.5,
            end=624,
        )
        capnote(
            637,
            "单个模型的正负不能决定是否晋级",
            "这个截距的参考范围约为 −27.61 至 +10.58，覆盖零。实际要看扣费后能否胜过宽基、相同股票池的简单配置和可买到的动量基金。",
            87,
            True,
        )
        foot(
            [
                ("核对范围", "!spec/style_loadings.json"),
                ("因子回归", "!evidence/style_loadings.json"),
                ("基准偏差", "bmk_rcre"),
                ("估计口径", "!DATA.md"),
            ],
            "同月因子只用于事后解释。参考范围按 5 阶稳健标准误乘 1.96，不作多方程的显著性结论。这些分组不等同于拟选 30 只个股的组合。",
        )

    def page_12():
        """价值和动量会一起跌吗"""
        begin(
            "风险分散  /  四地公开组合",
            "价值和动量会一起跌吗",
            "用同样的 144 个月对照大盘高账面市值比组与大盘过去赢家组。两个多空因子的负相关，在只看两组多头时变成了正相关。",
        )
        st = result("published_styles")["regions"]
        strows = []
        for k, lab in [
            ("US", "美国"),
            ("Japan", "日本"),
            ("Europe", "欧洲"),
            ("Asia_Pacific_ex_Japan", "亚太除日本"),
        ]:
            v = st[k]["with_momentum"]["value"]
            corr = v["correlations"]
            neg = v["negative_market"]
            strows.append(
                [lab]
                + [
                    f"{corr[a]:.2f}".replace("-", "−")
                    for a in ("posted", "large_favorable", "large_minus_market")
                ]
                + [f"{neg['both_large_negative']} / {neg['months']}"]
            )
        titleline(190, "01", "同一市场里，三个相关系数回答三个不同问题")
        table(
            226,
            [L + 8, L + 160, L + 263, L + 365, R - 8],
            ["地区", "多空因子", "大盘两组", "各自减市场", "同亏 / 市场下跌月"],
            strows,
            27,
            2,
        )
        para(
            L,
            368,
            "多空因子比较强弱两端的收益差。大盘两组用各自的原收益，包含共同的市场涨跌。各自减市场后，再比较两组相对市场的变化。最后一列统计市场下跌时两组都亏钱的月份。",
            fs=10.9,
            lh=17.6,
            end=404,
        )
        titleline(436, "02", "价值有时可以补回相对收益，仍需单独管理回撤")
        for j, (lab, amt, sub, col) in enumerate(
            [
                ("美国动量落后市场", "61", "个月", SUB),
                ("其中价值跑赢", "35", "个月", GREEN),
                ("市场下跌时一同亏损", "45", "个月", CIN),
            ]
        ):
            x = L + j * (U + 9) / 3
            text(x, 470, lab, 10.6, "B", SUB)
            text(x, 508, amt, 26, "B", col)
            text(x + 45, 508, sub, 9.3, "R", SUB)
        para(
            L,
            544,
            "价值组在前六年平均每月跑赢市场 74.31 个基点，后六年落后 34.15 个基点。知道哪个月动量落后市场时，那个月的结果已经发生，不能拿它来决定月初的配置。",
            fs=10.8,
            lh=17.6,
            end=602,
        )
        capnote(
            621,
            "先用价值做归因对照，暂不添加混合策略",
            "如果两类持股仍然一起下跌，回撤预算就不能建立在多空因子的负相关上。即使组合后来通过验证，还要将相对市场的波动与投资者的实际亏损同时列出。",
            98,
        )
        foot(
            [
                ("分组与相关", "!evidence/published_styles.json"),
                ("数据差异", "!evidence/style_discrepancies.json"),
                ("价值和动量研究", "asness"),
                ("各国组合", "sfdef4"),
                ("投资口径", "sfdef2"),
            ],
            "2000 年至 2011 年的美元月收益，按市值加权，未计算账户净值。高账面市值比指账面权益相对于股票市值较高。",
        )

    def page_13():
        """每天检查，何时才值得交易"""
        begin(
            "决策时钟",
            "每天检查，何时才值得交易",
            "信号变化、能否下单、实际成交和最终持有天数分别记账。用完全相同的窗口比较日、周、月，隔离检查频率带来的增益。",
        )
        titleline(190, "01", "即使每天检查，新增信息也可能很少")
        clock = ev["review_clock"]["all"]
        rows = []
        for k, label in [("daily", "每天"), ("week_end", "每周"), ("month_end", "每月")]:
            z = clock["schedule"][k]
            rows.append(
                [
                    label,
                    format(z["observations"], ","),
                    str(int(z["checks_per_calendar_year_min_median_max"][1])),
                    str(z["prior_early_close"]),
                    str(int(z["consecutive_shared_return_intervals_of_231_min_median_max"][1]))
                    + " / 231",
                ]
            )
        table(
            227,
            [L + 8, L + 137, L + 245, L + 365, R - 9],
            ["复核", "机会总数", "年次数中位数", "参考日提前收市", "相邻窗口重合¹"],
            rows,
            step=29,
            highlight=4,
        )
        para(
            L,
            347,
            "¹ 2000 至 2021 年美股日历，按下一潜在交易日分组。末列是相邻两次复核共用的日涨跌区间中位数，跳过的最近 21 日不计。重合度无法直接换算成收益相关性。",
            fs=9.6,
            lh=15.3,
            col=SUB,
            end=364,
        )
        para(
            L,
            395,
            "264 次月度机会中，仅 119 次与周度同日。用 11 个自然月、跳过最近 1 个月时，只有 45 次的首尾点与固定交易日版都相同。两者必须分开测试。",
            fs=11.2,
            lh=18.3,
            end=418,
        )
        titleline(458, "02", "实际换仓才产生佣金和交易摩擦")
        rows = []
        for i in [4, 12, 52]:
            current = data["illustrative_costs"]["scenarios"]
            rows.append(
                [str(i) + " 次", str(i * 4)]
                + [
                    "%.3f%%" % (float(current[str(k)][str(i)]["cost_bp_of_start"]) / 100)
                    for k in (1000, 10000, 100000)
                ]
            )
        table(
            493,
            [L + 8, L + 144, L + 264, L + 380, R - 9],
            ["年换仓次数", "订单数", "1,000 美元", "10,000 美元", "100,000 美元"],
            rows,
            step=29,
            highlight=2,
        )
        para(
            L,
            614,
            "静态算例。假定每股 40 美元，十个仓位各占期初资本 8%，每次两卖两买。佣金每股 0.005 美元，每单最低 1 美元且不超过金额的 1%，另加单边 5 个基点。未计初次建仓。",
            fs=9.7,
            lh=15.5,
            col=SUB,
            end=632,
        )
        capnote(
            659,
            "每天看一次，也可以全年只换几次",
            "相同订单的交易费不随检查次数变化。若每次分析收费 0.10 美元，每年检查 252 次比 12 次多花 24 美元，等于千美元本金的 2.4%。",
            73,
        )
        foot(
            [
                ("日历核查", "!audit/cadence.py"),
                ("费用公式", "!audit/costs.py"),
                ("费率来源", "ibkrfees"),
                ("交互计算器源码", "!tools/costs.html"),
            ],
            "费用占期初本金的比例只用于比较量级，未应用任何真实策略。费表为核查时示例，实际受账户、路由和历史费率影响。",
        )

    def page_14():
        """月末检查，风险就一定更小吗"""
        begin(
            "文献复核  /  同一信号，改变观察日",
            "月末检查，风险就一定更小吗",
            "Clare 等研究了标普 500 指数与现金之间的切换。我们按相同信号长度重排论文中的数字，分别看收益、波动和夏普比率。",
        )
        titleline(190, "01", "31 组比较中，月末版的年化波动有 30 组更高")
        paper = result("paper_frequency")
        comp = paper["same_input_length_monthly_minus_daily_tables_2_1"]
        rows = []
        for k, leg in [
            ("moving_average", "简单均线"),
            ("crossover", "双均线交叉"),
            ("breakout", "突破"),
        ]:
            z = comp[k]
            rows.append(
                [
                    leg,
                    str(z["n"]),
                    str(z["annual_return_pp"]["monthly_above"]),
                    str(z["annual_volatility_pp"]["monthly_above"]),
                    str(z["sharpe"]["monthly_above"]),
                ]
            )
        table(
            227,
            [L + 8, L + 167, L + 268, L + 372, R - 9],
            ["规则", "配对数", "月末收益较高", "月末波动较高", "月末夏普较高"],
            rows,
            step=29,
            highlight=4,
            fs=11.0,
        )
        para(
            L,
            347,
            "1988 年 7 月至 2011 年 6 月。买和卖各计 20 个基点，空仓有利息。以 200 日简单均线为例，年化收益从 7.68% 增至 10.66%，波动也从 11.52% 增至 11.89%。",
            fs=10.6,
            lh=17.25,
            col=SUB,
            end=369,
        )
        titleline(410, "02", "换成与被动持有比，结论又不同")
        para(
            L,
            436,
            "把观察期延长到 1952 年 1 月至 2011 年 6 月。作者另列了按十个月末值计算的简单均线。它与被动持有的年化收益接近，但年化波动低 4.08 个百分点。",
            fs=10.95,
            lh=17.5,
            end=457,
        )
        rows = [
            ["十个月末均线", "10.50%", "10.57%", "0.54"],
            ["被动持有", "10.54%", "14.65%", "0.39"],
        ]
        table(
            498,
            [L + 8, L + 243, L + 380, R - 9],
            ["较长样本", "年化收益", "年化波动", "夏普比率"],
            rows,
            step=29,
            highlight=2,
        )
        para(
            L,
            594,
            "作者的文字概括和部分表格不一致。这里按录用稿表 1 至表 3 的印刷精度计算，没有复算行情。窗口高度相关，31 组不能当作 31 次独立验证。",
            fs=10.2,
            lh=16.7,
            col=SUB,
            end=614,
        )
        capnote(
            650,
            "把观察频率与是否值得择时分开",
            "先比较平均股票仓位相近的固定组合。另用同一 210 日信号比较月末、周末和每天检查，记录实际成交、踏空、费用和风险。论文没有给出周检答案。",
            80,
        )
        foot(
            [
                ("期刊原页", "cl2"),
                ("City Research Online 馆藏", "clp"),
                ("配对统计", "!evidence/paper_frequency.json"),
                ("核对代码", "!audit/paper_frequency.py"),
                ("完整引文", "!RESEARCH.md"),
            ],
            "Andrew Clare, James Seaton, Peter N. Smith & Stephen Thomas (2013). Breaking into the blackbox: Trend following, stop losses and the frequency of trading – The case of the S&P500. Journal of Asset Management, 14(3), 182–194.",
        )

    def page_15():
        """预测风险更准，就该更频繁交易吗"""
        begin(
            "风险监测  /  六年诊断",
            "预测风险更准，就该更频繁交易吗",
            "固定一种简单的平滑方法，只改变风险数字的更新时间。2006 至 2011 年的 1,511 个交易日，每天更新有 5 年优于月更、4 年优于周更。没有生成仓位。",
        )
        titleline(190, "01", "给同一天的涨跌幅度打分")
        para(
            L,
            215,
            "预测美国研究市场当日收盘相对前收盘的涨跌平方。主分数 QLIKE 越低越好。最右列是当天跌幅超过预测均方根两倍的次数，不能解释为特定置信水平。",
            fs=10.6,
            lh=16.95,
            col=SUB,
            end=235,
        )
        res_r = result("risk_refresh")["streams"]
        rr = []
        for k, tag in [
            ("fixed", "训练期固定"),
            ("ewma_monthly", "月更平滑"),
            ("ewma_weekly", "周更平滑"),
            ("ewma_daily", "日更平滑"),
            ("model_3_daily", "拟合三项"),
            ("model_4_daily", "拟合四项"),
        ]:
            v = res_r[k]
            rr.append(
                [
                    tag,
                    f"{v['distinct_estimate_origins']:,}",
                    f"{v['qlike']:.4f}",
                    f"{v['relative_mse']:.3f}",
                    str(v["down_over_two_rms"]),
                ]
            )
        table(
            265,
            [L + 8, L + 167, L + 276, L + 383, R - 8],
            ["估计方式", "更新次数", "主分数", "标准化均方误差", "下跌超界"],
            rr,
            step=25,
            highlight=2,
            fs=10.85,
        )
        para(
            L,
            451,
            "平滑估计给此前估计 94% 权重、最新涨跌平方 6%。两个模型使用 1、5、22 日变动尺度，第二个模型多看下跌。2000 年初至 2005 年 11 月只拟合一次，空出 12 月。",
            fs=10.55,
            lh=16.7,
            col=SUB,
            end=473,
        )
        titleline(507, "02", "平均分更好，却只在一半年份胜出")
        para(
            L,
            536,
            "按相同的数据延迟比较，两个模型都只在 3 年胜过简单平滑。四项模型在额外延迟一个交易日时主分数更好，均方误差却更高，超界下跌多 11 天。两个模型都不晋级。",
            fs=10.7,
            lh=17.1,
            end=558,
        )
        para(
            L,
            591,
            "只看日更平滑，少用最新一天的涨跌，六个年度的平均分都略好。及时更新在 820 天更准，其余日期较大的误差抵消了改善。不能据此建议推迟监测或丢掉新信息。",
            fs=10.7,
            lh=17.1,
            end=612,
        )
        capnote(
            650,
            "继续每天估值，把是否换仓留给独立检验",
            "这组数据来自事后修订的市场汇总。风险预测要先通过真实可用时点的复核，再与固定持股比例比扣费后增长、回撤和恢复。",
            76,
        )
        foot(
            [
                ("市场定义", "ffMdef"),
                ("多期尺度", "rv_corsiw"),
                ("评分研究", "rv_pat"),
                ("预先登记", "!spec/risk_refresh.json"),
                ("九组评分", "!evidence/risk_refresh.json"),
                ("延迟分解", "!evidence/risk_delay.json"),
            ],
            "只用开发期。评分基于每日涨跌平方，不代表对当日盘口波动的完整观测，没有进行交易模拟。",
        )

    def page_16():
        """周一卖了旧股，何时能买新股"""
        begin(
            "现金账户  /  下单时点",
            "周一卖了旧股，何时能买新股",
            "假设账户没有其他现金，只在卖款交收后买入。按历史规则检查从卖出到下一次复核所对应的开盘前，还留有几次买入机会。",
        )
        titleline(190, "01", "如果等交收日结束，再动用卖款")
        fundclock = result("settlement_clock")["checks"]["sale_funding"]
        rows = []
        for k, era, lab in [
            ("daily", "all", "每日"),
            ("week_end", "T3", "每周，T+3"),
            ("week_end", "T2", "每周，T+2"),
            ("month_end", "all", "月末"),
        ]:
            cr = fundclock[k][era]["after_end_of_date"]
            rows.append(
                [lab, format(cr["paired"], ",")]
                + [format(cr["observed"].get(str(j), 0), ",") for j in range(4)]
            )
        table(
            227,
            [L + 8, L + 160, L + 241, L + 316, L + 401, R - 9],
            ["复核", "完整区间", "无机会", "1 次", "2 次", "至少 3 次"],
            rows,
            step=27,
            highlight=2,
        )
        para(
            L,
            368,
            "2004 年 3 月 22 日至 2021 年底。每次复核后的第一个交易日假定能卖出，隔天起按交割文件上的结算日期计数。四个未解释的日期中断区间，首尾不完整处不补。",
            fs=10.4,
            lh=16.95,
            col=SUB,
            end=388,
        )
        titleline(431, "02", "同样 922 个周区间，资金可用时刻改变结果")

        def cashbar(y, mode, right):
            a = fundclock["week_end"]["all"][mode]
            n = a["observed"]["0"]
            assert a["paired"] == 922
            text(L, y, right, 10.8, "B", INK)
            x = L + 150
            box(x, y - 10, 252, 11, GREY)
            box(x, y - 10, 252 * n / 922, 11, CIN)
            text(R, y, "无机会  " + str(n) + " 个", 10.7, "B", CIN, "r")

        cashbar(468, "after_end_of_date", "等到交收日结束后")
        cashbar(498, "by_open_on_date", "当日开盘前已到账")
        para(
            L,
            531,
            "没有机会表示下一次复核先到。若新目标不变，原有买入意图仍能延续。若账户早有其他可用现金，也能先买。机会数不能代表成交次数。",
            fs=10.8,
            lh=17.4,
            end=553,
        )
        para(
            L,
            586,
            "2017 年 9 月 1 日的常规交易按 T+3，9 月 5 日起改按 T+2。两天的交易都安排在 9 月 7 日交收。需要逐日跟踪每笔款项的来源和可用时刻。",
            fs=10.45,
            lh=16.9,
            col=SUB,
            end=605,
        )
        capnote(
            640,
            "美国已在 2024 年 5 月切换到 T+1",
            "这些历史结果只能用于核查当时的模拟时钟。当前执行还要验证券商账户规则、竞价截止、资金实际解冻和个股能否成交。",
            87,
            True,
        )
        foot(
            [
                ("SEC 交割档案", "secftd"),
                ("纳斯达克变更公告", "fr_nasdouble"),
                ("T+1 说明", "investorT"),
                ("中断条件", "!spec/settlement_gaps.json"),
                ("对照结果", "!evidence/settlement_clock.json"),
            ],
            "研究使用交割失败档案中出现的日期。一天没有记录不能断定休市，有记录也不足以确认个人到账。两种可用时刻都是假设。",
        )

    def page_17():
        """权益近千美元，为什么一股也买不了"""
        begin(
            "现金账户  /  虚构账本",
            "权益近千美元，为什么一股也买不了",
            "初始 1,000 美元。用虚构回执检查同一金额有没有被提前使用。分红和卖款各有自己的到账时刻。全部金额为美元，表中按显示精度列示。",
        )
        titleline(190, "01", "先确定能预留多少，再看回执")
        para(
            L,
            215,
            "前收盘 100，保护价 102。按示例佣金加单边 5 个基点，9 股需预留 919.459。即使次日跌到 90，也不能先看到低价再回填 11 股。待确认时仅 80.541 可动用。",
            fs=10.65,
            lh=17.1,
            end=235,
        )
        para(
            L,
            271,
            "给定 9 股按 100 的回执。交收后每股拆成 2 股，每股除息 0.50，最后按 49.50 卖出 18 股。不计预扣。",
            fs=10.65,
            lh=17.1,
            col=SUB,
            end=293,
        )
        titleline(330, "02", "卖出不等于资金已经能用")
        cc = result("cash_fixture")["cases"]["costs_1x_withholding_0pct"]
        cs = []
        for key, label in [
            ("ex", "除息后"),
            ("sold", "卖出已确认"),
            ("sale_credit", "卖款可用"),
            ("both", "股息也可用"),
        ]:
            v = cc[key]
            cs.append(
                [
                    label,
                    v["equity"],
                    v["sale_due"],
                    v["dividend_due"],
                    v["free"],
                    str(v.get("units_that_fit_other_reference", "—")),
                ]
            )
        table(
            366,
            [L + 8, L + 160, L + 253, L + 321, L + 417, R - 8],
            ["状态", "账户权益", "应收卖款", "应收股息", "可用现金", "可预留股数"],
            cs,
            step=28,
            highlight=5,
            fs=10.6,
        )
        para(
            L,
            523,
            "最后一列问另一只参考价格 97.50 的股票能否买入。保护价 99.45，10 股含费用共需 995.99725。若先收到股息，还在等卖款，手里 107.55 只够预留 1 股。",
            fs=10.7,
            lh=17.1,
            end=545,
        )
        para(
            L,
            579,
            "若假设股息预扣 30%，最后只有 994.4045 可用。若不预扣但两边费用都加倍，则有 994.209，所需金额也提高。两种情况下都只够 9 股。",
            fs=10.7,
            lh=17.1,
            end=601,
        )
        capnote(
            637,
            "监控资金占用，按实际可动用金额确定股数",
            "挂单预留只占用现金，不扣减总权益。应收股息在卖出后仍保留。到账只是资产形态变化，不能再记一次收入。",
            82,
        )
        foot(
            [
                ("核查范围", "!spec/cash_fixture.json"),
                ("记账检查", "!audit/cash_identity.py"),
                ("回执样例", "!audit/cash_fixture.py"),
                ("自动测试", "!tests/test_cash_fixture.py"),
                ("逐条结果", "!evidence/cash_fixture.json"),
            ],
            "只为检验整股边界而设计。没有实际成交、证券、券商或投资者身份假设。真实税务、费用取整和结算规则另核。",
        )

    def page_18():
        """平均都有一半现金，为什么利息不同"""
        begin(
            "现金账户  /  利息与短债",
            "平均都有一半现金，为什么利息不同",
            "比较两组独立的日余额。甲有 180 天全部现金，180 天没有现金。乙每天一半为现金。净值和利率固定，不滚存、不模拟买卖。",
        )
        titleline(190, "01", "按美元分层计息，360 个日余额的利息合计")
        credit = interest
        rows = []
        for k in credit["scenarios"]:
            if not k["annual_rate_bp"]:
                continue
            x = k["rounded_half_time_all_cash_cents"] / 100
            y = k["rounded_always_half_cash_cents"] / 100
            rows.append(
                [
                    format(k["nav_usd"], ","),
                    f"{x:,.2f}",
                    f"{y:,.2f}",
                    f"{x - y:,.2f}",
                    f"{k['rounded_gap_bp_nav']:.2f} bp",
                ]
            )
        table(
            227,
            [L + 8, L + 175, L + 287, L + 389, R - 8],
            ["净值美元", "甲，美元", "乙，美元", "相差美元", "差额占净值"],
            rows,
            step=25,
            highlight=3,
            fs=10.6,
        )
        para(
            L,
            392,
            "首 1 万美元不计息，超过部分年利率示例为 3.64%。净值低于 10 万时，再乘净值与 10 万的比率。普通美元用 360 天，日计提按美分舍入。若都不计息，差额为零。",
            fs=10.4,
            lh=16.95,
            col=SUB,
            end=412,
        )
        titleline(455, "02", "换成四周国库券，下一次调仓来得及吗")
        para(
            L,
            482,
            "每个美股月末后取第一场四周票据拍卖。若要在下一次月末检查后的首个交易日买股票，票据能否及时到期？",
            fs=10.9,
            lh=17.6,
            end=504,
        )
        x = L
        for n, co in [(8, GREEN), (13, GOLD), (87, CIN)]:
            box(x, 527, U * n / 108, 15, co)
            x += U * n / 108
        for pos, label, co in [
            (L, "提早到期   8 次", GREEN),
            (L + 152, "同日到期   13 次", "#986021"),
            (L + 325, "到期太晚   87 次", CIN),
        ]:
            dot(pos + 4, 565, 3.8, co)
            text(pos + 17, 569, label, 10.8, "B", INK)
        para(
            L,
            604,
            "2012 至 2020 年共 108 次日历核查。只看自然到期日。初始月末已到该次拍卖公告日的只有 25 次。未假定能投标、提前出售或在到期日开盘前收款。",
            fs=10.45,
            lh=16.9,
            col=SUB,
            end=625,
        )
        capnote(
            650,
            "把现金收入和择时效果分开",
            "风险配置不同会改变利息，即使平均现金相同也会产生差额。各策略和对照用相同的账户结构，分别核算已交收余额、利息与短债占用，不重复花同一笔钱。",
            78,
        )
        foot(
            [
                ("利率表", "ibkrinterest"),
                ("分层算法", "ibrcalc"),
                ("利息试算", "!audit/interest.py"),
                ("票据公告", "trA_20181119_2"),
                ("到期复核", "!audit/bills.py"),
            ],
            "适用资格、费表和账户主体须逐日核实。利率为美国证券账户示例，不应用于下方的历史拍卖。未计税费或再投资。",
        )

    def page_19():
        """收到一笔分红，能多买一股吗"""
        begin(
            "现金账户  /  分派与整股",
            "收到一笔分红，能多买一股吗",
            "以 2002 至 2010 年除息的 SPY 做 36 次独立试算。假设已经有资格收取分派，再看第一次复核时有无这笔现金的购买力差异。每次重新设置本金，不累积余款。",
        )
        titleline(190, "01", "按计划付款，单靠分红在一万美元档从未够买一股")
        dist = result("distribution_budget")

        def de(c, free, mode="daily", lag="scheduled", rate="gross"):
            return next(
                m
                for m in dist["incremental_whole_shares"][str(c)]
                if (m["cash"], m["mode"], m["credit"], m["retained"]) == (free, mode, lag, rate)
            )

        drows = []
        for amount in (1000, 10000, 100000):
            drows.append(
                [
                    format(amount, ","),
                    *[
                        str(de(amount, free, rate=rate)["positive"]) + " / 36"
                        for free, rate in [
                            ("none", "gross"),
                            ("residual", "gross"),
                            ("residual", "retained70"),
                        ]
                    ],
                ]
            )
        table(
            229,
            [L + 8, L + 201, L + 340, R - 8],
            ["本金，美元", "只用全额分派", "加原有余款", "分派留七成并加余款"],
            drows,
            29,
            2,
            0,
            11,
        )
        para(
            L,
            354,
            "表内是能多买至少一整股的次数，按日、周、月复核在这里恰好相同。按除息前一日价格估算持股，用复核日收盘价设新限价。两次都上浮 2%，留足佣金与 5 个基点。",
            fs=10.6,
            lh=17,
            end=406,
        )
        titleline(431, "02", "晚一个交易日到账，35 次要等到下个月末才复核")
        drows = []
        for ident, name in [("daily", "每日"), ("week_end", "周末"), ("month_end", "月末")]:
            a = dist["review_delay_calendar_days"][ident]
            drows.append(
                [
                    name,
                    str(a["moved"]) + " / 36",
                    format(a["scheduled"]["median"], "g"),
                    format(a["later"]["median"], "g"),
                    str(de(10000, "residual", ident, "later")["positive"]) + " / 36",
                ]
            )
        table(
            469,
            [L + 8, L + 155, L + 258, R - 144, R - 8],
            ["复核", "检查日推迟", "原等候天数", "新等候天数", "加余款后够买¹"],
            drows,
            29,
            3,
            0,
            10.65,
        )
        para(
            L,
            591,
            "等候为从公布的付款日算起的自然日中位数。¹ 一万美元账户，晚到一日的全额分派与原有余款合计，扣除原本就能用余款买到的股数。",
            fs=10.3,
            lh=16.5,
            end=628,
        )
        capnote(
            639,
            "有一次晚到的钱够买，原因是原资产下跌",
            "按 109 股计的分派为 78.40 美元。2009 年 1 月 30 日要求预留约 85.23 美元买一股，2 月 27 日降到约 76.19 美元。只看新增股数，会漏掉原持仓承受的损失。",
            82,
            True,
        )
        foot(
            [
                ("事前约定", "!spec/distribution_budget.json"),
                ("发行人分派", "@spy_distributions"),
                ("核查程序", "!audit/distribution_budget.py"),
                ("完整分布", "!evidence/distribution_budget.json"),
            ],
            "隔离一笔付款早于登记的记录。未核实经纪商的入账时间，不模拟碎股再投资。七成仅为现金压力情景。",
        )

    def page_20():
        """从股票切到短债，换手率却只有 5%"""
        begin(
            "实际产品  /  状态与换手",
            "从股票切到短债，换手率却只有 5%",
            "已有 ETF 可以帮助判断策略能否执行。PTLC 的报告显示，基金的资产配置、报表换手率和个人账户需要下的订单是三件不同的事。",
        )
        titleline(190, "01", "2020 年是怎样切换的")

        def ptrow(y, dt, body, right, amber=False):
            co = CIN if amber else GREEN
            dot(L + 5, y - 3, 3.8, co)
            text(L + 19, y, dt, 11, "B", co)
            text(L + 118, y, body, 11.1, "B", INK, maxw=220)
            text(R - 1, y, right, 10.05, "R", SUB, "r", maxw=155)

        line(L + 5, 218, L + 5, 348, RULE, 1.3)
        ptrow(221, "1 月 31 日", "普通股约占净资产 99.78%", "季末持仓表")
        ptrow(253, "3 月 12 日", "转为股票、国库券各半", "管理人事后报告", True)
        ptrow(285, "3 月 13 日", "转为国库券", "管理人事后报告", True)
        ptrow(317, "4 月 30 日", "普通股为零，持有短债与抵押品", "季末持仓表与财年报")
        ptrow(349, "6 月 2 日", "恢复股票敞口", "下一财年的管理人报告", True)
        para(
            L,
            380,
            "持仓报告日与申报日相隔 58 至 60 天。调整日只供复核，不能据此认定个人可以同价成交。",
            fs=10.2,
            lh=16.5,
            col=SUB,
            end=401,
        )
        titleline(437, "02", "两个财年的配置都变了两次，报表换手相差很大")
        table(
            474,
            [L + 8, L + 219, L + 346, R - 9],
            ["4 月底财年", "敞口变更", "报表换手率", "总佣金，美元"],
            [
                ["2019", "2 次", "162%", "577,242"],
                ["2020", "2 次", "5%", "385,071"],
                ["2021", "1 次", "6%", "206,692"],
            ],
            step=29,
            highlight=2,
        )
        para(
            L,
            595,
            "换手率使用合格证券买入和卖出的较小额。购入时剩余期限不超过一年的工具不计入，基金还剔除了实物申赎。2020 财年半年买入金额大于全年，分类差异仍待解释。",
            fs=10.6,
            lh=17.1,
            end=616,
        )
        capnote(
            644,
            "如何验证自己的趋势规则",
            "按已结算现金、手中股数、当时能提交的订单和实际费用逐笔记账。若只是买入一只基金，不重复扣除已计入它净值的基金内部开支。",
            82,
        )
        foot(
            [
                ("2019 财年", "@pt_ann2019"),
                ("2020 财年", "@pt_ann2020"),
                ("2021 财年", "@pt_ann2021"),
                ("持仓核对", "@pt_q20200430"),
                ("法定口径", "fr_ptturn98"),
                ("资料版本", "!DATA.md"),
                ("核查程序", "!audit/trend_fund.py"),
            ],
            "敞口变更源自管理讨论。总佣金取附加信息说明书，另表的 2021 财年数字存在小额差异。产品规则与本项目的提案不同。",
        )

    def page_21():
        """年费 299 美元，十年要多赚多少"""
        begin(
            "现金账户  /  持续运行费用",
            "年费 299 美元，十年要多赚多少",
            "假设免费基准每年增长 8%，另一个账户每年年初扣费，不能从外部补钱。要在十年后追平，扣除交易等其他成本、尚未扣这项费用时，年复合增长率需多出多少个百分点？",
        )
        titleline(190, "01", "一次性研究开支与必要运行费要分开")
        fix = result("fixed_fee")["synthetic"]

        def diff(x, way):
            return format(float(x["scenarios"][way]["required_pre_fee_cagr_difference_pp"]), ".2f")

        xt = ["once299", "annual99", "annual299", "annual499"]
        frows = [[f"{int(k):,}"] + [diff(v, y) for y in xt] for k, v in fix["steady"].items()]
        table(
            229,
            [L + 8, L + 199, L + 292, R - 109, R - 8],
            ["本金，美元", "只付一次 299", "每年 99", "每年 299", "每年 499"],
            frows,
            31,
            3,
            0,
            10.9,
        )
        para(
            L,
            360,
            "例如 1 万美元每年支付 299 美元，年费前需约 10.43% 才能追平。1,000 美元若与基准同速增长，第 4 次付款前只余 211.38 美元，不能续订，仍保有余额。",
            fs=10.6,
            lh=17,
            end=400,
        )
        titleline(439, "02", "同样十年的涨跌，交换顺序就会改变门槛")
        para(
            L,
            470,
            "以下两条假设路径都有八次 +8%、一次 −40%、一次 +80%。只交换首尾两年，基准的年复合增长均为 7.17%。本金为 1 万美元。",
            fs=10.6,
            lh=17,
            end=509,
        )
        frows = []
        for k, way in [("bad_first", "第一年跌 40%"), ("bad_last", "最后一年跌 40%")]:
            v = fix[k]["10000"]
            frows.append(
                [
                    way,
                    diff(v, "once299"),
                    diff(v, "annual299"),
                    format(float(v["relative_2pct_max_annual_usd"]), ".2f") + " 美元",
                ]
            )
        table(
            542,
            [L + 8, L + 216, L + 345, R - 8],
            ["路径", "只付一次 299", "每年 299", "可承受年费示例¹"],
            frows,
            28,
            2,
            0,
            10.85,
        )
        capnote(
            638,
            "先亏损会让固定开支占用更大的资金份额",
            "¹ 最后一列假设每年的增长倍数另乘 1.02，求刚好追平的年费。把基准的 1.08 乘以 1.02，得到 1.1016。它比 8% 高出 2.16 个百分点。",
            83,
            False,
        )
        foot(
            [
                ("价格量级", "ndlpr"),
                ("预先列明的条件", "!spec/fixed_fee.json"),
                ("两种算法", "!audit/fixed_fee.py"),
                ("完整结果", "!evidence/fixed_fee.json"),
            ],
            "所有涨跌均为假设。价格仅用于比较量级，套餐范围和授权不同。没有购买数据，不据此决定要投入多少资金。",
        )

    def page_22():
        """1,000 美元能否买到目标仓位"""
        begin(
            "美股  /  整股约束",
            "1,000 美元能否买到目标仓位",
            "把账户分成 30 份，每份有 33.33 美元。若只买整股且不允许超配，一只股票的名义价格就足以改变实际能买到的股票池。",
        )
        titleline(190, "01", "SPY 持仓中，一股就超过单个仓位预算的比例")
        a = ev["spy_annual_accounting"]["annual_snapshots"]
        assert len(a) == 21 and sum(j["rows"] for j in a.values()) == 10532

        def yearseries(size):
            return [
                100 * x["over_one_equal_slot"][str(size)] / x["rows"] for y, x in sorted(a.items())
            ]

        def legend(x, y, name, color):
            line(x, y - 3, x + 14, y - 3, color, 2.1)
            dot(x + 7, y - 3, 2.8, color)
            text(x + 21, y, name, 9.45, "R", INK)

        legend(L + 33, 219, "1,000 美元账户", GREEN)
        legend(L + 152, 219, "10,000 美元账户", CIN)
        text(R, 219, "每年 9 月末，共 10,532 条记录", 9.35, "R", SUB, "r")

        def xplot(i):
            return L + 35 + i * (U - 54) / 20

        def yplot(q):
            return 400 - q * 1.6

        for v in [0, 25, 50, 75, 100]:
            y = yplot(v)
            line(xplot(0), y, xplot(20), y, RULE, 0.65)
            text(L + 27, y + 3, str(v) + "%", 8.4, "N", SUB, "r")
        for i in [0, 4, 8, 12, 16, 20]:
            text(xplot(i), 420, str(2000 + i), 8.6, "N", SUB, "c")
        for size, col in [(1000, GREEN), (10000, CIN)]:
            t = yearseries(size)
            for i in range(len(t) - 1):
                line(xplot(i), yplot(t[i]), xplot(i + 1), yplot(t[i + 1]), col, 1.8)
            for i, v in enumerate(t):
                dot(xplot(i), yplot(v), 1.9, col)
            for i in [2, 18] if size == 1000 else [20]:
                dot(xplot(i), yplot(t[i]), 3.3, col)
                text(
                    xplot(i),
                    yplot(t[i]) + (17 if i == 2 else -9),
                    f"{t[i]:.1f}%",
                    10.3,
                    "K",
                    col,
                    "c",
                )
        para(
            L,
            449,
            "在 1,000 美元账户中，这一比重最低为 35.8%，最高为 87.7%。即便本金为 10,000 美元，2020 年 9 月也有 38 条超出预算。被动基金的历史持仓只用于核查名义价格。",
            fs=10.9,
            lh=17.4,
            end=468,
        )
        titleline(503, "02", "同一指数，哪种单价更适合小额账户")
        etfscale = result("etf_scale")
        assert (
            etfscale["independent_budgets"]["1000"]["100"]["reference_comparison"]["common_dates"]
            == 226
        )
        para(
            L,
            527,
            "比较 SPY 和当时的 SPLG。两者共同跟踪标普 500 的时段内，有 226 对可核对的参考收盘价。以全额买入为目标，逐次从现金开始，预留 2% 价格余量和交易费用。",
            fs=10.6,
            lh=16.9,
            col=SUB,
            end=546,
        )
        etfrows = []
        for capital in (1000, 10000, 100000):
            v = etfscale["independent_budgets"][str(capital)]["100"]["reference_comparison"]
            a, b = (v["funds"][f] for f in ("SPY", "SPLG"))
            etfrows.append(
                [
                    f"{capital:,}",
                    f"{a['median_exposure_pct']:.2f}%",
                    f"{b['median_exposure_pct']:.2f}%",
                    f"{a['median_commission_at_cap_usd']:.2f} / {b['median_commission_at_cap_usd']:.2f}",
                    f"{v['closer_to_target']['SPLG']} / 226",
                ]
            )
        table(
            579,
            [L + 8, L + 160, L + 251, L + 382, R - 8],
            ["本金，美元", "SPY 仓位", "SPLG 仓位", "两者佣金，美元", "后者更贴近目标"],
            etfrows,
            26,
            2,
        )
        para(
            L,
            697,
            "表中仓位和佣金是中位数。10 万美元时仓位差已很小，低单价会放大按股佣金，还须核查竞价量。先用小额账户检查整股能否达到目标，再比较碎股服务。",
            fs=10.6,
            lh=16.6,
            end=724,
        )
        foot(
            [
                ("SPY 年报对账", "!audit/fund_accounts.py"),
                ("预算与量", "!evidence/etf_scale.json"),
                ("SPLG 指数变更", "@splg_mandate"),
                ("价格字段", "secftd"),
                ("统计窗口", "secmethod"),
            ],
            "2020 年 1 月 24 日至 2021 年 3 月底。限定交割记录中两只基金都有参考价格的日期，有选择偏差。价格事后公布，不能作为实际成交证据。",
        )

    def page_23():
        """1 万美元，30 个仓位能买进几个"""
        begin(
            "美股  /  动量基金价格样本",
            "1 万美元，30 个仓位能买进几个",
            "用五只动量基金的 11 份申报，每份取持仓市值最高的 30 项。预算等分，限整股，预留约 2% 的价格余量、示例佣金和单边 5 个基点。",
        )
        slotdata = result("basket_budget")
        b30 = slotdata["by_slots"]["30"]
        titleline(190, "01", "按报告中的每股估值，持股金额能占本金多少")
        text(
            L,
            214,
            "横线为 11 份申报的最小值至最大值，圆点为中位数。各截面独立计算，不拼接。",
            10.02,
            "R",
            SUB,
        )

        def xpos(p):
            return L + 88 + (U - 165) * p / 100

        for v in [0, 25, 50, 75, 100]:
            x = xpos(v)
            line(x, 252, x, 369, RULE, 0.65, dash=1)
            text(x, 244, str(v) + "%", 8.7, "N", SUB, "c")
        for i, capital in enumerate([1000, 10000, 100000]):
            s = b30["summary"][str(capital)]["protect_fixed"]
            x = s["notional_pct"]
            lo, md, hi = [float(x[key]) for key in ("min", "median", "max")]
            col = CIN if i == 0 else GREEN
            y = 272 + i * 40
            text(L, y + 3, f"{capital:,} 美元", 10.2, "B", INK)
            line(xpos(lo), y, xpos(hi), y, col, 1.8)
            for f in [lo, hi]:
                line(xpos(f), y - 3.7, xpos(f), y + 3.7, col, 1.5)
            dot(xpos(md), y, 4.6, col)
            text(R, y + 4, f"{md:.2f}%", 11.1, "K", col, "r")
        table(
            407,
            [L + 8, L + 180, L + 326, R - 9],
            ["本金美元", "能买入的项数", "项数范围", "一次成本占本金"],
            [
                ["1,000", "0", "0 至 4", "0 bp"],
                ["10,000", "22", "16 至 30", "24.97 bp"],
                ["100,000", "30", "30 至 30", "7.72 bp"],
            ],
            step=28,
            highlight=1,
            fs=10.6,
        )
        para(
            L,
            527,
            "项数与费用分别取中位。1,000 美元有 8 份完全买不到，另 3 份按可持股金额计算的开销均为 105 bp。按本金计的低费用可能只意味着钱没有用出去。",
            fs=10.85,
            lh=17.25,
            col=SUB,
            end=549,
        )
        titleline(583, "02", "免佣金能解决吗")
        para(
            L,
            610,
            "保持相同预留，1 万美元账户的股票仓位中位数只从 59.43% 升至 60.52%。即使去掉全部费用和价格余量，单靠整股限制，仓位中位数仍然只有 61.61%。",
            fs=10.85,
            lh=17.25,
            end=630,
        )
        capnote(
            650,
            "如何避免误判小账户",
            "把现金贡献和选股贡献分开。一个账户可能仅因为买不到高价股而跌得少。10 万美元用于检验选股，较小账户单列哪些目标无法实现。",
            79,
        )
        foot(
            [
                ("AMOM 样本", "@momentum_amom_2020-04-30"),
                ("MTUM 样本", "@momentum_mtum_2020-04-30"),
                ("收费示例", "ibkrfees"),
                ("事前范围", "!spec/basket_budget.json"),
                ("逐项复算", "!evidence/basket_budget.json"),
            ],
            "合计 984 条持仓，覆盖 2019 年 9 月至 2021 年 1 月的选定报告日。只做预算核查，未估算选股表现、实际成交和费率。",
        )

    def page_24():
        """让各仓位共用余款，能改善多少"""
        begin(
            "美股  /  整股分配方式",
            "让各仓位共用余款，能改善多少",
            "保持 30 只股票、参考股价和收费相同。先按等额上限分配整股，再尝试分配余款。只有更接近等权目标且资金足够时才增加股数。",
        )
        titleline(190, "01", "1 万美元账户，名义股票仓位的中位数")
        a = result("basket_rounding")["by_capital"]
        z = a["10000"]["aggregates"]

        def stat(k, name):
            return float(z[k][name]["median"])

        for i, (k, label) in enumerate(
            [("1", "最多 1/30"), ("3/2", "最多 1/20"), ("2", "最多 1/15")]
        ):
            y = 237 + 42 * i
            f = stat(k, "notional_pct")
            col = GREEN if i == 1 else (CIN if i == 0 else MOSS)
            text(L, y + 3, label, 11, "B", INK)
            box(L + 94, y - 10, U - 177, 14, GREY)
            box(L + 94, y - 10, (U - 177) * f / 100, 14, col)
            text(R, y + 3, f"{f:.2f}%", 11.7, "K", col, "r")
        para(
            L,
            355,
            "上限含保护价和费用。放宽到 5% 时，11 份预算的股票仓位与最大单股权重均上升。",
            fs=10.5,
            lh=16.8,
            col=SUB,
            end=374,
        )
        titleline(412, "02", "多买几只的代价")
        rows = []
        for k, lab in [("1", "1/30"), ("3/2", "1/20"), ("2", "1/15")]:
            names = stat(k, "slots_with_units")
            rows.append(
                [
                    lab,
                    f"{names:.0f} 只",
                    f"{stat(k, 'total_variation_pct'):.2f}%",
                    f"{stat(k, 'largest_slot_pct'):.2f}%",
                    f"{stat(k, 'cost_bp_capital'):.2f} bp",
                ]
            )
        table(
            448,
            [L + 8, L + 144, L + 269, L + 389, R - 9],
            ["上限", "可买进", "距等权的缺口", "最大单股权重", "建仓开销"],
            rows,
            step=29,
            highlight=2,
            fs=10.9,
        )
        para(
            L,
            574,
            "缺口是所有低于目标的金额之和占本金的比例。股数凑整后有些位置会超配，余钱用完也未必等权。若取消单股上限，1 万美元仍有 5 份连每只买一股的总预算都不够。",
            fs=10.65,
            lh=17.4,
            end=610,
        )
        capnote(
            649,
            "按本金选择下一个问题",
            "5% 上限时，1,000 美元账户可买项数中位数仍只有 1 只。10 万美元每份都能覆盖 30 只。是否值得在每次调仓时补几股，还要看实际换手和费用。",
            79,
        )
        foot(
            [
                ("原始预算", "!spec/basket_budget.json"),
                ("追加登记", "!spec/basket_rounding.json"),
                ("计算方法", "!audit/basket_rounding.py"),
                ("逐档统计", "!evidence/basket_rounding.json"),
            ],
            "各列分别取中位。11 份历史申报、3 档本金、3 种上限，复核了 33 个原算例并增加 66 个预算。只检验整股约束，未改变主规格。",
        )

    def page_25():
        """只差三只没买到，会少多少仓位"""
        begin(
            "美股  /  碎股与成交",
            "只差三只没买到，会少多少仓位",
            "仍取 11 份持仓里的 30 项估值，各项上限回到本金的 1/30，保留约 2% 的保护空间和单边 5 bp 的开销。先把整股和碎股都设为免佣，分清差异来自哪里。",
        )
        fb = result("fractional_budget")["by_capital"]

        def fp(v, k, metric="notional_pct"):
            return float(fb[str(v)]["summary"][k][metric]["median"])

        titleline(190, "01", "按原估值算股票仓位，三档本金的中位数")
        rows = []
        for v in [1000, 10000, 100000]:
            rows.append(
                [f"{v:,}"]
                + [f"{fp(v, k):.2f}%" for k in ("whole", "thousandth", "billionth", "cost_stress")]
            )
        table(
            227,
            [L + 8, L + 160, L + 272, L + 365, R - 8],
            ["本金美元", "整股", "三位小数", "九位小数", "三位并多付 1%"],
            rows,
            step=28,
            highlight=2,
            fs=11.2,
        )
        para(
            L,
            352,
            "按 0.001 股计算，33 份预算都能分到 30 项。若每笔加收 1% 的费用，1,000 美元账户的一次建仓开销中位数从 4.87 升到 101.39 bp。这里只是成本压力假设。",
            fs=10.6,
            lh=17.2,
            end=392,
        )
        titleline(427, "02", "1 万美元，27 项可买碎股，余下三项怎么办")
        for i, (k, lab) in enumerate(
            [("whole_fallback", "余下三项只能按整股"), ("unfilled", "余下三项完全未成交")]
        ):
            lo = fp(10000, k, "lowest_at_27_pct")
            hi = fp(10000, k, "highest_at_27_pct")
            y = 472 + 49 * i
            text(L, y, lab, 11.1, "B", INK)
            text(R, y, f"{lo:.2f}%  –  {hi:.2f}%", 11.1, "K", GREEN if not i else CIN, "r")
            box(L + 154, y - 7, 214, 5, GREY)
            box(
                L + 154 + (lo - 85) * 214 / 15,
                y - 7,
                max(1.5, (hi - lo) * 214 / 15),
                5,
                GREEN if not i else CIN,
            )
            for s in (lo, hi):
                box(L + 153.4 + (s - 85) * 214 / 15, y - 10, 1.3, 11, GREEN if not i else CIN)
        for a in [85, 90, 95, 100]:
            text(L + 154 + (a - 85) * 214 / 15, 545, str(a) + "%", 8.6, "N", SUB, "c")
        para(
            L,
            577,
            "穷尽边界的算法只需要比较每项增量。先算每份持仓在所有可能名单中的最高与最低仓位，再对两端分别取中位。能退回整股时，缺少的是高价股还是低价股，影响很大。",
            fs=10.5,
            lh=17.3,
            end=612,
        )
        capnote(
            646,
            "碎股要单独验证委托时间与成交",
            "Fidelity 对含碎股的订单有执行时点和价格裁量。Alpaca 的美元碎股不支持开盘竞价指令。需取得当时逐股资格和常规时段报价，同一时点比较碎股与整股。",
            80,
            True,
        )
        foot(
            [
                ("SEC 说明", "datus"),
                ("Fidelity", "fidefrac"),
                ("Alpaca 订单", "alpauct"),
                ("追加登记", "!spec/fractional_budget.json"),
                ("边界算法", "!audit/fractional_budget.py"),
                ("完整结果", "!evidence/fractional_budget.json"),
            ],
            "采用一美元最低碎股买单。33 项对照和 99 项新增预算，复核 3,960 个数量和 4,092 个区间端点。不含历史交易与实际成交。",
        )

    def page_26():
        """十万美元还要处理不足百股的单吗"""
        begin(
            "美股  /  小单与竞价量",
            "十万美元还要处理不足百股的单吗",
            "沿用同一批动量基金价格，11 份原始披露各取 30 项。按每项最多三十分之一本金、2% 保护幅度和 C0 费用核对整股数量。",
        )
        titleline(190, "01", "只要 16 股，仍需要了解竞价深度")
        bkdata = result("basket_activity")
        bks = bkdata["pooled"]["budgets"]
        bkrows = []
        for capital in (1000, 10000, 100000):
            v = bks[str(capital)]
            size = v["orders_by_size"]
            assert not size["round"]
            bkrows.append(
                [
                    f"{capital:,}",
                    str(size["zero"]),
                    str(size["odd"]),
                    str(size["mixed"]),
                    str(int(float(v["positive_share_counts"]["median"]))),
                    f"{float(v['auction_shares_required_at_point_one_percent']['median']):,.0f}",
                ]
            )
        table(
            227,
            [L + 8, L + 124, L + 204, L + 286, L + 383, R - 8],
            ["本金美元", "买不到", "1 至 99 股", "至少百股", "可买股数中位", "所需竞价量中位"],
            bkrows,
            27,
            2,
        )
        para(
            L,
            355,
            "最后两列只在能买到整股时计算。若一笔委托不超过竞价股数的千分之一，16 股需要至少 16,000 股的竞价量。最大的 480 股需要 480,000 股。",
            fs=10.6,
            lh=17,
            end=398,
        )
        titleline(426, "02", "假设可用量缩小，哪些数量需要复核")
        v = bks["100000"]["activity"]["over_one_thousandth_at_percent_of_mean"]
        for i, (name, pk) in enumerate(
            [("全部日间均量", "100"), ("均量的十分之一", "10"), ("均量的百分之一", "1")]
        ):
            x = L + ((U + 9) / 3) * i
            box(x, 449, (U - 18) / 3, 82, LIGHT if i != 2 else PINE)
            text(x + 11, 473, name, 10.5, "B", GREEN if i != 2 else GOLD)
            text(x + 11, 512, str(v[pk]) + " / 250", 20, "G", GREEN if i != 2 else WHITE)
        para(
            L,
            558,
            "数字为 10 万美元样例中，预留股数超过假设可用量千分之一的项数。同一代码同一日期只保留一次，剩 224 项，三档分别为 0、3、132。",
            fs=10.75,
            lh=17.6,
            end=601,
        )
        capnote(
            625,
            "日间统计无法证明开盘成交",
            "250 项可对应到完整的 20 天股数。其余 80 项有 30 项超出资料窗口，40 项缺有效标识，10 项缺对应成交记录。真实竞价量未知。",
            95,
            True,
        )
        foot(
            [
                ("规模规则", "!spec/basket_activity.json"),
                ("数据与方法", "secmethod"),
                ("复算", "!evidence/basket_activity.json"),
                ("交叠检查", "!spec/basket_overlap.json"),
            ],
            "成交量分母采用 SEC 统计覆盖的日间量。多个窗口持股重叠。后两档纯属压力假设，不能当作拒单率。所有披露均晚于观察日。",
        )

    def page_27():
        """买三只行业 ETF，能分散多少持仓"""
        begin(
            "美股  /  行业基金",
            "买三只行业 ETF，能分散多少持仓",
            "在 2019 年末，一家信托的 11 只行业 ETF 持有 505 个股类，恰好覆盖 SPY 的同期持股。任选三只等配，就有 165 种组合。没有按业绩挑选。",
        )
        sx = result("sector_snapshot")
        comp = sx["concentration"]
        assert comp["triple_count"] == 165 and comp["above_5pct"] == 155
        titleline(190, "01", "假设可精确分配，同样的股票会有不同的权重")
        rows = []
        for k, lab in [
            ("spy", "SPY"),
            ("equal_sectors", "全行业等配"),
            ("sectors_at_spy_weights_diagnostic", "按 SPY 行业配比"),
            ("equal_triples", "三行业等配"),
        ]:

            def sv(name, k=k):
                v = comp[k][name]
                return float(v["median"] if isinstance(v, dict) else v)

            rows.append(
                [
                    lab,
                    f"{sv('classes'):.0f}",
                    f"{sv('effective_classes'):.1f}",
                    f"{sv('largest_pct'):.2f}%",
                    f"{sv('top_five_pct'):.2f}%",
                    f"{sv('active_share_vs_spy_pct'):.2f}%",
                ]
            )
        table(
            227,
            [L + 8, L + 165, L + 245, L + 319, L + 398, R - 8],
            ["组合", "股类数", "有效数", "最大一项", "前五项", "与 SPY 权重差"],
            rows,
            step=28,
            highlight=3,
            fs=10.7,
        )
        para(
            L,
            379,
            "仅计算普通股多头。有效数是权重平方和的倒数，用来衡量持仓集中度。权重差取各项绝对差之和的一半。三行业一行取各列中位数，155 组的最大单一股类超过 5%。",
            fs=10.75,
            lh=17.5,
            end=417,
        )
        titleline(446, "02", "1,000 美元，限整份时能买进多少")
        z = sx["static_budgets"]["filing"]["1000"]
        for i, (k, lab) in enumerate(
            [("spy", "一只 SPY"), ("equal_sectors", "11 个行业"), ("equal_triples", "三个行业")]
        ):
            y = 486 + i * 32

            def amount(name, k=k):
                v = z[k][name]
                return float(v["median"] if isinstance(v, dict) else v)

            n = amount("notional_pct")
            col = MOSS if i == 0 else (CIN if i == 1 else GREEN)
            text(L, y, lab, 10.8, "B", INK)
            box(L + 86, y - 10, U - 230, 11, GREY)
            box(L + 86, y - 10, (U - 230) * n / 100, 11, col)
            text(R - 76, y, f"{n:.2f}%", 11.1, "K", col, "r")
            text(R, y, f"{amount('cost_bp_capital'):.2f} bp", 10.35, "N", SUB, "r")
        para(
            L,
            582,
            "条长是基金市值占本金的比例，右侧为一次建仓开销占本金的基点数。11 只中只能买进 8 只。三只一组都放得下，仓位中位数 88.77%，开销约为一只 SPY 的 2.3 倍。",
            fs=10.75,
            lh=17.5,
            end=621,
        )
        capnote(
            648,
            "保留行业对照，先检验个股动量的来源",
            "行业内权重也会影响结果。用当时的行业分类区分行业配置与个股选择，再判断小账户多承担的行业风险和成本有没有补偿。持仓报告晚 59 天提交，只用于事后核对。",
            79,
        )
        foot(
            [
                ("历史名册", "@series_2019"),
                ("SPY 原报", "@nport_spy_2019-12-31"),
                ("行业证据", "indus"),
                ("权重差", "sx_ass"),
                ("识别补查", "!spec/sector_identifiers.json"),
                ("预算结果", "!evidence/sector_snapshot.json"),
            ],
            "申报估值仅作参考。预算按基金数量等分，限价预留约 2%，扣示例佣金与单边 5 个基点。未计持有成本、税费与退出。",
        )

    def page_28():
        """股息栏里的数字，单位一定是美元吗"""
        begin(
            "美股  /  行业变更",
            "股息栏里的数字，单位一定是美元吗",
            "2016 年 9 月，金融基金 XLF 分派的是房地产基金 XLRE。发行人的历史工作簿把这个数字列在美元股息一栏。基金年报才给出了明确单位。",
        )
        sx2 = result("sector_transition")
        event = sx2["in_kind"]
        assert event["same_numeral"] and event["XLRE_per_XLF"] == "0.139146"
        titleline(190, "01", "每份 XLF 应收 0.139146 份 XLRE")
        rows = [
            [key + " 份", v["entitlement"], str(v["integer_part"]), v["fraction"]]
            for key, v in event["theoretical_units"].items()
        ]
        table(
            227,
            [L + 8, L + 226, L + 363, R - 8],
            ["合资格的 XLF", "理论应收 XLRE", "整数部分", "零头"],
            rows,
            step=28,
            highlight=1,
            fs=11.2,
        )
        para(
            L,
            352,
            "9 月 16 日宣告，19 日除权，21 日登记，22 日由基金支付。零头能否保留、折现款和券商入账时间仍待核实。直接按美元入账，既增加了账面现金，又漏掉了房地产持仓。",
            fs=10.6,
            lh=17.2,
            end=392,
        )
        titleline(425, "02", "同样有 11 只基金，底层重叠会改变")
        rows = []
        for d, cases in sx2["schedules"].items():
            z = cases["full_name"]
            rows.append(
                [
                    d,
                    str(z["lines"]),
                    str(z["distinct"]),
                    str(z["multiple"]),
                    str(z["positive_pairs"]) + " / 55",
                ]
            )
        table(
            462,
            [L + 8, L + 180, L + 290, L + 389, R - 8],
            ["持仓日", "普通股行数", "不同名称及股类", "重复项", "重合基金对"],
            rows,
            step=26,
            highlight=3,
            fs=10.75,
        )
        para(
            L,
            604,
            "2018 年 6 月底，通信基金 XLC 的 26 个股类都在科技或可选消费基金里。按年报持仓核对，9 月底重合降为零。原始文件迟 57 至 67 天申报，不能提前用于选股。",
            fs=10.55,
            lh=17,
            end=640,
        )
        capnote(
            650,
            "月末换仓也要逐日核对权益",
            "应收证券、可卖持仓和可用现金分开记录。基金退出时也要分清停牌、清算与摘牌。XLFS 在 2016 年 11 月 15 日开盘前停牌，约 21 日汇款，交易所 29 日才提交摘牌文件。",
            78,
        )
        foot(
            [
                ("分配表", "@spy_distributions"),
                ("实物条款", "sx2_20161206"),
                ("清算通知", "sx2_20161014"),
                ("通信调整", "sx2_20180619"),
                ("调整后持仓", "sx2_20181204"),
                ("核查结果", "!evidence/sector_transition.json"),
            ],
            "仅计当期普通股，保留名称标点及股类。181 组同名重复中 13 组的估值区间不交。零头仅作算术分解，未假设兑付方式。",
        )

    def page_29():
        """知道开盘价，能在开盘成交吗"""
        begin(
            "执行验证  /  竞价与历史数据",
            "知道开盘价，能在开盘成交吗",
            "2015 年 8 月 24 日，纽约证券交易所上市的 385 只标普 500 成分股中，54 只的主市场开盘竞价到美东 9:45 或更晚才完成。",
        )
        titleline(190, "01", "同一天的 SPY 有些字段能对上，有些差得很远")
        rows = [
            ["开盘相对前收", "−5.2267%", "−5.23%", "相符"],
            ["最低相对前收", "−7.5216%", "−7.8%", "差异"],
            ["收盘相对前收", "−4.2107%", "−4.2%", "相符"],
            ["日成交股数", "422,467,681", "509,882,000", "差异"],
        ]
        table(
            227,
            [L + 8, L + 232, L + 399, R - 9],
            ["8 月 24 日", "固定示例数据", "SEC 研究", "印刷精度内"],
            rows,
            step=31,
            highlight=3,
        )
        para(
            L,
            388,
            "固定文件成交量少约 17.14%。来源可能覆盖不同的时段、场所和成交条件。即使开盘价格相符，仍没有队列、路由、停牌和可成交数量的证据。",
            fs=10.6,
            lh=17.2,
            col=SUB,
            end=409,
        )
        titleline(444, "02", "每月检查一次也会遇到数据版本差异")
        box(L, 465, 145, 86, PINE)
        text(L + 72.5, 502, "37 / 241", 23, "G", WHITE, "c")
        text(L + 72.5, 532, "组跨月价格有差异", 10.1, "B", GOLD, "c")
        para(
            L + 163,
            482,
            "比较两个版本的 SPY 月末收盘和次月首个开盘，任一相差至少 5 基点即计入。33 组收盘价有差异，11 组开盘价有差异，其中 7 组的两项价格都不同。",
            w=U - 163,
            fs=10.9,
            lh=17.7,
            end=537,
        )
        para(
            L,
            583,
            "2000 年起至 2020 年 3 月 9 日，242 个跨月边界中有一组缺价格。差别属于数据质量问题，不能计成滑点，也不能直接认定新版本正确。",
            fs=10.6,
            lh=17.2,
            col=SUB,
            end=606,
        )
        capnote(
            631,
            "执行门槛",
            "必须确定当日主上市地、订单资格与截止时点，交叉核对竞价量价。卖单未成交或款项未交收时，不能拿预期卖出款给买单垫资。达不到门槛就单列延迟或未成交。",
            92,
            True,
        )
        foot(
            [
                ("SEC 原始研究", "usvol2015"),
                ("价格样本", "@bars_spy"),
                ("版本预登记", "!spec/vintage_price_clock.json"),
                ("版本复算", "!audit/vintage_prices.py"),
                ("压力核查", "!audit/stress.py"),
                ("成交规则", "!DATA.md"),
            ],
            "第一部分有意挑选异常交易日，不能据此估计常态。第二部分的版本差不代表实际交易费，也没有检查哪一版策略收益更高。",
        )

    def page_30():
        """重试时，只改限价会多占多少钱"""
        begin(
            "执行验证  /  改价与股数",
            "重试时，只改限价会多占多少钱",
            "用前收盘上方 2% 作为买入上限，向下取整到美分。假设每次独立用 1 万美元，预留示例固定佣金及 5 个基点。只核对价格条件。",
        )
        titleline(190, "01", "2008 年 10 月，重新报价后少了 11 股的预算")
        limdata = result("limit_clock")["files"]["bars_spy"]
        assert (
            limdata["daily"]["size_under_new_cap"]["10000"]["maximum_extra_reserve_usd"]
            == "1097.065260"
        )
        table(
            227,
            [L + 8, L + 156, L + 257, L + 375, R - 8],
            ["观察日", "开盘字段", "收盘字段", "收盘后定的上限", "可预留股数"],
            [
                ["10 月 10 日", "87.07", "90.45", "92.25", "108"],
                ["10 月 13 日", "93.95", "100.68", "102.69", "97"],
                ["10 月 14 日", "104.66", "99.91", "101.90", "98"],
            ],
            27,
            3,
        )
        para(
            L,
            365,
            "周一开盘高过周五设定的 92.25 美元。周一收盘后若把上限改到 102.69 美元，却仍按 108 股预留，合计需要 11,097.07 美元。周二开盘又高过了新上限。",
            fs=10.7,
            lh=17.4,
            end=408,
        )
        titleline(438, "02", "2000–2011 年，三个检查日历的重叠样本")
        lrows = []
        for mode, lab in [("daily", "每天"), ("week_end", "每周"), ("month_end", "每月")]:
            zlim = limdata[mode]
            zz = zlim["first"]["above"]
            lrows.append(
                [
                    lab,
                    f"{sum(zlim['first'].values()):,}",
                    str(zz),
                    str(zlim["above_then_second_below_new"]) if zz else "—",
                    str(zlim["size_under_new_cap"]["10000"]["smaller"]) if zz else "—",
                ]
            )
        table(
            473,
            [L + 8, L + 136, L + 247, L + 391, R - 8],
            ["检查", "首次开盘", "越过上限", "次日低于新上限", "改价需减量"],
            lrows,
            26,
            3,
        )
        para(
            L,
            601,
            "最后两列均取首日越限的日期。33 次中有 13 次出现在 2008 年。未检验哪天真有买入信号。",
            fs=10.25,
            lh=16,
            end=621,
        )
        capnote(
            641,
            "重新报价之前先核对原委托",
            "先确认原单状态，扣除已成交的数量，核清可用现金。根据新的价格和费用重算股数。",
            88,
            True,
        )
        foot(
            [
                ("价格样本", "@bars_spy"),
                ("方案", "!spec/limit_clock.json"),
                ("复算", "!evidence/limit_clock.json"),
                ("费用与数量", "!audit/affordability.py"),
            ],
            "开盘为日线字段，不能当作一定可得的竞价。旧版样本的判断略有差异。未确认早期报价档位、部分成交或订单时效。",
        )

    def page_31():
        """一条日线无法回答所有问题"""
        begin(
            "数据质量  /  信息时点",
            "一条日线无法回答所有问题",
            "要能回答当时能知道什么、持有的究竟是哪只证券、哪一天可动用现金。下列情况已经改变数据验收方案。",
        )
        titleline(190, "01", "同一会计年度，先后出现不同的净利润")
        text(L, 216, "微软 2016 财年，单位为亿美元。日期按 SEC 受理日，间隔示意。", 10.2, "R", SUB)
        xx = [L + 7, L + 183, L + 351]
        line(xx[0], 262, R, 262, RULE, 1.6)
        for i, (d, n, t) in enumerate(
            [
                ("2016.07.19", "167.98", "8-K 业绩附件给出原报值"),
                ("2017.08.02", "+37.41", "10-K 披露收入准则影响"),
                ("2017.08.03", "205.39", "8-K 附件披露重列数字"),
            ]
        ):
            x = xx[i]
            dot(x, 262, 4.4, GREEN if i != 1 else CIN)
            text(x - 4, 247, d, 9.9, "N", SUB)
            text(x - 4, 293, n, 18, "G", GREEN if i != 1 else CIN)
            text(x - 4, 314, t, 10.05, "R", INK)
        para(
            L,
            345,
            "2016 年的年报比业绩附件晚 9 天。只查最新年报会提前看见重列值，只按年报又可能错过首发。必须分别记录受理、公开、收到和处理完成时刻。",
            fs=10.95,
            lh=17.5,
            end=364,
        )
        line(L, 385, R, 385)
        titleline(419, "02", "三个会阻止正式核算的问题")
        labelrow(
            448,
            "旧代码与缺口",
            "1999 年 3 月至 2021 年 3 月，所查 QQQ 日线样本缺 1,588 日，恰好覆盖旧代码 QQQQ 区间。个别年份完整无法证明长窗连续。",
            space=95,
            stop=478,
        )
        line(L, 487, R, 487)
        labelrow(
            511,
            "分派与现金",
            "SPY 有一笔付款日早于登记日。71 个候选日中有 16 个符合年报精度。核对再投资增发后也没有固定时差，不能据此推算到账日。",
            space=95,
            stop=546,
        )
        line(L, 551, R, 551)
        labelrow(
            575,
            "退市与并购",
            "旧 GCI 的 100 股换 625 美元、54 股新股和 0.27 股的折现金。Hertz 重整中 10 份权证到期日字段均与脚注相差一年。不能用最后股价自动退出。",
            space=95,
            stop=612,
        )
        capnote(
            633,
            "何时考虑付费数据",
            "先验免费样本和历史事件。若仍缺关键字段，再评估 Sharadar Prices 等来源。年费 299 美元若由一个账户全额承担，相当于三档本金的 29.9%、2.99%、0.299%。",
            89,
            True,
        )
        foot(
            [
                ("微软原件", "ms16k8ex"),
                ("重列附件", "ms17k8ex"),
                ("SPY 分派", "@spy_distributions"),
                ("份额复核", "!spec/reinvestment.json"),
                ("并购条款", "@gci_contract"),
                ("重整核对", "!audit/reorganization.py"),
                ("来源与许可", "!DATA.md"),
            ],
            "数据年费为查阅时全历史方案示例。研究共用开支与策略持续运行成本分列。尚未订购，也未验证商业库覆盖。",
        )

    def page_32():
        """财报已公开，为什么今天还不能用"""
        begin(
            "数据质量  /  版本控制",
            "财报已公开，为什么今天还不能用",
            "用一份虚构的 2010 年三季度报告检验程序。每次取纽约时间 23:30 前已经公开、收到、校验完毕的数据，时间相等也留到下一次。",
        )
        titleline(190, "01", "同一个季度，回看七次会得到不同答案")
        asq = result("asof_fixture")
        asitems = [
            "周五收盘后公开，但本地尚未收到",
            "周一收到，09:05 完成校验",
            "修订在手，恰好 23:30 才校验完",
            "修订已生效，旧版迟到不能顶替",
            "无新披露，沿用修订值",
            "报告被撤回，旧值也不再使用",
            "月底仍未恢复",
        ]
        asstates = {"unseen": "未到", "available": "可用", "pending": "等待", "withdrawn": "撤回"}
        asrows = []
        for item, detail in zip(asq["cuts"], asitems, strict=True):
            asrows.append(
                [
                    item["decision"][5:10].replace("-", " / "),
                    detail,
                    asstates[item["status"]],
                    item["value"] or "—",
                ]
            )
        table(
            227,
            [L + 8, L + 92, R - 91, R - 8],
            ["月 / 日", "信息状态", "处理", "读取值"],
            asrows,
            30,
            3,
            1,
            10.8,
        )
        para(
            L,
            477,
            "月末两次都取不到值。每周五检查会在 11 月 12 日首次得到 73。日检能在 11 月 1 日读取 95，11 月 8 日读取 73。检查更频繁也不意味着必须下单。",
            fs=10.6,
            lh=17,
            end=518,
        )
        titleline(554, "02", "预测模型也不能提前看到答案")
        para(
            L,
            582,
            "再设置五个跨年度训练用例。只有结果在边界前完结，且在训练前已经验证的一个样例通过。跨期、卡在截止时刻或事后补录的都被拦下。",
            fs=10.6,
            lh=17,
            end=624,
        )
        capnote(
            638,
            "程序可以拒绝错误输入，真实到达时间还要另查",
            "4 条记录的 24 种顺序各查 7 次，共 168 次，只有 72 次读取数值。仍需独立核实供应商的历史版本、接收日志以及实盘时区。",
            86,
            True,
        )
        foot(
            [
                ("合成输入", "!spec/asof_fixture.json"),
                ("版本选择", "!audit/asof.py"),
                ("读值记录", "!evidence/asof_fixture.json"),
                ("测试程序", "!audit/asof_fixture.py"),
            ],
            "日期与数值均为虚构示例。跨越美国夏令时切换，实际比较统一用 UTC。未读入任何公司的真实终检期收益。",
        )

    def page_33():
        """单日价格准确，历史有多完整"""
        begin(
            "数据质量  /  个股覆盖",
            "单日价格准确，历史有多完整",
            "同一份交割失败记录可以核对基金估值。若拿它补股票日线，能留下多少可研究的证券？先检查六个季末，再换一种标识重查。",
        )
        titleline(190, "01", "按历史代码核查，先尽量保留有记录的股票")
        panel = result("panel_coverage")
        psrows = []
        for dk, v in sorted(panel["quarter_ends"].items()):
            pp = v["loose"]
            kt = "at_least_55_joint_with_final_and_both_endpoints"
            psrows.append(
                [
                    dk[:7],
                    f"{pp['keys']:,}",
                    str(int(pp["median_price_days"])),
                    str(pp["at_least_55_joint"]),
                    str(pp[kt]),
                    str(v["strict"][kt]),
                ]
            )
        table(
            227,
            [L + 8, L + 137, L + 230, L + 314, L + 397, R - 8],
            ["季末", "活跃代码", "有价中位天数", "同日 ≥55 天", "再要端点", "再删冲突"],
            psrows,
            24,
            5,
        )
        para(
            L,
            397,
            "过去 60 天中，末日和至少 55 天要有交易指标。同日有参考价也满足 55 天后，再要求末日、上月末和去年同月末有价。最后一列还剔除重复、同名异股等已知冲突。",
            fs=10.7,
            lh=17.4,
            end=440,
        )
        titleline(465, "02", "回到 2019 年末，按基金申报的证券标识查价")
        pfrows = []
        for fk in ["spy", "voo", "vti"]:
            pv = panel["fund_anchors"][fk]
            pxp = pv["unique_key_coverage"]
            pmp = pv["mark_consistency"]
            pfrows.append(
                [
                    fk.upper(),
                    f"{pxp['keys']:,}",
                    f"{pmp['within_one_cent']} / {pmp['usable_mark_and_reference']}",
                    str(pxp["at_least_55"]),
                    str(pxp["at_least_55_with_final_and_both_endpoints"]),
                ]
            )
        table(
            500,
            [L + 8, L + 134, L + 277, L + 387, R - 8],
            ["基金", "有效标识", "末日误差 ≤1 美分 / 可比", "有价 ≥55 天", "再要端点"],
            pfrows,
            25,
            4,
        )
        capnote(
            625,
            "保留局部对账的用途，放弃用它单独建股票池",
            "交割失败才可能留下记录，未见价格的日期也可能有大量成交。若只买记录齐全的股票，交割异常就成了隐含的选股条件。",
            96,
            True,
        )
        foot(
            [
                ("SEC 交割数据", "secftd"),
                ("交易指标", "secind"),
                ("核查方案", "!spec/panel_coverage.json"),
                ("明细", "!evidence/panel_coverage.json"),
                ("原始申报", "@nport_spy_2019-12-31_index"),
            ],
            "基金申报晚 59 天，第二张表只看价格，不再要求交易指标。交割日回指前一交易日。未检验公司行为或进行选股。",
        )

    def page_34():
        """等退市通知再卖，还来得及吗"""
        begin(
            "执行验证  /  退市和并购",
            "等退市通知再卖，还来得及吗",
            "从 2019 年第四季度的交易所撤销上市申报中，预先选定 24 份。用此前已经申报的财报封面锁定 17 个原股票代码。其余 7 份不补抽。",
        )
        zexit = result("removal")["summary"]
        assert zexit["notice_clock"]["observed"]["accepted"] == {
            "at_or_after_close": 3,
            "later_day": 14,
        }
        titleline(190, "01", "交易所通知何时被 SEC 接收")
        para(
            L,
            216,
            "对照 SEC 样本最后一次记录到成交的日期。该季度共 64 个交易日。",
            fs=10.1,
            col=SUB,
            end=224,
        )
        for j in range(17):
            step = (U + 5) / 17
            x = L + j * step
            box(x, 236, step - 5, 24, GREEN if j < 14 else CIN)
        text(L, 288, "14 份在之后才收到", 12.15, "B", GREEN)
        text(R, 288, "3 份在当日收市后", 12.15, "B", CIN, "r")
        para(
            L,
            318,
            "其中一份在 11 月 29 日 13:39 被接收，当天已于 13:00 提前收市。若只检查日期，或默认 16:00 才收市，就会错误地留下卖出机会。",
            fs=10.9,
            lh=17.2,
            end=339,
        )
        line(L, 360, R, 360)
        titleline(392, "02", "若早一点查公司公告，结果会改变吗")
        text(L, 420, "Old Line 银行并购案例    /    2019 年，按纽约时间，间隔示意", 10.05, "B", SUB)
        xx = [L + 6, L + 132, L + 261, L + 398]
        line(xx[0], 471, R, 471, RULE, 1.3)
        for j, (d, a, t) in enumerate(
            [
                ("11 月 15 日", "公司披露审批", "预计 22 日交割"),
                ("11 月 18 日", "日检、周检之后", "样本仍有成交"),
                ("11 月 22 日", "最后见成交记录", "17:06 接收通知"),
                ("12 月 2 日", "月检之后", "此时已无成交记录"),
            ]
        ):
            x = xx[j]
            co = GREEN if j < 2 else CIN
            dot(x, 471, 4, co)
            text(x - 4, 456, d, 10.45, "B", co)
            text(x - 4, 495, a, 10.55, "B", INK)
            text(x - 4, 513, t, 10.15, "R", SUB)
        para(
            L,
            551,
            "这是一条仍有条件的预计交割消息。在能核对到原代码的 15 份邻近 8-K 中，只有这一例在日检或周检的下个计划日仍有成交记录。另有 12 份报告并购已经完成，均在样本最后录到成交的日期之后收到。",
            fs=10.93,
            lh=17.35,
            end=591,
        )
        capnote(
            627,
            "每月选股，也要逐日跟踪持仓事件",
            "更早的公告、交易所停牌、换股生效和款项到账分开处理。无法卖出的持仓继续入账。没有证据支持按最后一个收盘价统一退出。",
            94,
            True,
        )
        foot(
            [
                ("申报样本", "!evidence/removal_frame.json"),
                ("早期封面", "!evidence/removal_links.json"),
                ("Old Line 8-K", "rm01event"),
                ("ORIT 接收时刻", "rm19noticeidx"),
                ("成交统计说明", "secmethod"),
                ("核查记录", "!evidence/removal.json"),
            ],
            "检查截点为纽约时间 23:30。MIDAS 覆盖有限，无法证明末次可交易日或实际可成交。下一计划日跨季者不判为错过。",
        )

    def page_35():
        """看到买入申报，最早何时能跟进"""
        begin(
            "事件研究  /  董事与高管申报",
            "看到买入申报，最早何时能跟进",
            "对照 2019 年第四季的 34,311 份原始 Form 4 和申报索引。筛出 1,615 份单人申报、直接持有、交易代码为 P 的普通股买入记录。P 也包括私下购买。",
        )
        titleline(190, "01", "从最后一笔符合条件的交易，到外部人下一次可能买入")
        table(
            230,
            [L + 8, L + 180, L + 290, L + 380, R - 8],
            ["检查日历", "中位交易日", "第 90 百分位", "五日内", "消息迟一天后"],
            [
                ["逐日", "2", "3", "96.53%", "95.29%"],
                ["每周末次交易日", "4", "6", "75.11%", "59.07%"],
                ["每月末次交易日", "12", "21", "15.05%", "12.45%"],
            ],
            step=29,
            highlight=1,
            fs=11.2,
        )
        para(
            L,
            356,
            "假设申报日晚上可读，按各自日历检查，最早到下个正常开盘。末列把可读日期再延后一个交易日，重新计算五日内能否跟进。没有估计信息能持续几天。",
            fs=10.6,
            lh=17.2,
            end=392,
        )
        titleline(423, "02", "逐月各抽 32 份，查看受理时刻和附注")
        labelrow(
            463,
            "54 / 96",
            "在计划收盘后才受理。美东 17:30 截止并预留一小时接收和处理，逐日检查有 43 份推迟，每周检查有 7 份错过当周。若改到 22:00，分别为 1 和 0 份。",
            space=92,
            stop=510,
        )
        line(L, 519, R, 519)
        labelrow(
            550,
            "84 / 96",
            "附注无法确定购买渠道。能确认的有 1 份公开市场买入、6 份配售、3 份购股或再投资等计划、2 份其他安排。另选 24 份含特定字样的报告单独检查。",
            space=92,
            stop=596,
        )
        capnote(
            632,
            "同一家公司出现多份申报，不一定有多人买入",
            "在月末汇总的 343 组多份申报中，有 91 组只涉及一人。后续须用申报人标识去重，核对每笔交易的附注，等足够多的报告公开才计为多人买入。暂不据此下单。",
            92,
            True,
        )
        foot(
            [
                ("填报说明", "insf4"),
                ("公开市场", "insfile_month_12_07"),
                ("IPO 配售", "insfile_month_11_07"),
                ("交易与附注冲突", "insfile_month_11_18"),
                ("补充时钟", "!spec/ownership_cutoff.json"),
                ("数据核查", "!evidence/ownership.json"),
            ],
            "受理时刻不保证已经传播。处理时长是事后补充设定。1,615 份中 450 份未在当日的市场统计中找到同代码股票。",
        )

    def page_36():
        """只选有毛利数据的企业，会选中谁"""
        begin(
            "基本面  /  可复核性",
            "只选有毛利数据的企业，会选中谁",
            "毛利除以总资产是一条与价格动量不同的线索。先核实能不能从当时的财报取得会计口径一致的数字，再讨论对股价的预测。",
        )
        titleline(190, "01", "申报中能直接取得毛利和正总资产的比例")
        para(
            L,
            215,
            "2019 年首季申报，统计期末标签为 2018 年 12 月。按预定规则所得 2,451 份单主体年报，991 份有可直接计算的字段。按申报行业代码 SIC 分组，覆盖率差异明显。",
            fs=10.6,
            lh=16.5,
            col=SUB,
            end=234,
        )
        q = ev["gross_profit_data"]
        agg = q["files"]["edgar_fsd"]["aggregates"]
        base_share = agg["direct"] / agg["n"]
        x0 = L + 100
        span = 225
        mid = x0 + span * base_share / 0.60
        for idx, (sic, a) in enumerate(q["by_sic"].items()):
            if not a["n"]:
                continue
            y = 273 + idx * 26
            text(L, y, sic, 10, "N", SUB)
            box(x0, y - 8, span, 8, GREY)
            fraction = a["direct"] / a["n"]
            box(x0, y - 8, span * fraction / 0.60, 8, GREEN if fraction >= base_share else CIN)
            text(L + 390, y, f"{fraction:.1%}", 10.6, "K", INK, "r")
            text(R - 2, y, f"{a['direct']:,} / {a['n']:,}", 10.2, "I", SUB, "r")
        line(mid, 259, mid, 384, INK, 1, 2.4)
        text(mid, 404, "合计 40.4%", 9.7, "B", SUB, "c")
        para(
            L,
            434,
            "把缺失当成零或只分析能取到数的公司，都会改变行业暴露。另有 438 家只能做“收入减成本”试算，可能漏掉减值、补助或重组等单列项目。",
            fs=10.6,
            lh=17.1,
            end=455,
        )
        titleline(496, "02", "同一年的毛利还会因后来重列而变化")
        text(
            L,
            521,
            "两版都可直接计算的 869 家中，54 家的毛利 / 资产相差超过一个百分点。",
            10.7,
            "R",
            SUB,
        )
        table(
            552,
            [L + 8, L + 209, L + 339, R - 8],
            ["公司", "原报 2018 年", "次年对比列", "原因"],
            [
                ["Bel Fuse", "24.75%", "31.40%", "研发费用改列"],
                ["Talend", "70.66%", "71.96%", "收入确认更正"],
                ["FARO", "45.11%", "43.76%", "折旧摊销重新分摊"],
            ],
            step=24,
            fs=10.5,
        )
        capnote(
            650,
            "保留原始披露，暂缓用这个指标选股",
            "固定抽取 15 家、18 份年报，63 个金额都能从公开报表和 XBRL 对回。同一数字可以正确抄录，却无法跨公司直接比较。保留简单净利润指标作未来对照。",
            76,
        )
        foot(
            [
                ("原作者工作稿", "gp"),
                ("分母与口径", "gpb1"),
                ("SEC 数据范围", "secFSD"),
                ("Bel Fuse", "@gp_729580_20_10k"),
                ("Talend", "@gp_1668105_20_10k"),
                ("FARO", "@gp_917491_20_10k"),
                ("核查程序", "!audit/profit_review.py"),
            ],
            "已排除 SIC 首位为 6 和缺有效分类的记录。最末号段无样本。覆盖率针对这批申报，不能推断所有上市公司。",
        )

    def page_37():
        """同一个月末，为什么差了一天"""
        begin(
            "基本面  /  经营租赁上表",
            "同一个月末，为什么差了一天",
            "租赁准则改变后，同一份年报可能列出上年最后一天和新年第一天的资产。美国证监会的报表汇编把这两天都标为上年 12 月底。",
        )
        agfile = result("asset_dates")
        agdates = agfile["strata"]["positive"]["previous"]["lease_dates_vs_assets"]
        assert agdates == {"next_day": 17, "same": 2, "other": 1}
        assert agfile["observations"]["0001673985-20-000009"]["previous"]["lease_dates"] == [
            "2019-01-01"
        ]
        titleline(190, "01", "AdvanSix 在 2019 年 1 月 1 日把经营租赁计入总资产")
        agbase, agadd, agend = 1034626, 117921, 1235969
        agopen = agbase + agadd
        for i, (date1, v, cap) in enumerate(
            [
                ("2018.12.31", agbase, "上年末"),
                ("2019.01.01", agopen, "新规生效后"),
                ("2019.12.31", agend, "本年末"),
            ]
        ):
            y = 233 + 39 * i
            text(L, y, date1, 10.1, "N", SUB)
            text(L + 79, y, cap, 10.0, "B", INK)
            a = agbase * 253 / 1300000
            x = L + 157
            box(x, y - 12, a, 14, MOSS)
            if v > agbase:
                box(x + a, y - 12, agadd * 253 / 1300000, 14, GOLD)
            if v > agopen:
                box(
                    x + a + agadd * 253 / 1300000, y - 12, (agend - agopen) * 253 / 1300000, 14, CIN
                )
            text(R - 4, y, f"{v / 1000:,.3f}", 10.6, "K", INK, "r")
        para(
            L,
            346,
            "单位为百万美元。金色部分是过渡表明确给出的 117.921，砖红色部分是采用新规后到年末的增长。三行使用相同刻度。",
            fs=10.4,
            lh=16.5,
            col=SUB,
            end=373,
        )
        for j, (cap, b) in enumerate(
            [("按年末对年末计算", agbase), ("从过渡后的年初算起", agopen)]
        ):
            x = L + j * (U + 10) / 2
            text(x, 432, f"{agend / b - 1:.2%}", 24, "B", GREEN if j else INK)
            text(x + 100, 429, cap, 10.6, "B", SUB)
        line(L, 456, R, 456)
        titleline(492, "02", "有上期正租赁余额的 20 份报告，日期能对上吗")
        para(
            L,
            525,
            "从 2019 财年可见上期正租赁余额、且低于所配总资产的报告中，排除早先已抽过的，再固定抽取 20 份。对照原始申报，只有 2 份日期相同，17 份晚一天，1 份晚三天。",
            fs=10.85,
            lh=17.6,
            end=566,
        )
        for i in range(20):
            box(
                L + i * (U + 3) / 20,
                583,
                (U + 3) / 20 - 3,
                13,
                GREEN if i < 2 else GOLD if i < 19 else CIN,
            )
        capnote(
            622,
            "先核对原件的日期和过渡表",
            "把首日新确认的资产算成上年末已存在，可能会错误判断公司的扩张幅度。保留原始增长率，仅在报表有明确衔接时增加可比口径。暂缓将资产增长用于选股。",
            95,
            True,
        )
        foot(
            [
                ("AdvanSix 年报", "ag_000167398520000009_doc"),
                ("Dunkin’ 年报", "ag_000135720420000015_doc"),
                ("准则过渡", "agtransition"),
                ("年报样本", "!evidence/asset_growth.json"),
                ("逐项日期", "!evidence/asset_dates.json"),
            ],
            "共核对 50 份申报的原始数据，其中 24 份另读正文。20 份属于特定分层，包含图中的 AdvanSix。不能据此估计全市场差错率。",
        )

    def page_38():
        """用日本市场检验美股结论"""
        begin(
            "美股以外  /  八个市场",
            "用日本市场检验美股结论",
            "国际研究发现，日本的传统价格动量较弱。先固定美国规则，再看它在行为和交易制度不同的市场是否成立。低收益或无法执行都是有用的结果。",
        )
        titleline(190, "01", "东京哪些股票超出单个仓位的预算")
        para(
            L,
            215,
            "2019 年 12 月末东京样本有 3,637 只。每个账户按 30 份均分。下表先比较买一手与买一股的资金需求，再看若按现行零股规则预留涨停价，一股仍超出预算的数量。",
            fs=10.6,
            lh=16.5,
            col=SUB,
            end=233,
        )
        j = ev["tse_dec_2019"]
        rows = []
        for k in ("1000", "10000", "100000"):
            t = j["by_usd"][k]
            cnt = t["lot_over_equal_slot"]
            r = j["current_odd_lot_sensitivity"]["by_usd"][k]
            rows.append(
                [
                    f"{int(k):,}",
                    f"{cnt:,}",
                    f"{t['lot_over_slot_if_one_share_allowed']:,}",
                    f"{r['one_share_with_reservation_too_large']:,}",
                ]
            )
        table(
            262,
            [L + 8, L + 211, L + 348, R - 8],
            ["本金，美元", "按一手 100 股", "按一股参考价", "按一股预留价"],
            rows,
            step=26,
            highlight=3,
        )
        para(
            L,
            375,
            "在 1,000 美元账户预算允许的 2,987 个算例中，原价卖出的佣金中位约为 2.03%。这是把当前 Monex 普通账户零股费率用于旧截面。账户资格和午后成交需另验。",
            fs=10.65,
            lh=17.4,
            end=395,
        )
        titleline(431, "02", "等到美国晚间数据更正，还赶得上当地开盘吗")
        para(
            L,
            456,
            "2000 年初至 2019 年 8 月，以纽约收盘日为准。若美东 23 时 30 分取到数据，再留 30 分钟处理订单，下表列出错过当地随后首次开盘的比例。",
            fs=10.45,
            lh=16.3,
            col=SUB,
            end=476,
        )
        over = ev["overseas_review_clock"]["markets"]
        modes = ("daily", "week_end", "month_end")

        def miss(k, m):
            data = over[k][m]
            return data["23:30_plus_30m"]["miss_first"] / data["us_reviews"]

        rows = [
            [name] + [f"{miss(k, m):.2%}" for m in modes]
            for k, name in [("XTKS", "东京"), ("XHKG", "香港"), ("XASX", "悉尼")]
        ]
        table(
            502,
            [L + 8, L + 215, L + 352, R - 8],
            ["当地市场", "日检 4,947 次", "周检 1,026 次", "月末 236 次"],
            rows,
            step=25,
            highlight=2,
            fs=10.95,
        )
        para(
            L,
            613,
            "其中 993 次周检落在周五，周末给处理留出时间。纽约、多伦多、伦敦、巴黎和德国 Xetra 在同一时点假设下三种频率都能赶上。这里只核时间，不比较收益。",
            fs=10.45,
            lh=16.7,
            end=633,
        )
        capnote(
            651,
            "跨境还要区分参考汇率和实际换汇",
            "约定换 1 万美元，按一份现行外汇费表，手动一次换约 2 美元，拆成 30 笔等额操作约 60 美元，自动转换的汇率调整约合 3 美元。实际资格、报价和交收需另验。",
            76,
        )
        foot(
            [
                ("国际研究", "momint"),
                ("东京月报", "jpxm19"),
                ("零股规则", "monwrule"),
                ("卖出费", "monwfee"),
                ("时区核查", "!audit/overseas.py"),
                ("外汇费", "ibkrfx"),
                ("地区约束", "!DATA.md"),
            ],
            "整手测算未计佣金、汇兑和冲击。时钟情景基于历史开市日历及假设交付时刻，未观测供应商实际延迟。",
        )

    def page_39():
        """每手从千股改成百股，能少花九成吗"""
        begin(
            "美股以外  /  东京的交易单位",
            "每手从千股改成百股，能少花九成吗",
            "若同时把 10 股合为 1 股，新的一手仍代表同样的权益。核对交易所登记的 1,133 项千股改百股变更，448 项整手金额不变，只有 352 项降到原来的十分之一。",
        )
        jp18 = result("japan_transition")
        jpr = jp18["workbook"]["all_effective_october_1"]["new_to_old_lot_notional_ratio"]
        titleline(190, "01", "2018 年 10 月 1 日生效的 133 家公司")
        for i, (k, name, col) in enumerate(
            [
                ("1", "金额不变", PINE),
                ("1/2", "降至一半", GREEN),
                ("1/5", "降至五分之一", CIN),
                ("1/10", "降至十分之一", CIN),
            ]
        ):
            y = 225 + i * 30
            text(L, y, name, 10.8, "R", INK)
            box(L + 103, y - 9, U - 162, 10, GREY)
            box(L + 103, y - 9, (U - 162) * jpr[k] / 60, 10, col)
            text(R - 6, y, f"{jpr[k]} 家", 10.7, "B", col, "r")
        para(
            L,
            347,
            "用每家公司变更前最后的收盘价乘以合股比例，隔离价格涨跌。下面按每个仓位能买一手的公司数比较。最右列是漏算合股而多算的数量。",
            fs=10.6,
            lh=16.95,
            col=SUB,
            end=367,
        )
        titleline(402, "02", "每只限 10 万日元，只改股数会把 29 家算成 115 家")
        rows = []
        for k, v in jp18["effective_october_1"]["budget_jpy"].items():
            rows.append(
                [str(int(k) // 10000) + " 万"]
                + [
                    str(v[h])
                    for h in (
                        "old_lot_within",
                        "rescaled_new_lot_within",
                        "ignoring_splits_within",
                        "false_affordable",
                    )
                ]
            )
        table(
            439,
            [L + 8, L + 167, L + 270, L + 394, R - 8],
            ["预算，日元", "改制前", "改制后", "忽略合股", "误判可买"],
            rows,
            step=28,
            highlight=2,
        )
        para(
            L,
            566,
            "110 家合股公司的交易单位在 9 月 26 日先行变化。9 月报价表在两个价格区间都印了 100 股。新价格有 109 家在 26 日出现，1 家等到 27 日。其余 23 家仅改单位，10 月首次报价未核。",
            fs=10.7,
            lh=17.3,
            end=605,
        )
        capnote(
            637,
            "按月决定是否调仓，也要按日处理公司行为",
            "分别保存公告时间、市场实际换单位日期和法定生效日。先更新持股和未完成委托，再检查可买数量。若日期不确定，暂停下单并核对原件。",
            83,
        )
        foot(
            [
                ("变更清单", "jputarget"),
                ("月报索引", "jpm18list"),
                ("单位说明", "jpu18qa"),
                ("退市表", "jpuout"),
                ("事前约定", "!spec/japan_transition.json"),
                ("核对结果", "!evidence/japan_transition.json"),
            ],
            "只检验交易单位，不计税费、冲击或价格限制。剔除一家名称被截短的公司，三档误判为 85、37 和 8。",
        )

    def page_40():
        """一股买得起，也可能建不了仓"""
        begin(
            "美股以外  /  澳大利亚",
            "一股买得起，也可能建不了仓",
            "以 Selfwealth 这个渠道为例。按当前说明，客户须是澳大利亚税务居民。新建单项持仓至少 500 澳元，佣金另计。以下只做条件试算，未选定经纪商。",
        )
        titleline(190, "01", "1 万美元分成 30 份，134 个月末有几次不够")
        ab = result("australia")["earlier_update_only"]
        assert ab["months"] == 134
        arows = []
        for k, lab, amt in [
            ("minimum", "只看持仓最低金额", "500"),
            ("with_brokerage", "另加一笔标准费用", "509.50"),
            ("protected", "再留保护价和开销", "519.755"),
            ("currency_stress", "再增加汇兑压力", "524.95255"),
        ]:
            z = ab["by_capital"]["10000"][k]["by_target"]["30"]
            arows.append([lab, amt, str(z["short_scheduled"]), str(z["short_ex_post"])])
        table(
            227,
            [L + 8, L + 242, L + 362, R - 8],
            ["预算条件", "每项澳元", "当时周报不足", "事后日值不足"],
            arows,
            step=27,
            highlight=2,
            fs=11.2,
        )
        para(
            L,
            373,
            "每笔标准佣金 9.50 澳元。第三行另留 2% 保护价并按该价计 5 bp，第四行再加 1% 的汇兑压力。忽略数量取整，仅问资金够不够。",
            fs=10.6,
            lh=17.2,
            end=405,
        )
        titleline(445, "02", "2020 年 4 月，汇率时间会改变第三行判断")
        for j, (lab, amt, sub, col) in enumerate(
            [
                ("月末之前的周报", "0.6377", "4 月 24 日，预算够", GREEN),
                ("每澳元最高可付", "0.64133", "每份约 333.33 美元", INK),
                ("事后可查的日值", "0.6536", "4 月 29 日，预算不足", CIN),
            ]
        ):
            x = L + j * (U + 7) / 3
            text(x, 475, lab, 10.6, "B", SUB)
            text(x, 507, amt, 21, "K", col)
            text(x, 529, sub, 10.3, "R", INK)
        para(
            L,
            571,
            "在悉尼月末交易日 23:30 检查。能查到的最近周报所用汇率距检查日中位 7 日，范围 4 至 11 日。真实交易须先核实本币余额及当时报价。",
            fs=10.8,
            lh=17.5,
            end=611,
        )
        capnote(
            640,
            "最低金额也会限制补仓",
            "在该券商的示例中，原持仓降到 350 澳元，再买 100 澳元会被拒绝，至少要补 150 澳元。新建仓、补仓与部分卖出需分别处理。",
            84,
            True,
        )
        foot(
            [
                ("渠道资格", "auc_swr2"),
                ("最低金额", "auc_swmin"),
                ("费用", "auc_swpr"),
                ("4 月周报", "aucrel_20200427"),
                ("日值", "auc_aud"),
                ("完整结果", "!evidence/australia.json"),
            ],
            "2010–2021 年的 144 个悉尼月末中，9 次目录与正文日期不同，另 1 次周报更新过晚。套用当前规则，未假定历史可用。",
        )

    def page_41():
        """同一只股票，可能有几十个场所代码"""
        begin(
            "美股以外  /  欧洲名册",
            "同一只股票，可能有几十个场所代码",
            "把英国、法国和德国三个基金的 221 条股票持仓与 2019 年 11 月 30 日的欧洲监管名册核对。若只用证券识别码 ISIN 直接连接，会得到 10,019 行。",
        )
        titleline(190, "01", "查得到这只股票，未必找得到正确交易板块")
        eu = ev["european_registers"]
        rows = []
        for k, country, mic in [
            ("EWU", "英国", "XLON"),
            ("EWQ", "法国", "XPAR"),
            ("EWG", "德国", "XETR"),
        ]:
            a = eu["matched_to_earlier_snapshot"][k]
            rows.append(
                [
                    country + "  " + k,
                    str(a["matching_any"]),
                    f"{a['total_matched_rows']:,}",
                    str(int(a["matches_min_median_max"][1])),
                    mic + "     " + str(a["mics"][mic]["hits"]),
                ]
            )
        table(
            227,
            [L + 8, L + 148, L + 249, L + 367, R - 8],
            ["基金", "找到的证券", "所有场所行数", "场所数中位数", "预定场所命中"],
            rows,
            step=27,
            highlight=4,
        )
        para(
            L,
            346,
            "德国用运营级代码 XETR 找到 0 条。事后查两个板块，各找到 56 条。其中一个是订单簿外成交，两组是同一批证券。上市时间、成交币种、委托路径仍须逐项查证。",
            fs=10.6,
            lh=17.1,
            end=367,
        )
        titleline(406, "02", "同样统计 2018 年，何时拿到哪一版很重要")
        para(
            L,
            431,
            "3 月底与 11 月底都查得到的 212 个年度日均成交额，后者全部更高。逐只计算倍数，中位数为 1.54 倍，29 个超过两倍。下图追查了两次公告前后的变化。",
            fs=10.7,
            lh=17.2,
            col=SUB,
            end=452,
        )
        events = eu["exploratory_revision_dates"]["announcement_dates"]
        for x, label, applies, desc, color in [
            (L + 11, "3 月 6 日", "4 月 1 日起", "首次适用安排", GREEN),
            (
                L + 182,
                "6 月 21 日",
                "7 月 8 日起",
                str(events["2019-06-21"]["changed_turnover"]) + " 条变动，全部上调",
                CIN,
            ),
            (
                L + 354,
                "9 月 23 日",
                "9 月 30 日起",
                str(events["2019-09-23"]["changed_turnover"]) + " 条变动，133 条上调",
                CIN,
            ),
        ]:
            text(x, 488, label, 11.4, "B", color)
            line(x, 505, x + 143, 505, color, 1.3)
            dot(x, 505, 3.8, color)
            text(x, 532, applies, 11.4, "B", INK)
            text(x, 554, desc, 10.45, "R", SUB, maxw=151)
        para(
            L,
            587,
            "上行为 2019 年公告日，下行为适用日。6 月更新对部分境外股票的最小价差另有例外。增量文件与随后完整文件能对上，不代表每条修订的原因已经查明。",
            fs=10.55,
            lh=16.95,
            end=607,
        )
        capnote(
            637,
            "使用原则",
            "同时保存文件生成、可证实收到和规则生效的时间。一年成交额只能帮助核查历史口径，不能替代近期流动性或下一次开盘容量。",
            82,
        )
        foot(
            [
                ("ESMA Registers", "esmadataguide"),
                ("3 月公告", "esmarevmarch"),
                ("6 月更正", "esmarevjune"),
                ("7 月例外", "esmarevjuly"),
                ("9 月更新", "esmarev2019"),
                ("核查程序", "!audit/europe.py"),
                ("完整结果", "!RESULTS.md"),
            ],
            "资料来自可免费获取的 ESMA Registers 和 SEC 基金申报。筛选、对应与变动均由本项目加工。仅作事后核对。",
        )

    def page_42():
        """跨市场比较，要对齐汇率和税费"""
        begin(
            "美股以外  /  估值与交易税",
            "跨市场比较，要对齐汇率和税费",
            "同一只股票、同一天报告的美元估值也可能不同。比较前，先核实持仓数量、货币方向、股类和各市场的收盘时刻。",
        )
        titleline(190, "01", "加拿大股票在两组基金中的估值相差多少")
        text(L, 239, "24.08", 28, "G", GREEN)
        text(L + 92, 239, "基点", 11, "B", GREEN)
        para(
            L + 145,
            219,
            "41 只按证券标识符配对的股票，在美元组与加元组中的每股估值绝对差中位数。2019 年 11 月 29 日，纽约提前到 13 时收盘，多伦多 16 时收盘。",
            w=U - 145,
            fs=10.65,
            lh=16.95,
            end=261,
        )
        labelrow(
            290,
            "先查方向",
            "1,307 条加元记录里，78 条接近日均汇率的倒数，5 条无法判定方向。只按一种乘除法处理，很容易制造出巨大价差。",
            space=95,
            stop=317,
        )
        line(L, 328, R, 328)
        labelrow(
            351,
            "缺成交证据",
            "不同市场的收盘时间和基金的估值规则都可能造成差异。按三档本金各分 30 份，41 只股票能否买一股的判断都没变。",
            space=95,
            stop=377,
        )
        titleline(417, "02", "1 万美元本金，换仓次数会怎样改变税负")
        para(
            L,
            444,
            "假定每次卖两只、买入另外两只，每笔占初始资金的 8%。只取 2019 年当地应税普通股的一项交易税。表内是税额相对期初本金的基点数，100 基点等于 1%。",
            fs=10.6,
            lh=17.1,
            col=SUB,
            end=465,
        )
        table(
            504,
            [L + 8, L + 239, L + 368, R - 9],
            ["单项交易税", "年换 4 次", "年换 12 次", "年换 52 次"],
            [
                ["英国电子购股", "32.02", "96.06", "416.28"],
                ["法国净买入", "19.20", "57.60", "249.60"],
                ["香港买卖从价税", "14.31", "42.94", "186.09"],
            ],
            step=29,
            highlight=3,
        )
        capnote(
            631,
            "研究顺序",
            "日本先检验方向能否成立，加拿大先验证低频跨境交易。进入新市场前，按当时的税表、计费单位和豁免条件核对每笔订单，另加换汇、佣金、价差和分红税。",
            92,
        )
        foot(
            [
                ("加元汇率", "@boc_cad_week"),
                ("持仓核对", "!evidence/fund_marks.json"),
                ("税费假设", "!spec/tax_cases.json"),
                ("税费复算", "!audit/purchase_tax.py"),
                ("完整结果", "!RESULTS.md"),
            ],
            "持仓为 2019 年 11 月 30 日截面。税费计算固定汇率与订单金额，未计算实际回报。香港仅列从价部分，ETF 及其他豁免另查。",
        )

    def page_43():
        """两只动量基金能证明 AI 有用吗"""
        begin(
            "AI 的增量  /  实际持仓",
            "两只动量基金能证明 AI 有用吗",
            "AMOM 使用 AI 辅助选股，MTUM 跟踪动量指数。两只基金的股票范围、持仓集中度、调仓规则和费用都不同，收益差难以归因于 AI。",
        )
        titleline(189, "01", "AMOM 与 MTUM 的普通股权重重合度")
        para(
            L,
            214,
            "把两只基金各自普通股多头的权重归一化。逐一匹配相同股类，取双方权重的较小值再求和。四个时点的分母都是各自股票市值。",
            fs=10.75,
            lh=17.4,
            col=SUB,
            end=233,
        )
        s = ev["momentum_fund_holdings"]["paired_original_disclosures"]
        x0 = L + 80
        ww = U - 188
        for i, k in enumerate(s):
            t = k["amom_date"][:7].replace("-", ".")
            v = float(k["common_weight_pct"])
            y = 263 + i * 29
            text(L, y + 4, t, 10.2, "N", SUB)
            box(x0, y - 8, ww, 13, GREY)
            box(x0, y - 8, ww * v / 100, 13, GREEN)
            text(x0 + ww * v / 100 + 6, y + 3, f"{v:.2f}%", 9.65, "K", GREEN)
            text(R, y + 4, "共同股类  " + str(k["shared_isins"]), 10.2, "B", INK, "r")
        text(x0, 377, "0%", 8.6, "N", SUB)
        text(x0 + ww, 377, "100%", 8.6, "N", SUB, "r")
        para(
            L,
            408,
            "87 个共同股类配对的每股估值均相同。权重重合低不等于收益相关性低，更不能证明任何一方有超额。原始申报滞后 49 至 60 天，只用于事后核对。",
            fs=10.75,
            lh=17.5,
            end=429,
        )
        line(L, 450, R, 450)
        titleline(482, "02", "逐层检验模型的边际价值")
        rownum(
            517,
            "A",
            "研究员，当前使用",
            "核对论文和原始申报，追踪错位日期、字段单位和更正版本。用可独立复核的代码验证结论，另记遗漏和修复。",
            564,
        )
        rownum(
            597,
            "B",
            "组合管理，策略验证后再试",
            "锁定资产、数据和风险预算，比较固定配置、简单波动上限和模型调权。若增益无法覆盖换手和推理成本，保留简单组合。",
            645,
        )
        rownum(
            677,
            "C",
            "直接判断，先从有时间戳的事件开始",
            "固定模型版本、提示、输入时间和成本，对照词典及线性方法。训练边界不清的历史文本结果只作探索，独立验证依靠冻结后的新事件。",
            720,
        )
        foot(
            [
                ("AMOM 披露", "p_AMOM_2020"),
                ("MTUM 披露", "mtum_20201123"),
                ("持仓核对", "!audit/momentum_holdings.py"),
                ("历史记忆问题", "llmlookp"),
            ],
            "核查了 5 只基金的 11 份原始申报与 2 份更正。图中只比较报告月最后一个美股交易日相同的四对股票持仓。",
        )

    def page_44():
        """只看年初年末，会漏掉哪些持仓"""
        begin(
            "实际持仓  /  改变观察间隔",
            "只看年初年末，会漏掉哪些持仓",
            "每只基金使用自己的 2021 财年。AMOM 在 4 月结账，MTUM 在 7 月结账。比较同一只基金的年度、半年和季度披露。",
        )
        titleline(190, "01", "AMOM 有 44 个股类只在中间的季度出现")
        hb = result("holdings_frequency")["funds"]

        def snaprow(k):
            f = hb[k]["fiscal_year"]
            h, q = f["semiannual"], f["quarterly"]
            return [
                k.upper(),
                str(q["distinct_endpoints"]),
                str(h["distinct"]),
                str(q["distinct"]),
                str(q["interim_only"]),
            ]

        table(
            227,
            [L + 8, L + 160, L + 273, L + 377, R - 8],
            ["股类数", "只看两端", "加半年中点", "五次都看", "只在中间"],
            [snaprow(k) for k in ("amom", "mtum")],
            step=28,
            highlight=4,
        )
        para(
            L,
            323,
            "AMOM 还另有 14 个股类在两端都出现，中间至少一次缺席。MTUM 有 2 个这样的股类。只看两个日期，容易误认为一直持有。",
            fs=10.95,
            lh=17.7,
            end=350,
        )
        titleline(388, "02", "用股票权重比较，观察间隔也会改变排序")
        for i, (k, label) in enumerate(
            [
                ("annual_distance_pct", "只看两端"),
                ("semiannual_path_pct", "两个半年相加"),
                ("quarterly_path_pct", "四个季度相加"),
            ]
        ):
            y = 425 + 62 * i
            text(L, y + 13, label, 10.7, "B", INK)
            for j, (f, co) in enumerate([("amom", GREEN), ("mtum", CIN)]):
                z = float(hb[f]["fiscal_year"][k])
                yy = y + 20 * j
                text(L + 124, yy, f.upper(), 9.1, "K", co, "r")
                wid = z * 0.965
                box(L + 137, yy - 9, wid, 10, co)
                text(L + 145 + wid, yy, f"{z:.2f}%", 10.3, "K", co)
        para(
            L,
            602,
            "每段把各股类在普通股多头中的权重变化取绝对值，相加后除以二。多看几个中间时点会保留更多变化，股价涨跌和证券身份改变同样会有影响。",
            fs=10.75,
            lh=17.3,
            end=626,
        )
        capnote(
            650,
            "账面差异不能直接拿来估交易费用",
            "另按年报口径，AMOM 换手率 346%，MTUM 为 107%，均排除实物交易。要知道一周或一个月调整一次要花多少钱，须跟踪每笔订单与成交。",
            77,
            True,
        )
        foot(
            [
                ("检查方案", "!spec/holdings_frequency.json"),
                ("季度明细", "!evidence/holdings_frequency.json"),
                ("AMOM 年报", "pf_ann"),
                ("MTUM 年报", "pf_mnn"),
                ("基金定义", "fm1act"),
            ],
            "仅按相同国际证券识别码匹配。12 份原始 N-PORT 受理滞后 49 至 60 天。观察到的持仓差异不能用来确定交易次数。",
        )

    def page_45():
        """摘对数字，能早一个交易日用上吗"""
        begin(
            "AI 的增量  /  公告实验",
            "摘对数字，能早一个交易日用上吗",
            "从 2019 年两天的 64 份美国 8-K 申报中筛出 38 份业绩附件。遮住金额，要求指认当季 GAAP 稀释每股收益的位置和正负号。封存后用季报核对。",
        )
        epsscore = result("reading_results")["pooled"]
        epsclock = result("reading_crosscheck")
        assert epsscore["labelled"] == 29 and epsclock["omitted_joint_only_negative"] == 7
        titleline(190, "01", "按预先规则有 29 份可评分，弃答也在分母内")
        rows = []
        for k, lab in [
            ("proximity", "就近取数"),
            ("contextual", "加语境评分"),
            ("assistant", "本次 AI 阅读"),
        ]:
            r = epsscore[k]
            rows.append(
                [
                    lab,
                    str(r["correct"]),
                    str(r["incorrect"]),
                    str(r["opposite_sign"]),
                    str(r["abstain"]),
                ]
            )
        table(
            227,
            [L + 8, L + 186, L + 278, L + 394, R - 9],
            ["方法", "完全一致", "错误", "其中符号反了", "弃答"],
            rows,
            step=27,
            highlight=1,
        )
        para(
            L,
            347,
            "可评分的 29 家中只有 6 家亏损。另有 7 家的汇总表只列基本与稀释合并字段，全部亏损，未补分。其他两家分别缺实体值和匹配季报。样本偏向盈利企业。",
            fs=10.6,
            lh=16.5,
            col=SUB,
            end=369,
        )
        line(L, 388, R, 388)
        titleline(419, "02", "正确且早于季报进入下一可交易时段的份数")
        para(
            L,
            442,
            "假定美东 23:30 检查，SEC 受理后即可使用。28 对公告先到，但有些季报在同一轮复核前也到了。",
            fs=10.6,
            lh=16.5,
            col=SUB,
            end=461,
        )
        rows = []
        for k, lab in [("daily", "每日"), ("week_end", "每周"), ("month_end", "每月")]:
            r = epsclock["timely"]["23:30_" + k]
            rows.append(
                [lab, str(r["8k_first"])]
                + [str(r[z]["correct"]) for z in ("proximity", "contextual", "assistant")]
            )
        table(
            497,
            [L + 8, L + 175, L + 287, L + 393, R - 9],
            ["检查节奏", "公告能提前", "就近取数", "加语境评分", "AI 阅读"],
            rows,
            step=27,
            highlight=4,
        )
        para(
            L,
            616,
            "日检时 AI 比就近取数多对一份，另一条程序符号相同，口径却有差别。周检、月检时，AI 和就近取数答对的是相同的四份。时间优势未必产生收益。",
            fs=10.7,
            lh=16.8,
            end=636,
        )
        capnote(
            655,
            "首轮提出的分歧复核，还需要新样本验证",
            "一次会话和两个周四不能代表其他财报季。29 份中有 26 份正确金额的绝对值多次出现。即使金额一致，也要核验引用的是哪一行。",
            75,
        )
        foot(
            [
                ("预先方案", "!spec/reading_trial.json"),
                ("封存选择", "!evidence/reading_picks.json"),
                ("原始评分", "!evidence/reading_results.json"),
                ("时钟设计", "!spec/reading_clock.json"),
                ("原件复核", "!evidence/reading_crosscheck.json"),
            ],
            "可复算所选位置、评分及时间比较。不能复现模型的独立选择。真实公开、收到和处理完成时间均未观察。",
        )

    def page_46():
        """两条程序同意，也会一起答错"""
        begin(
            "AI 的增量  /  另两个财报季",
            "两条程序同意，也会一起答错",
            "2017 和 2020 年各取两个申报日。96 份 8-K 中，50 份有合资格附件，43 份能与季报原件比对。本次接受基本与稀释合并字段，单独记录，不与 2019 年合并。",
        )
        er = result("replication_results")["summary"]
        review = result("reading_provenance")["replication"]
        titleline(190, "01", "答对数值，还要检查原文是否支持这个口径")
        rows = []
        for k, lab in [
            ("proximity", "就近取数"),
            ("contextual", "语境评分"),
            ("assistant", "本次 AI 阅读"),
            ("agreed_else_assistant", "程序一致时直取"),
        ]:
            r = er["all_labelled"]["routes"][k]
            n = review["all"]["methods"][k]["supported_exact"]
            rows.append(
                [
                    lab,
                    str(r["correct"]),
                    str(n),
                    str(r["wrong"]),
                    str(r["wrong_sign"]),
                    str(r["abstain"]),
                ]
            )
        table(
            227,
            [L + 8, L + 186, L + 278, L + 345, L + 444, R - 8],
            ["方法", "数值正确", "且口径有据", "错误", "其中反号", "弃答"],
            rows,
            step=27,
            highlight=2,
            fs=10.6,
        )
        para(
            L,
            373,
            "当两条程序选中同一位置与符号时直接采用，其余交给 AI。模型请求从 50 份降到 34 份。能评分的 15 份一致案例中仍有 6 个错答，另有 1 个数值正确、却只涵盖持续经营。",
            fs=10.5,
            lh=16.95,
            col=SUB,
            end=409,
        )
        titleline(437, "02", "哪些数字只有 AI 提前摘对")
        rows = []
        for k, lab in [("daily", "每天"), ("week_end", "每周"), ("month_end", "每月")]:
            r = er["timing"]["0"][k]["earlier"]
            o = review["early"][k]["post_hoc_impossible_perfect_rule_choice"]["numeric"]
            rows.append(
                [
                    lab,
                    str(r["n"]),
                    str(r["routes"]["proximity"]["correct"]),
                    str(r["routes"]["assistant"]["correct"]),
                    str(o["either_rule"]),
                    str(o["ai_only"]),
                ]
            )
        table(
            474,
            [L + 8, L + 139, L + 230, L + 299, L + 411, R - 8],
            ["复核", "公告提前", "就近正确", "AI 正确", "任一规则正确", "仅 AI 正确"],
            rows,
            step=26,
            highlight=5,
            fs=10.7,
        )
        para(
            L,
            589,
            "按美东 23:30 截止。最后两列是看过答案后的诊断。交易时并不知道该信哪条规则。每月检查时，AI 唯一独自答对的一份，网页把小数拆开，就近程序把 0.31 读成了 31。",
            fs=10.55,
            lh=17.15,
            end=626,
        )
        capnote(
            650,
            "先修复表格、符号与数字解析，再用新公告检验",
            "日检和周检多出的另一份，程序读到了上年半年的基本 EPS。两例都在 2017 年。只有四个申报日，没有定价或成本数据，不支持直接交易。",
            78,
        )
        foot(
            [
                ("抽样方案", "!spec/reading_replication.json"),
                ("已封存选择", "!evidence/replication_picks.json"),
                ("数值与时钟", "!evidence/replication_results.json"),
                ("事后口径核查", "!evidence/reading_provenance.json"),
            ],
            "潜在可用时刻不早于申报日期零时和文件受理时刻。按原分数审阅后，同一会话另核对两个实验的 139 处引用，不能算独立盲评。",
        )

    def page_47():
        """只让模型补读难题，会漏掉什么"""
        begin(
            "AI 的增量  /  四个新日期",
            "只让模型补读难题，会漏掉什么",
            "在 2016、2018 年另取 64 份未重复发行人的申报。其中 31 份有合格业绩附件，29 份可与季报核对。先交出遮蔽金额后的选择，再提交引用位置判断，最后取得季报。",
        )
        titleline(190, "01", "只要 9 次请求就能多答对两份，也多答错两份")
        rcase = result("route_results")["summary"]
        rsup = result("route_support")["labelled"]
        routes = [
            ("proximity", "最近的金额"),
            ("contextual", "原上下文规则"),
            ("grammar", "明确语法"),
            ("assistant", "助手逐份读"),
            ("fallback", "语法不答才请助手读"),
            ("confirmed", "只收双方同位置同符号"),
        ]
        tab = []
        for ident, label in routes:
            score = rcase["all"]["methods"][ident]
            tab.append(
                [
                    label,
                    str(score["correct"]),
                    str(score["answered"] - score["correct"]),
                    str(score["abstain"]),
                    str(rsup["supported_exact"][ident]),
                    str(rcase["costs_including_unlabelled"][ident]["logical_calls"]),
                ]
            )
        table(
            227,
            [L + 8, L + 186, L + 246, L + 311, R - 87, R - 8],
            ["方法", "值正确", "答错", "未答", "位置也对", "模型请求"],
            tab,
            28,
            4,
            0,
            10.65,
        )
        para(
            L,
            429,
            "两处错误均来自规则已有答案的公告。一处拿到了养老金相关金额，另一处只含持续经营业务。补读省去 22 次请求，仍未达到错误不增加的要求。",
            fs=10.6,
            lh=17,
            end=472,
        )
        titleline(498, "02", "只算位置正确，且首次能行动时季报尚不能用的答案")
        table(
            534,
            [L + 8, L + 150, L + 225, L + 296, R - 123, R - 8],
            ["复核", "有时间差", "语法", "助手", "补读后", "仅助手读对"],
            [
                ["每日", "14", "10", "9", "11", "0"],
                ["周末", "7", "6", "5", "6", "0"],
                ["月末", "5", "5", "5", "5", "0"],
            ],
            26,
            5,
            0,
            10.5,
        )
        capnote(
            638,
            "助手独有的两个正确答案都没能提前",
            "每天美东 23:30 复核，仅助手读对的两份在下一次可交易时季报也已可用。只给公告加一小时，这张表不变。历史试验暂时支持标注疑点，尚不支持自动调仓。",
            83,
            True,
        )
        foot(
            [
                ("固定方案", "!spec/reading_routes.json"),
                ("封存选择", "!evidence/route_picks.json"),
                ("六组计分", "!evidence/route_results.json"),
                ("位置核验", "!evidence/route_support.json"),
            ],
            "同一助手参与方案和位置核查。请求按 31 份模拟，并非实际调用账单。答错与未答均保留在分母中。",
        )

    def page_48():
        """数字都读对了，增长还会反向吗"""
        begin(
            "基本面  /  同比数字的版本",
            "数字都读对了，增长还会反向吗",
            "同一个季度可能有两份数字。上年原报保留了当时的信息，本年比较栏则可能反映合股、会计修订，甚至另一家公司的历史。",
        )
        titleline(190, "01", "只改上年基数，观察本年每股收益的变化方向")
        epcomp = result("eps_vintages")["comparisons"]
        epyears = epcomp["contemporaneous"]
        eprows = []
        for k, lab in [("2019", "2019"), ("2020", "2020"), ("2021", "2021"), ("pooled", "合计")]:
            ev1 = epyears[k]
            eprows.append(
                [
                    lab,
                    f"{ev1['observations']:,}",
                    str(ev1["changed_value"]),
                    str(ev1["groups"]["tie_changed"]),
                    str(ev1["groups"]["reversed"]),
                ]
            )
        table(
            227,
            [L + 8, L + 160, L + 274, L + 392, R - 8],
            ["当年二季度", "可比记录", "上年金额变化", "涉及持平", "严格反向"],
            eprows,
            27,
            4,
        )
        para(
            L,
            368,
            "按上年原报算是下降，按本年比较栏算是增长，共 57 次。相反有 11 次。只在同一次披露可得后比较，2,362 个申报人可跨年重复出现。",
            fs=10.9,
            lh=17.6,
            end=400,
        )
        titleline(431, "02", "FalconStor 把 100 股合成 1 股，重列了同期亏损")
        for j, (lab, amt, sub, col) in enumerate(
            [
                ("上年原报", "−0.02", "美元 / 股", SUB),
                ("上年重列", "−1.54", "美元 / 股", CIN),
                ("本年当季", "−0.27", "美元 / 股", GREEN),
            ]
        ):
            x = L + j * (U + 9) / 3
            text(x, 465, lab, 10.6, "B", SUB)
            text(x, 501, amt, 23, "B", col)
            text(x + 82, 501, sub, 9.3, "R", SUB)
        para(
            L,
            540,
            "和旧数相比，亏损扩大。和重列数相比，亏损收窄。直接拿已经舍入的旧数字乘 100 会得到 −2.00。30 份抽查报告的 60 个每股收益数值都与原始标签相符，仍需判断口径。",
            fs=10.8,
            lh=17.6,
            end=602,
        )
        epf = epcomp["later_overwrite"]["pooled"]
        assert epf["observations"] == 3512 and epf["groups"]["reversed"] == 28
        capnote(
            625,
            "故意引入未来信息，能改变多少次结论",
            "只把本期数字换成次年才公布的比较数，3,512 组中有 28 组严格反向。实务中必须保留每次披露的版本，主体、期间或单位不一致便暂停使用。",
            96,
            True,
        )
        foot(
            [
                ("抽样和计数", "!evidence/eps_vintages.json"),
                ("原件核对", "!evidence/eps_review.json"),
                ("2018 原报", "epsv_000162828018011119_doc"),
                ("2019 比较栏", "epsv_000162828019010762_doc"),
                ("拆并股口径", "epasecf"),
            ],
            "仅限 12 月结算、单一申报人的第二季度 10-Q，按稀释后每股收益的增、平、减分类。下一年留存的样本不代表全部公司。",
        )

    def page_49():
        """十年好成绩也可能来自运气"""
        begin(
            "风险与证据  /  合成实验",
            "十年好成绩也可能来自运气",
            "先用已知没有优势的两列人造数据，检验研究方法会不会报出赢家。每种情景生成两万对十年样本，共十种情景。这里没有使用股票行情。",
        )
        titleline(190, "01", "两条假设都无优势时，至少误报一条的频率")
        para(
            L,
            215,
            "对每条假设，要求六种统计检验都支持，再对两条假设做 Holm 多重检验调整。下图列出四个例子。竖线为 5% 的目标误报水平。",
            fs=10.6,
            lh=16.5,
            col=SUB,
            end=232,
        )
        testset = {}
        for path in ("inference", "inference_challenge"):
            raw = result(path)
            assert raw["pairs_per_mechanism"] == 20000 and not raw["market_data_used"]
            testset.update(raw["scenarios"])
        origin = L + 170
        ww = U - 252
        for i, (k, label) in enumerate(
            [
                ("independent_time", "独立正态"),
                ("strong_persistence", "月间相关 0.60"),
                ("half_life_23m", "月间相关 0.97"),
                ("missing_tail_90", "罕见损失贡献 90% 方差"),
            ]
        ):
            v = 100 * testset[k]["joint_check"]["any_false_global"]["rate"]
            y = 275 + 37 * i
            col = GREEN if i < 2 else CIN
            text(L, y, label, 10.7, "B", INK)
            box(origin, y - 10, ww, 13, GREY)
            box(origin, y - 10, ww * v / 40, 13, col)
            text(R, y, f"{v:.3f}%", 11.3, "K", col, "r")
        line(origin + ww / 8, 250, origin + ww / 8, 397, INK, 1, 2.1)
        for mark in (0, 5, 20, 40):
            text(origin + ww * mark / 40, 413, str(mark) + "%", 9, "N", SUB, "c")
        para(
            L,
            447,
            "为什么最后一行误报多？这组人造数据里，一列十年都遇不到罕见损失的概率约为 36.7%。只把已观察到的月份重新抽样，模拟不出从未出现的那次大亏。",
            fs=11.15,
            lh=18.3,
            end=467,
        )
        line(L, 489, R, 489)
        titleline(524, "02", "怎样才值得继续投入")
        labelrow(
            557,
            "检验稳健性",
            "分开核对大跌、急速反弹和长期震荡。逐一移除贡献最大的股票、行业和月份，增加交易成本，延迟执行，保留失败记录。",
            space=95,
            stop=583,
        )
        labelrow(
            611,
            "还要看代价",
            "若十年每年积累 0.03 的相对对数优势，一次约 25.9% 的额外相对损失就能抹掉全部领先。还要记录绝对亏损和恢复时间。",
            space=95,
            stop=637,
        )
        capnote(
            662,
            "未发现优势、明确失效和无法执行要分开报告",
            "保留联合检验作为否决条件。通过后仍需查经济机制、实施成本和未见风险。方法对较小优势也可能缺乏检出能力。",
            70,
            True,
        )
        foot(
            [
                ("基础试验方案", "!spec/inference_audit.json"),
                ("首次结果", "!evidence/inference.json"),
                ("反例方案", "!spec/inference_challenge.json"),
                ("反例结果", "!evidence/inference_challenge.json"),
            ],
            "后四个情景专门针对先前检验的薄弱之处设计。图中比例属于指定人造机制，不预测投资亏损或实际策略误报概率。",
        )

    def page_50():
        """下一轮先做什么，什么时候停止"""
        begin(
            "研究路线  /  讨论稿",
            "下一轮先做什么，什么时候停止",
            "建议确认两条主假设和市场优先级。确认后先通过数据和现金账验收，再冻结正式试验。当前没有证据支持推荐可交易策略。",
        )
        titleline(190, "01", "验证窗口和使用边界")

        def phase(y, year, caption, t, co=GREEN):
            dot(L + 5, y - 3, 3.8, co)
            text(L + 19, y, year, 10.65, "B", co)
            text(L + 144, y, caption, 11.35, "B", INK)
            para(L + 144, y + 19, t, w=U - 144, fs=10.0, lh=15.9, col=SUB, end=y + 36)

        line(L + 5, 227, L + 5, 437, RULE, 1.3)
        phase(
            230,
            "1998 至 2011",
            "预热与开发",
            "前两年只作预热。其后检查极端事件和会计处理，固定比较对象、资金和成本。",
        )
        phase(
            300,
            "2012 至 2021",
            "逐年滚动，十个验证年度只看一次",
            "按年向前扩展训练窗，跨年延续仓位和未结算款。任何训练只用当时可得的标签。",
        )
        phase(
            370,
            "2022 至 2025",
            "保留作一次历史终检",
            "冻结后才允许计算策略绩效。公开历史可能进入模型知识，无法声称完全盲测。",
            CIN,
        )
        phase(
            440,
            "候选冻结之后",
            "在未来的新样本中逐日记录决策",
            "只用当时已知资料，保留没有交易的日期和错误。历史证据可信后才讨论模拟交易。",
        )
        line(L, 495, R, 495)
        titleline(526, "02", "试验预算和停止条件")
        para(
            L,
            552,
            "14 种规格 × 3 档本金 × 5 种执行情景，共 210 个拟议组合。只有两项主比较，其余用于诊断。若只有个别参数、低估交易费或少数时期有效，暂停晋级。",
            fs=10.95,
            lh=17.5,
            end=574,
        )
        para(
            L,
            607,
            "统一报告扣费后复合增长、回撤与恢复、最差周期、换手和成交、资本利用、独立因子暴露与尾部压力。没有稳健净增益时保留简单基准。",
            fs=10.95,
            lh=17.5,
            end=627,
        )
        capnote(
            651,
            "建议确认的顺序",
            "先查宽基 ETF 可交易价格、分派和资金到账。个股通过身份与退市验收后再做选股。日本做外部检验。付费数据、杠杆和真实资金均不在本轮范围。",
            78,
        )
        foot(
            [
                ("项目首页", "!README.md"),
                ("文献与方案", "!RESEARCH.md"),
                ("完整结果", "!RESULTS.md"),
                ("数据与限制", "!DATA.md"),
                ("待确认参数", "!spec/round2.json"),
            ],
            "2026 年仅用于现行规则、执行报告、资料与许可核查。各页底部链接可打开原文或仓库的对应版本。",
        )

    for render in (
        page_01,
        page_02,
        page_03,
        page_04,
        page_05,
        page_06,
        page_07,
        page_08,
        page_09,
        page_10,
        page_11,
        page_12,
        page_13,
        page_14,
        page_15,
        page_16,
        page_17,
        page_18,
        page_19,
        page_20,
        page_21,
        page_22,
        page_23,
        page_24,
        page_25,
        page_26,
        page_27,
        page_28,
        page_29,
        page_30,
        page_31,
        page_32,
        page_33,
        page_34,
        page_35,
        page_36,
        page_37,
        page_38,
        page_39,
        page_40,
        page_41,
        page_42,
        page_43,
        page_44,
        page_45,
        page_46,
        page_47,
        page_48,
        page_49,
        page_50,
    ):
        render()
    require(page == 50 and links == 255, "Unexpected page or link count")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="compare bytes with BRIEF.pdf instead of writing"
    )
    args = parser.parse_args()
    require(__debug__, "Run without optimizations to keep evidence checks enabled")
    checked_bytes(
        base / "audit/interest.py",
        "17623c40bca24b2c422ebf4c51090700f0a5674a57186e219ee11efcb8bff7a4",
    )
    sys.path.insert(0, str(base))
    from audit.interest import examples

    # UTC timestamp of the referenced research commit.
    os.environ["SOURCE_DATE_EPOCH"] = "1798701626"
    stream = BytesIO()
    with TemporaryDirectory() as work:
        setup_fonts(Path(work))
        pdf = canvas.Canvas(stream, pagesize=A4, pageCompression=1, invariant=1)
        draw(pdf, examples())
        pdf.save()
    payload = stream.getvalue()
    if args.check:
        require(
            payload == (base / "BRIEF.pdf").read_bytes(),
            "PDF bytes differ. Check the release code, versions, fonts and source data",
        )
        print("BRIEF.pdf reproduced exactly")
    else:
        folder = base / ".cache"
        folder.mkdir(exist_ok=True)
        (folder / "BRIEF.pdf").write_bytes(payload)
        print("Created .cache/BRIEF.pdf")
    print("SHA-256", sha256(payload).hexdigest())


if __name__ == "__main__":
    main()
