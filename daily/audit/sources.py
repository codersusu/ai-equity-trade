"""Small, fixed, public validation set. No account keys, trading or price discovery."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from lxml import html

from .archive_sources import extra_cns, snapshots

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
REFERENCE = ROOT / "evidence" / "round1.json"
LEAN_REV = "ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827"
LEAN = f"https://raw.githubusercontent.com/QuantConnect/Lean/{LEAN_REV}/Data/equity/usa"
FF = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french"
SEC = "https://www.sec.gov/Archives/edgar"
SSGA = "https://www.ssga.com/library-content/products/fund-data/etfs/us"
JPX = "https://www.jpx.co.jp/english/listing/stocks/delisted/"
TSE = "https://www.jpx.co.jp/english/markets/statistics-equities/price/b5b4pj0000038zvs-att"
EXCHANGE_REV = "eb6e13dbd430ab3dfc9770d19a419defa99b626f"
EXCHANGE_FIXTURES = f"https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/{EXCHANGE_REV}/tests/resources"
MICS = ("XNYS", "XTKS", "XTSE", "XLON", "XASX", "XHKG", "XPAR", "XETR")
UA = "AI-Equity-Trade/0.1 (public filing research, contact: https://github.com/codersusu/ai-equity-trade)"
MB = 1024 * 1024


def filing_index(cik: int, accession: str) -> str:
    return f"{SEC}/data/{cik}/{accession.replace('-', '')}/{accession}-index.html"


MS_10K = ("0001193125-16-662209", "0001564590-17-014900", "0001564590-18-019062")
QUARTER_CHECKS = {
    "apple": (320193, "0000320193-19-000010"),
    "microsoft": (789019, "0001564590-19-001392"),
}

NPORT = {
    # Two periods, two index fund portfolios plus a broad US market portfolio.
    # A fund series can have several share classes. The ticker is only a label.
    "spy": (884394, "N/A", "0001752724-19-166260", "0001752724-20-042737"),
    "voo": (36405, "S000002839", "0001752724-19-184504", "0001752724-20-043551"),
    "vti": (36405, "S000002848", "0001752724-19-184953", "0001752724-20-043566"),
}
NPORT_PERIODS = ("2019-09-30", "2019-12-31")

# CIK, series ID, accession, reference domicile, and local denomination.
COUNTRY_FUNDS = {
    "EUSA": (930667, "S000028709", "0001752724-20-015386", "US", "USD"),
    "EWA": (930667, "S000004246", "0001752724-20-015309", "AU", "AUD"),
    "EWC": (930667, "S000004265", "0001752724-20-015279", "CA", "CAD"),
    "EWH": (930667, "S000004247", "0001752724-20-015277", "HK", "HKD"),
    "EWQ": (930667, "S000004267", "0001752724-20-015379", "FR", "EUR"),
    "EWU": (1100663, "S000046586", "0001752724-20-015336", "GB", "GBP"),
    "EWJ": (930667, "S000004249", "0001752724-20-015391", "JP", "JPY"),
    "EWG": (930667, "S000004269", "0001752724-20-015319", "DE", "EUR"),
    "SCJ": (930667, "S000019126", "0001752724-20-015401", "JP", "JPY"),
}

# Use the SEC series and share class, not ticker strings, to verify these snapshots.
MOMENTUM_ETFS = {
    "amom": (1547950, "S000065358", "C000211433"),
    "mtum": (1100663, "S000040316", "C000125223"),
    "pmom": (1572661, "S000059182", "C000193920"),
    "qmom": (1592900, "S000046018", "C000143788"),
    "spmo": (1378872, "S000050154", "C000158243"),
}
MOMENTUM_REPORTS = {
    "amom_2020-04-30": "0001752724-20-125800",
    "amom_2020-04-30A": "0001752724-21-001206",
    "amom_2020-07-31": "0001752724-20-194547",
    "amom_2020-07-31A": "0001752724-21-001438",
    "amom_2020-10-30": "0001752724-20-270339",
    "amom_2021-01-29": "0001752724-21-058271",
    "mtum_2020-04-30": "0001752724-20-131204",
    "mtum_2020-07-31": "0001752724-20-196397",
    "mtum_2020-10-31": "0001752724-20-272872",
    "mtum_2021-01-31": "0001752724-21-068093",
    "pmom_2019-09-30": "0001752724-19-168446",
    "qmom_2020-09-30": "0001592900-20-000145",
    "spmo_2019-11-30": "0001752724-20-015634",
}

SPY_PROSPECTUSES = {
    "2005": ("0000950136-05-000453", "file001.htm"),
    "2006": ("0000950136-06-000518", "file001.htm"),
    "2007": ("0000950136-07-000432", "file1.htm"),
    "2008": ("0000950136-08-000351", "file1.htm"),
    "2009": ("0000950123-09-001337", "y00878ae485bpos.htm"),
    "2009b": ("0000950123-09-003326", "y01192be485bpos.htm"),
    "2010": ("0000950123-10-005702", "y02740e485bpos.htm"),
    "2011": ("0000950123-11-005630", "y04369e485bpos.htm"),
    "2012": ("0000950123-12-001295", "y93840be485bpos.htm"),
    "2017": ("0001193125-17-013300", "d296550d485bpos.htm"),
    "2018": ("0001193125-18-013487", "d469152d485bpos.htm"),
    "2021": ("0001193125-21-008848", "d100787d485bpos.htm"),
}

QQQ_ANNUALS = {
    2004: ("0000930413-05-003631", "c36210.txt"),
    2005: ("0001047469-06-005571", "a2167148zn-30b_2.txt"),
    2006: ("0001104659-07-003177", "a06-24326_3n30b2.htm"),
    2007: ("0001104659-08-012645", "a08-3893_3n30b2.htm"),
    2008: ("0001104659-09-005352", "a08-28674_2n30b2.htm"),
    2009: ("0001104659-10-001821", "a09-31668_2n30b2.htm"),
    2010: ("0001104659-10-064790", "a10-18275_1n30b2.htm"),
    2011: ("0001104659-12-003105", "a11-28102_1n30b2.htm"),
}

SPY_ANNUALS = {
    "2000": ("0000950135-00-005227", "b37488ssn-30d.txt"),
    "2001": ("0000950135-01-503664", "b41052ssn-30d.txt"),
    "2002": ("0000950135-02-005195", "b44645stnv30d.txt"),
    "2003": ("0000950135-03-005842", "b48308dfnv30d.txt"),
    "2004": ("0000950135-05-000037", "b52997scnv30d.txt"),
    "2004A": ("0000950135-05-000099", "b52997nanv30dza.txt"),
    "2005": ("0000950135-05-006765", "b57342mfnv30d.txt"),
    "2006": ("0000950135-06-007169", "b62738ssnv30d.txt"),
    "2007": ("0000950135-07-007280", "b67147a1nv30d.txt"),
    "2008": ("0000950135-08-007648", "b72623a1nv30d.txt"),
    "2009": ("0000950123-09-066888", "b77788a1nv30d.txt"),
    "2010": ("0000950123-10-109631", "b82994a1nv30d.htm"),
    "2011": ("0000950123-11-100622", "b88694a1nv30d.htm"),
    "2011A": ("0000950123-11-100681", "b88694a2nv30dza.htm"),
    "2012": ("0001193125-12-485808", "d431348dn30d.htm"),
    "2013": ("0001193125-13-457894", "d623691dn30d.htm"),
    "2014": ("0001193125-14-428689", "d813757dn30d.htm"),
    "2015": ("0001193125-15-390230", "d80506dn30d.htm"),
    "2016": ("0001193125-16-777823", "d235904dn30d.htm"),
    "2017": ("0001193125-17-355427", "d418234dn30d.htm"),
    "2018": ("0001193125-18-334730", "d613130dn30d.htm"),
    "2019": ("0001193125-19-302203", "d818891dn30d.htm"),
    "2020": ("0001193125-20-305082", "d72640dn30d.htm"),
}

BILL_PDFS = (
    "A_20190110_3",
    "R_20190114_2",
    "A_20190115_1",
    "R_20190117_1",
    "A_20190124_5",
    "R_20190128_3",
    "A_20190221_1",
    "R_20190225_4",
    "A_20190328_1",
    "R_20190401_2",
    "A_20190416_1",
    "R_20190418_2",
    "A_20190523_6",
    "R_20190528_3",
    "A_20190627_2",
    "R_20190701_2",
    "A_20190702_1",
    "R_20190703_2",
    "A_20190822_5",
    "R_20190826_1",
    "A_20191121_4",
    "R_20191125_2",
    "A_20191126_2",
    "R_20191127_2",
    "A_20131015_2",
    "R_20131016_1",
    "A_20181108_4",
    "R_20181113_3",
    "A_20181119_2",
    "R_20181120_1",
    "A_20181204_1",
    "R_20181206_1",
    "A_20181211_2",
    "R_20181213_2",
    "A_20200305_3",
    "R_20200309_2",
    "A_20121029_1",
    "R_20121029_1",
    "A_20150126_1",
    "R_20150126_3",
)
BILL_RELEASES = "https://www.treasurydirect.gov/instit/annceresult/press/preanre"
BILL_QUERY = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query?filter=security_type:eq:Bill"


def auction_data(year, end="12-31"):
    return f"{BILL_QUERY},auction_date:gte:{year}-01-01,auction_date:lte:{year}-{end}&page%5Bsize%5D=1000"


# Closing documents and terms of several different types of security exit.
# The timestamps are those of these particular SEC filings, not trading or credit times.
EXIT_FILINGS = {
    "linkedin": (1271024, "0001104659-16-161289"),
    "celgene": (816284, "0001104659-19-065939"),
    "legacy_gci": (1635718, "0001193125-19-295996"),
    "penney": (1166126, "0001193125-21-023867"),
    "hertz": (1657853, "0001104659-21-089858"),
    "hertz_proposed": (1657853, "0001104659-21-069414"),
    "hertz_confirmation": (1657853, "0001104659-21-081986"),
    "hertz_mixed": (1657853, "0001657853-21-000049"),
    "cvr_termination": (14272, "0001140361-21-000023"),
}
# All Form 4 filings against this issuer on one date in the SEC daily index.
HERTZ_FORMS = {
    29: "162525256375089",
    31: "162525423565777",
    33: "162525463303862",
    35: "162525480234607",
    37: "162525501594565",
    39: "162525521019818",
    41: "162525540566854",
    43: "162525568290215",
    49: "162525694036883",
    50: "162525716600970",
    51: "162525742636209",
    52: "162525751433950",
    53: "162525758703765",
    54: "162525768107987",
    55: "162525777946113",
}

# CIK, accession, XML, and original 10-K for the hashed review in spec/profitability.json.
PROFIT_EXAMPLES = {
    "gp_729580_19": (729580, "0000729580-19-000007", "belfb-20181231.xml", "bel10-k.htm"),
    "gp_729580_20": (729580, "0001437749-20-006060", "belfa-20191231.xml", "belfb20191231_10k.htm"),
    "gp_1668105_19": (
        1668105,
        "0001668105-19-000005",
        "tlnd-20181231.xml",
        "tlnd-20181231x10k.htm",
    ),
    "gp_1668105_20": (
        1668105,
        "0001668105-20-000035",
        "tlnd-20191231x10k_htm.xml",
        "tlnd-20191231x10k.htm",
    ),
    "gp_917491_19": (
        917491,
        "0000917491-19-000012",
        "faro-123118x10k_htm.xml",
        "faro-123118x10k.htm",
    ),
    "gp_917491_20": (917491, "0000917491-20-000012", "faro-20191231_htm.xml", "faro-20191231.htm"),
    "gp_1023364_19": (1023364, "0001654954-19-002411", "auto-20181231.xml", "autoweb_10k.htm"),
    "gp_1346302_19": (1346302, "0001346302-19-000009", "xers-20181231.xml", "a2018form10-k.htm"),
    "gp_1587523_19": (
        1587523,
        "0001587523-19-000004",
        "knowles20181231-10xk_htm.xml",
        "knowles20181231-10xk.htm",
    ),
    "gp_1618756_19": (
        1618756,
        "0001618756-19-000005",
        "qsr-20181231.xml",
        "qsr_20181231x10krounding.htm",
    ),
    "gp_892537_19": (892537, "0000892537-19-000007", "mant-20181231.xml", "mant12-31x201810k.htm"),
    "gp_730272_19": (730272, "0001193125-19-060645", "rgen-20181231.xml", "d682580d10k.htm"),
    "gp_949852_19": (949852, "0001437749-19-005736", "tcci-20181231.xml", "tcci20181231_10k.htm"),
    "gp_861878_19": (861878, "0001564590-19-005500", "srcl-20181231.xml", "srcl-10k_20181231.htm"),
    "gp_1682149_19": (1682149, "0001144204-19-016754", "wisa-20181231.xml", "tv517167_10k.htm"),
    "gp_354963_19": (354963, "0001628280-19-002261", "shen-20181231.xml", "shen201810-k022819.htm"),
    "gp_54480_19": (54480, "0000054480-19-000012", "ksu-20181231.xml", "kcs1231201810k.htm"),
    "gp_1683695_19": (1683695, "0001140361-19-005471", "imxi-20181231.xml", "form10k.htm"),
}


def profit_inputs():
    for key, (cik, acc, instance, doc) in PROFIT_EXAMPLES.items():
        index = filing_index(cik, acc)
        yield key + "_index", index
        yield key + "_xml", urljoin(index, instance)
        yield key + "_10k", urljoin(index, doc)


# Historical PTLC disclosures. K = 497K, s = supplement, q = N-PORT,
# ann = N-CSR, nc = N-CEN, sai = annual registration statement.
PTLC_FILINGS = {
    # Six-month reports are a predeclared follow-up, not part of the initial case.
    "pt_half2018": ("0000898531-19-000010", "petf-ncsrs.htm"),
    "pt_half2019": ("0001398344-20-000497", "fp0048559_ncsrs.htm"),
    "pt_half2020": ("0001398344-21-000213", "fp0060499_ncsrs.htm"),
    "pt_k20150611": ("0000894189-15-002897", "pacer-750_497k.htm"),
    "pt_ann2016": ("0000898531-16-000865", "petf-ncsra.htm"),
    "pt_k20160831": ("0000894189-16-011663", "pacer-750_497k.htm"),
    "pt_ann2017": ("0000898531-17-000342", "petf-ncsra.htm"),
    "pt_k20170831": ("0000894189-17-004683", "pacer-750_497k.htm"),
    "pt_k20171101": ("0000894189-17-005858", "pacer-uslgcap_497k.htm"),
    "pt_ann2018": ("0000898531-18-000378", "petf-ncsra.htm"),
    "pt_ann2018a": ("0000898531-18-000414", "petf-ncsraa.htm"),
    "pt_k20180831": ("0000894189-18-005043", "pacer-trendlargecap_497k.htm"),
    "pt_ann2019": ("0001398344-19-011668", "fp0042510_ncsr.htm"),
    "pt_nc2019": ("0001145549-19-021172", "primary_doc.xml"),
    "pt_k20190830": ("0000894189-19-006045", "pacertrendpilotlargecap497k.htm"),
    "pt_q20191031": ("0001145549-19-054466", "primary_doc.xml"),
    "pt_q20200131": ("0001145549-20-018802", "primary_doc.xml"),
    "pt_q20200430": ("0001145549-20-039047", "primary_doc.xml"),
    "pt_ann2020": ("0001398344-20-013455", "fp0054195_ncsr.htm"),
    "pt_nc2020": ("0001145549-20-040333", "primary_doc.xml"),
    "pt_k20200831": ("0000894189-20-007409", "pacerptlcsummary.htm"),
    "pt_nc2020a": ("0001145549-20-055586", "primary_doc.xml"),
    "pt_q20200731": ("0001145549-20-059341", "primary_doc.xml"),
    "pt_s20201015": ("0000894189-20-008361", "pacertrendpilot497eind.htm"),
    "pt_q20201031": ("0001145549-20-077703", "primary_doc.xml"),
    "pt_q20210131": ("0001145549-21-018876", "primary_doc.xml"),
    "pt_q20210430": ("0001145549-21-039930", "primary_doc.xml"),
    "pt_ann2021": ("0001398344-21-014146", "fp0066631_ncsr.htm"),
    "pt_nc2021": ("0001145549-21-041041", "primary_doc.xml"),
    "pt_k20210831": ("0001628280-21-017830", "pacerptlcsummary.htm"),
    "pt_q20210731": ("0001145549-21-058794", "primary_doc.xml"),
    "pt_q20211031": ("0001145549-21-077890", "primary_doc.xml"),
    "pt_sai2019": ("0000894189-19-005887", "pacer2019annualupdate485doc.htm"),
    "pt_sai2020": ("0000894189-20-007111", "ck0001616668-20200430.htm"),
    "pt_sai2021": ("0000894189-21-006008", "ck0001616668-20210430.htm"),
}

URLS = {
    "pt_rbs2010": f"{SEC}/data/897878/000095010310003659/dp20231_424b5.htm",
    "pt_rbs2012b": f"{SEC}/data/729153/000095010312006665/dp34799_424b5-trnd.htm",
    "pt_trnd_6k": f"{SEC}/data/844150/000095010315004947/dp57252_6k.htm",
    "pt_rbs162": f"{SEC}/data/897878/000114336215000162/primary_doc.xml",
    "pt_trnd2019": f"{SEC}/data/1616668/000089418919002627/pft-fof_497k.htm",
    **dict(profit_inputs()),
    **{
        f"qqq_annual_{y}": f"{SEC}/data/1067839/{a.replace('-', '')}/{f}"
        for y, (a, f) in QQQ_ANNUALS.items()
    },
    **{f"qqq_annual_index_{y}": filing_index(1067839, a) for y, (a, _) in QQQ_ANNUALS.items()},
    **{f"exit_{name}_index": filing_index(*r) for name, r in EXIT_FILINGS.items()},
    **{
        f"hertz_form_{n}": f"{SEC}/data/1657853/0001657853210000{n}/wf-form4_{stamp}.xml"
        for n, stamp in HERTZ_FORMS.items()
    },
    "linkedin_contract": f"{SEC}/data/1271024/000110465916126712/a16-13234_1ex2d1.htm",
    "celgene_contract": f"{SEC}/data/816284/000114420419000539/tv510358_ex2-1.htm",
    "cvr_contract": f"{SEC}/data/14272/000114036119021048/ex4_1.htm",
    "cvr_2021q3": f"{SEC}/data/14272/000001427221000224/bmy-20210930.htm",
    "gci_contract": f"{SEC}/data/1635718/000119312519213237/d757688dex21.htm",
    "gci_amendment": f"{SEC}/data/1635718/000119312519278065/d791253dex21.htm",
    "hertz_plan": f"{SEC}/data/1657853/000110465921081986/tm2119738d1_ex2-1.htm",
    "hertz_order": f"{SEC}/data/1657853/000110465921081986/tm2119738d1_ex99-1.htm",
    "hertz_rights": f"{SEC}/data/1657853/000110465921069414/tm2116104d3_ex10-2.htm",
    "hertz_quarter": f"{SEC}/data/1657853/000165785321000074/htz-20210630.htm",
    "hertz_warrants": f"{SEC}/data/1657853/000110465921089858/tm2121430d1_ex10-1.htm",
    "hertz_daily_index": f"{SEC}/daily-index/2021/QTR3/master.20210702.idx",
    **{f"bill_{name}": f"{BILL_RELEASES}/{name[2:6]}/{name}.pdf" for name in BILL_PDFS},
    **{f"bill_auctions_{year}": auction_data(year) for year in range(2012, 2021)},
    "bill_auctions_2021_jan": auction_data(2021, "01-31"),
    **{
        f"spy_annual_{k}": f"{SEC}/data/884394/{a.replace('-', '')}/{f}"
        for k, (a, f) in SPY_ANNUALS.items()
    },
    **{f"spy_annual_index_{k}": filing_index(884394, a) for k, (a, _) in SPY_ANNUALS.items()},
    **{f"cal_{s}": f"{EXCHANGE_FIXTURES}/{s.lower()}.csv" for s in MICS},
    **{f"bars_{s}": f"{LEAN}/daily/{s}.zip" for s in ("spy", "qqq", "aapl")},
    **{f"factor_{s}": f"{LEAN}/factor_files/{s}.csv" for s in ("spy", "aapl", "qqq")},
    "qqq_map": f"{LEAN}/map_files/qqq.csv",
    **snapshots(),
    **extra_cns(),
    "spot_201706b": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails201706b.zip",
    "spot_202002a": "https://www.sec.gov/files/node/add/data_distribution/cnsfails202002a.zip",
    "trust_20070426": "https://www.sec.gov/Archives/edgar/data/1067839/000120677407001154/nasdaq_497.htm",
    "trust_index_20070426": filing_index(1067839, "0001206774-07-001154"),
    "trust_20070323": "https://www.sec.gov/Archives/edgar/data/1067839/000120677407000760/nasdaq_485bpos.htm",
    "trust_index_20070323": filing_index(1067839, "0001206774-07-000760"),
    "trust_20070321": "https://www.sec.gov/Archives/edgar/data/1067839/000120677407000733/nasdaq_497.htm",
    "trust_index_20070321": filing_index(1067839, "0001206774-07-000733"),
    "trust_20070131": "https://www.sec.gov/Archives/edgar/data/1067839/000120677407000279/nasdaq_485bpos.htm",
    "trust_index_20070131": filing_index(1067839, "0001206774-07-000279"),
    "spy_distributions": f"{SSGA}/spdr-etf-historical-distributions.xlsx",
    "spy_nav": f"{SSGA}/navhist-us-en-spy.xlsx",
    **{
        f"spy_prospectus_{k}": f"{SEC}/data/884394/{a.replace('-', '')}/{f}"
        for k, (a, f) in SPY_PROSPECTUSES.items()
    },
    **{
        f"spy_prospectus_index_{k}": filing_index(884394, a)
        for k, (a, _) in SPY_PROSPECTUSES.items()
    },
    # ESMA Registers. Public XML, processed only into the aggregate diagnostics in europe.py.
    **{
        f"firds_{day}_{part}": f"https://firds.esma.europa.eu/firds/FULINS_E_{day}_0{part}of02.zip"
        for day in ("20191130", "20191207")
        for part in (1, 2)
    },
    **{
        f"fitrs_{day}": f"https://fitrs.esma.europa.eu/fitrs/FULECR_{day}_E_1of1.zip"
        for day in (
            "20190302",
            "20190330",
            "20190406",
            "20190615",
            "20190622",
            "20190706",
            "20190921",
            "20190928",
            "20191130",
            "20191207",
            "20200328",
        )
    },
    **{
        f"fitrs_{day}": f"https://fitrs.esma.europa.eu/fitrs/DLTECR_{day}_1of1.zip"
        for day in ("20190621", "20190923")
    },
    "saris_2019q4": "https://registers.esma.europa.eu/solr/esma_registers_saris_new/select?q=type_s%3Aparent&fq=effectiveFrom%3A%5B2019-10-01T00%3A00%3A00Z%20TO%202019-12-31T23%3A59%3A59.999Z%5D&wt=xml&rows=500&start=0&sort=id%20asc",
    "apple_actions": "https://investor.apple.com/dividend-history/default.aspx",
    "bill": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2019/all?type=daily_treasury_bill_rates&field_tdr_date_value=2019&page&_format=csv",
    "fred_bill": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3&cosd=2019-01-01&coed=2019-12-31",
    **{
        f"ff_{y}": f"{FF}/Data_Library/Historical_Archives/08%20{y}%20Update/ftp/F-F_Research_Data_Factors_CSV.zip"
        for y in (2020, 2021, 2024, 2025)
    },
    "pub_mom_US_cells": f"{FF}/ftp/6_Portfolios_ME_Prior_12_2_CSV.zip",
    "pub_mom_US_mom": f"{FF}/ftp/F-F_Momentum_Factor_CSV.zip",
    "pub_mom_US_market": f"{FF}/ftp/F-F_Research_Data_Factors_CSV.zip",
    "pub_mom_Japan_cells": f"{FF}/ftp/Japan_6_Portfolios_ME_Prior_12_2_CSV.zip",
    "pub_mom_Japan_mom": f"{FF}/ftp/Japan_Mom_Factor_CSV.zip",
    "pub_mom_Japan_market": f"{FF}/ftp/Japan_3_Factors_CSV.zip",
    "pub_mom_Europe_cells": f"{FF}/ftp/Europe_6_Portfolios_ME_Prior_12_2_CSV.zip",
    "pub_mom_Europe_mom": f"{FF}/ftp/Europe_Mom_Factor_CSV.zip",
    "pub_mom_Europe_market": f"{FF}/ftp/Europe_3_Factors_CSV.zip",
    "pub_mom_Asia_Pacific_ex_Japan_cells": f"{FF}/ftp/Asia_Pacific_ex_Japan_6_Portfolios_ME_Prior_12_2_CSV.zip",
    "pub_mom_Asia_Pacific_ex_Japan_mom": f"{FF}/ftp/Asia_Pacific_ex_Japan_MOM_Factor_CSV.zip",
    "pub_mom_Asia_Pacific_ex_Japan_market": f"{FF}/ftp/Asia_Pacific_ex_Japan_3_Factors_CSV.zip",
    "jp_mom": f"{FF}/ftp/Japan_Mom_Factor_Daily_CSV.zip",
    "jp_holidays": "https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv",
    "jp_delist": JPX + "archives-07.html",  # resolved by year before each live fetch
    **{f"tse_dec_{n}": f"{TSE}/st{n}_201912.pdf" for n in range(1, 10)},
    "tse_stats": "https://www.jpx.co.jp/english/markets/statistics-equities/monthly/b5b4pj0000039dz7-att/01_sokatu1912.pdf",
    "h10_20191223": "https://www.federalreserve.gov/releases/h10/20191223/",
    "midas_2019q4": "https://www.sec.gov/files/node/add/data_distribution/individual_security_2019_q4.zip",
    "edgar_2019q4": "https://www.sec.gov/Archives/edgar/full-index/2019/QTR4/master.zip",
    "newm_merger": "https://www.sec.gov/Archives/edgar/data/1579684/000114036119020986/nc10003799x30_ex99-1.htm",
    "legacy_gci_8k": "https://www.sec.gov/Archives/edgar/data/1635718/000119312519295996/d722337d8k.htm",
    "legacy_gci_25": "https://www.sec.gov/Archives/edgar/data/1635718/000087666119001159/primary_doc.xml",
    "american_25": "https://www.sec.gov/Archives/edgar/data/1143313/000087666119001026/primary_doc.xml",
    "arca_25": "https://www.sec.gov/Archives/edgar/data/1143362/000087666119001171/primary_doc.xml",
    "celgene_cvr_25": "https://www.sec.gov/Archives/edgar/data/816284/000114036119021751/form25.htm",
    "bmy_cvr_8k": "https://www.sec.gov/Archives/edgar/data/14272/000114036121000023/brhc10018575_8k.htm",
    "form13_state_street_index": "https://www.sec.gov/Archives/edgar/data/93751/000009375120000012/0000093751-20-000012-index.html",
    "form13_state_street_cover": "https://www.sec.gov/Archives/edgar/data/93751/000009375120000012/primary_doc.xml",
    "form13_state_street_table": "https://www.sec.gov/Archives/edgar/data/93751/000009375120000012/lasr_reportsInfoTable_100_v1.xml",
    "form13_blackrock_index": "https://www.sec.gov/Archives/edgar/data/1364742/000108636420000006/0001086364-20-000006-index.html",
    "form13_blackrock_cover": "https://www.sec.gov/Archives/edgar/data/1364742/000108636420000006/primary_doc.xml",
    "form13_blackrock_table": "https://www.sec.gov/Archives/edgar/data/1364742/000108636420000006/form13fInfoTable.xml",
    "form13_jpmorgan_index": "https://www.sec.gov/Archives/edgar/data/19617/000001961720000205/0000019617-20-000205-index.html",
    "form13_jpmorgan_cover": "https://www.sec.gov/Archives/edgar/data/19617/000001961720000205/primary_doc.xml",
    "form13_jpmorgan_table": "https://www.sec.gov/Archives/edgar/data/19617/000001961720000205/InformationTable1.xml",
    "series_2019": "https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2019.csv",
    "boc_cad_week": "https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json?start_date=2019-11-25&end_date=2019-12-03",
    "ecb_eur_week": "https://data-api.ecb.europa.eu/service/data/EXR/D.AUD+CAD+GBP+HKD+JPY+USD.EUR.SP00.A?startPeriod=2019-11-25&endPeriod=2019-12-03&format=csvdata",
    "h10_20191202": "https://www.federalreserve.gov/releases/h10/20191202/",
    "h10_20191125": "https://www.federalreserve.gov/releases/h10/20191125/",
    "ms_2016_8k_index": "https://www.sec.gov/Archives/edgar/data/789019/000119312516651176/0001193125-16-651176-index.html",
    "ms_2016_8k_ex99": "https://www.sec.gov/Archives/edgar/data/789019/000119312516651176/d232602dex991.htm",
    "ms_2017_8k_index": "https://www.sec.gov/Archives/edgar/data/789019/000119312517247395/0001193125-17-247395-index.html",
    "ms_2017_8k_ex99": "https://www.sec.gov/Archives/edgar/data/789019/000119312517247395/d410488dex991.htm",
    "ms_2017_10k_html": "https://www.sec.gov/Archives/edgar/data/789019/000156459017014900/msft-10k_20170630.htm",
    "ms_2016_xml": "https://www.sec.gov/Archives/edgar/data/789019/000119312516662209/msft-20160630.xml",
    "ms_2017_xml": "https://www.sec.gov/Archives/edgar/data/789019/000156459017014900/msft-20170630.xml",
    "ms_2018_xml": "https://www.sec.gov/Archives/edgar/data/789019/000156459018019062/msft-20180630.xml",
    "cns_201210b": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201210b.zip",
    "cns_201211a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201211a.zip",
    "cns_201311a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201311a.zip",
    "cns_201404b": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201404b.zip",
    "cns_201709a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails201709a.zip",
    "cns_201811a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails201811a.zip",
    "cns_201812a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails201812a.zip",
    "cns_201910a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails201910a_0.zip",
    "cns_201911a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails201911a.zip",
    "bill_2012": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2012/all?type=daily_treasury_bill_rates&field_tdr_date_value=2012&page&_format=csv",
    "bill_2013": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2013/all?type=daily_treasury_bill_rates&field_tdr_date_value=2013&page&_format=csv",
    "bill_2014": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2014/all?type=daily_treasury_bill_rates&field_tdr_date_value=2014&page&_format=csv",
    "bill_2015": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2015/all?type=daily_treasury_bill_rates&field_tdr_date_value=2015&page&_format=csv",
    "bill_2016": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2016/all?type=daily_treasury_bill_rates&field_tdr_date_value=2016&page&_format=csv",
    "bill_2017": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2017/all?type=daily_treasury_bill_rates&field_tdr_date_value=2017&page&_format=csv",
    "bill_2018": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2018/all?type=daily_treasury_bill_rates&field_tdr_date_value=2018&page&_format=csv",
    "bill_2020": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2020/all?type=daily_treasury_bill_rates&field_tdr_date_value=2020&page&_format=csv",
    "cns_201204a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201204a.zip",
    "cns_201411a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201411a.zip",
    "cns_201504a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201504a.zip",
    "cns_201511a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201511a.zip",
    "cns_201611a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201611a.zip",
    "cns_201711a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails201711a.zip",
    "cns_202011a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails202011a.zip",
    "cns_202102a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails202102a.zip",
    "bill_2021": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2021/all?type=daily_treasury_bill_rates&field_tdr_date_value=2021&page&_format=csv",
    "cns_2004q4": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsp_sec_fails_2004q4.zip",
    "cns_201103a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201103a.zip",
    "cns_201103b": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201103b.zip",
    "cns_201201b": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201201b.zip",
    "cns_201202a": "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201202a.zip",
    "qqq_change_2011": "https://www.sec.gov/Archives/edgar/data/1067839/000110465911015699/a11-3083_6497.htm",
    "qqq_change_index": "https://www.sec.gov/Archives/edgar/data/1067839/000110465911015699/0001104659-11-015699-index.html",
    "qqq_485_2004": "https://www.sec.gov/Archives/edgar/data/1067839/000120677404000023/d13831.txt",
    "qqq_485_2005": "https://www.sec.gov/Archives/edgar/data/1067839/000120677405000077/d16120_s-6.txt",
    "qqq_485_2011": "https://www.sec.gov/Archives/edgar/data/1067839/000110465911003685/a10-18718_1485bpos.htm",
    "qqq_485_2012": "https://www.sec.gov/Archives/edgar/data/1067839/000110465912005092/a11-30095_1485bpos.htm",
    "qqq_485_2013": "https://www.sec.gov/Archives/edgar/data/1067839/000110465913006545/a12-28280_1485bpos.htm",
    "nport_spy_2020-09-30": "https://www.sec.gov/Archives/edgar/data/884394/000175272420236128/primary_doc.xml",
    "nport_spy_2020-09-30_index": "https://www.sec.gov/Archives/edgar/data/884394/000175272420236128/0001752724-20-236128-index.html",
    "series_2020": "https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2020.csv",
    "splg_mandate": "https://www.sec.gov/Archives/edgar/data/1064642/000119312519317490/d827180d497.htm",
    "splg_ticker": "https://www.sec.gov/Archives/edgar/data/1064642/000119312525245123/d272135d497.htm",
    "splg_nav": "https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-splg.xlsx",
    "spym_nav": "https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-spym.xlsx",
    "nport_splg_2020-03-31": "https://www.sec.gov/Archives/edgar/data/1064642/000175272420111552/primary_doc.xml",
    "nport_splg_2020-06-30": "https://www.sec.gov/Archives/edgar/data/1064642/000175272420177282/primary_doc.xml",
    "nport_splg_2020-09-30": "https://www.sec.gov/Archives/edgar/data/1064642/000175272420251343/primary_doc.xml",
    "nport_splg_2020-12-31": "https://www.sec.gov/Archives/edgar/data/1064642/000175272421043826/primary_doc.xml",
    "nport_splg_2021-03-31": "https://www.sec.gov/Archives/edgar/data/1064642/000175272421119066/primary_doc.xml",
    "series_2021": "https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2021.csv",
    "qmom_annual_2020": "https://www.sec.gov/Archives/edgar/data/1592900/000121390020040207/s128529_ncsr.htm",
    "sw_inactive": "https://www.sec.gov/Archives/edgar/data/1414040/000135445718000433/primary_doc.xml",
    "dwlv_inactive": "https://www.sec.gov/Archives/edgar/data/1378872/000135445719000099/primary_doc.xml",
    "spvm_inactive": "https://www.sec.gov/Archives/edgar/data/1378872/000141783519000009/primary_doc.xml",
    "pmom_inactive": "https://www.sec.gov/Archives/edgar/data/1572661/000135445720000423/primary_doc.xml",
    "usaa_reorg": "https://www.sec.gov/Archives/edgar/data/1573099/000168386319003316/f2270d1.htm",
    "bemo_change": "https://www.sec.gov/Archives/edgar/data/1540305/000089418919006969/a497aptusstickerbemotoadme.htm",
    "pmom_plan": "https://www.sec.gov/Archives/edgar/data/1572661/000157266120000149/sp20194102principalsustain.htm",
    "sw_plan": "https://www.sec.gov/Archives/edgar/data/1414040/000139834418013748/fp0035929_497.htm",
    "invesco_plan_2018": "https://www.sec.gov/Archives/edgar/data/1378872/000119312518349918/d673113d497.htm",
    "ncen_amom_2020": "https://www.sec.gov/Archives/edgar/data/1547950/000175272420134552/primary_doc.xml",
    "ncen_amom_2021": "https://www.sec.gov/Archives/edgar/data/1547950/000175272421145707/primary_doc.xml",
    "ncen_mtum_2020": "https://www.sec.gov/Archives/edgar/data/1100663/000175272420206192/primary_doc.xml",
    "ncen_mtum_2021": "https://www.sec.gov/Archives/edgar/data/1100663/000175272421217558/primary_doc.xml",
    "ncen_qmom_2020": "https://www.sec.gov/Archives/edgar/data/1592900/000114554920074294/primary_doc.xml",
    "ncen_spmo_2020": "https://www.sec.gov/Archives/edgar/data/1378872/000175272420230482/primary_doc.xml",
    "ncen_pmom_2020": "https://www.sec.gov/Archives/edgar/data/1572661/000175272420181851/primary_doc.xml",
    "spvm_2019_other_class": "https://www.sec.gov/Archives/edgar/data/1209466/000175272419205373/0001752724-19-205373-index.html",
    "edgar_master": f"{SEC}/full-index/2019/QTR1/master.zip",
    "edgar_fsd": "https://www.sec.gov/files/dera/data/financial-statement-data-sets/2019q1.zip",
    "edgar_fsd_next": "https://www.sec.gov/files/dera/data/financial-statement-data-sets/2020q1.zip",
    "ms_facts": "https://data.sec.gov/api/xbrl/companyconcept/CIK0000789019/us-gaap/NetIncomeLoss.json",
    **{f"ms_fy{2016 + i}": filing_index(789019, a) for i, a in enumerate(MS_10K)},
    **{k + "_q": filing_index(*v) for k, v in QUARTER_CHECKS.items()},
    "linkedin_8k": f"{SEC}/data/1271024/000110465916161289/a16-22816_18k.htm",
    "linkedin_25": f"{SEC}/data/1271024/000087666116001454/primary_doc.xml",
    "celgene_8k": f"{SEC}/data/816284/000110465919065939/tm1923405d1_8k.htm",
    "celgene_25": f"{SEC}/data/816284/000135445719000613/primary_doc.xml",
    "penney_8k": f"{SEC}/data/1166126/000119312521023867/d123081d8k.htm",
    "hertz_8k": f"{SEC}/data/1657853/000110465921089858/tm2121430d1_8k.htm",
}


for label, (acc, file) in PTLC_FILINGS.items():
    URLS[label] = f"{SEC}/data/1616668/{acc.replace('-', '')}/{file}"
    URLS[label + "_index"] = filing_index(1616668, acc)


for label, acc in MOMENTUM_REPORTS.items():
    registrant = MOMENTUM_ETFS[label.split("_")[0]][0]
    doc_key = "momentum_" + label
    index_url = filing_index(registrant, acc)
    if label == "amom_2021-01-29":
        index_url = index_url.removesuffix("l")  # legacy .htm index
    URLS[doc_key + "_index"] = index_url
    URLS[doc_key] = f"{SEC}/data/{registrant}/{acc.replace('-', '')}/primary_doc.xml"


for symbol, (registrant, _, acc, _, _) in COUNTRY_FUNDS.items():
    doc_key = "intl_" + symbol.lower()
    URLS[doc_key + "_index"] = filing_index(registrant, acc)
    URLS[doc_key] = f"{SEC}/data/{registrant}/{acc.replace('-', '')}/primary_doc.xml"


for label, (issuer, _, q3, q4) in NPORT.items():
    for period, accession in zip(NPORT_PERIODS, (q3, q4), strict=True):
        base = f"nport_{label}_{period}"
        URLS[base + "_index"] = filing_index(issuer, accession)
        URLS[base] = f"{SEC}/data/{issuer}/{accession.replace('-', '')}/primary_doc.xml"


def require(ok, message: str) -> None:
    if not ok:
        raise ValueError(message)


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_public(url: str, file, limit: int) -> None:
    host = urlsplit(url).hostname
    ua = UA
    if host in {"www.sec.gov", "data.sec.gov"}:
        ua = os.environ.get("SEC_USER_AGENT") or UA
        time.sleep(1.05)  # serialized, also between the two SEC hosts
    elif host in {
        "www.treasurydirect.gov",
        "api.fiscaldata.treasury.gov",
        "firds.esma.europa.eu",
        "fitrs.esma.europa.eu",
        "registers.esma.europa.eu",
    }:
        time.sleep(1.05)
    request = Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
    with urlopen(request, timeout=100) as response:
        require(
            response.status == 200 and urlsplit(response.url).scheme == "https",
            "unexpected response",
        )
        size = 0
        while chunk := response.read(1024 * 256):
            size += len(chunk)
            require(size <= limit, "download exceeded size limit")
            file.write(chunk)
        require(size > 0, "empty response")
        length = response.headers.get("Content-Length")
        if length:
            require(size == int(length), "incomplete download")


def resolve_jpx(page: bytes) -> str:
    # JPX rolls the number in archives-NN.html each year.
    options = html.fromstring(page).xpath("//option[normalize-space(.)='2019']/@value")
    require(len(options) == 1, "2019 JPX archive moved or retired")
    url = urljoin(JPX, options[0])
    require(url.startswith(JPX) and url.endswith(".html"), "unexpected archive link")
    return url


def fetch(key: str, cache: Path) -> dict:
    url = URLS[key]
    if key == "jp_delist":
        with tempfile.TemporaryFile() as f:
            read_public(JPX + "index.html", f, 2 * MB)
            f.seek(0)
            url = resolve_jpx(f.read())
    objects = cache / "objects"
    objects.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=cache) as d:
        path = Path(d) / "download"
        with path.open("wb") as f:
            limit_mb = 12
            if key in {"edgar_fsd", "edgar_fsd_next"} or key.startswith("old_"):
                limit_mb = 128
            elif key == "midas_2019q4" or key.endswith("_table"):
                limit_mb = 24
            read_public(url, f, limit_mb * MB)
        sha = digest(path)
        size = path.stat().st_size
        os.replace(path, objects / sha)
    return {
        "url": url,
        "bytes": size,
        "sha256": sha,
        "retrieved_utc": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def inputs(index: dict, cache: Path) -> dict[str, Path]:
    require(set(index) == set(URLS), "snapshot keys differ from source list")
    result = {}
    for key, row in index.items():
        sha = row["sha256"]
        require(len(sha) == 64 and set(sha) <= set("0123456789abcdef"), "invalid SHA-256")
        path = cache / "objects" / sha
        require(
            path.is_file() and path.stat().st_size == row["bytes"] and digest(path) == sha,
            f"{key}: cached file missing or changed",
        )
        result[key] = path
    return result


def save_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as d:
        tmp = Path(d) / "report.json"
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
