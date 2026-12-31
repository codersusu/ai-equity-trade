"""European disclosure metadata, independently of any account or price data."""

import json
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from audit import europe as u
from audit import sources


class EuropeanRegister(TestCase):
    def setUp(self):
        self.row = u.Details("L", "ESXXXX", "2019-10-25T09:00:00Z", "", "EUR", "XAAA", "2019-11-18")

    def test_premature_and_last_day(self):
        r = self.row._replace(termination="2019-11-29T13:00:00Z")
        self.assertFalse(u.use_date(r, "2019-10-24"))
        self.assertTrue(u.use_date(r, "2019-11-29"))  # date only
        self.assertFalse(u.use_date(r, "2019-11-30"))

    def test_one_instrument_several_mics(self):
        case = {"EWG": ({"X1", "X2"}, "DE", "EUR")}
        rows = {("X1", "XETA"): self.row, ("X1", "XETU"): self.row._replace(notional="DEM")}
        out = u.coverage(case, rows)["EWG"]
        self.assertEqual(out["matching_any"], 1)
        self.assertEqual(out["multiple_mics"], 1)
        self.assertEqual(out["total_matched_rows"], 2)
        self.assertEqual(out["mics"]["XETR"]["hits"], 0)
        self.assertEqual(out["mics"]["XETU"]["notional_not_fund_row_currency"], 1)

    def test_later_information_does_not_create_earlier_listing(self):
        updated = self.row._replace(published_from=u.OTHER)
        x = u.changes({"a": self.row, "x": self.row}, {"a": updated, "b": updated})
        self.assertEqual(
            x["added"],
            {"pairs": 1, "admission_before_earlier_snapshot": 1, "also_published_later": 1},
        )
        self.assertEqual(x["lost"], 1)
        self.assertEqual(x["changed_by_field_including_publication"]["published_from"], 1)
        self.assertEqual(x["common_pairs_with_selected_content_change"], 0)

    def test_missing_and_zero_are_distinct(self):
        base = {"A": (True, "X", D(2), "SHRS"), "B": (False, "Y", None, "DPRS")}
        other = {"A": (False, "X", D(0), None), "C": (False, "Y", D(5), None)}
        check = u.compare_annual(base, other, {"A", "B", "C"})
        self.assertEqual(check["matched_in_both"], 1)
        self.assertEqual(check["only_in_this_file"], 1)
        self.assertEqual(check["fields"]["instrument_type"]["comparable"], 0)
        self.assertEqual(check["fields"]["liquid"]["different"], 1)
        self.assertEqual(check["november_over_this_amount"]["defined"], 0)
        self.assertEqual(check["amount_for_largest_november_observation"], "0")

    def test_stream_rejects_repeated_keys_and_wrong_archive(self):
        code = "FULECR_20191130_E_1of1"
        head = f"""<data xmlns="{u.TRANS[1:-1]}"><BizMsgIdr>{code}</BizMsgIdr>
            <CreDt>2019-11-30T14:00:00Z</CreDt><MsgDefIdr>auth.044.001.02</MsgDefIdr>
            <RptHdr><RptgPrd><Dt>2019-11-30</Dt></RptgPrd>
            <RptgNtty><NtlCmptntAuthrty>EU</NtlCmptntAuthrty></RptgNtty></RptHdr>"""
        example = """<EqtyTrnsprncyData><Id>GB0000000012</Id><Lqdty>false</Lqdty>
          <Mthdlgy>YEAR</Mthdlgy><RptgPrd><FrDtToDt>
          <FrDt>2018-01-01</FrDt><ToDt>2018-12-31</ToDt></FrDtToDt></RptgPrd>
          <FinInstrmClssfctn>SHRS</FinInstrmClssfctn></EqtyTrnsprncyData>"""
        with TemporaryDirectory() as work:
            path = Path(work) / "data.zip"
            with ZipFile(path, "w") as z:
                z.writestr(
                    code + ".xml", head + example * 2 + example.replace("0012", "0098") + "</data>"
                )
            totals, counts, annual, repeats = u.transparency(path, {})
            self.assertEqual(totals["YEAR"], 3)
            self.assertEqual(counts["GB0000000012"], 2)
            self.assertEqual(repeats, {"GB0000000012": 2})
            self.assertEqual(set(annual), {"GB0000000098"})
            self.assertIsNone(annual["GB0000000098"][2])
            with self.assertRaisesRegex(ValueError, "file"):
                u.transparency(path, {}, "2019-12-07")

    def test_no_truncated_action_set(self):
        with TemporaryDirectory() as work:
            f = Path(work) / "sample.xml"
            f.write_text(
                '<response><result numFound="2000" start="0" numFoundExact="true"/></response>'
            )
            with self.assertRaisesRegex(ValueError, "partial"):
                u.notices(f, set(), {})

    def test_partial_delta_is_not_a_complete_file_or_sufficient_explanation(self):
        x = (True, "XONE", D(111), None)
        y = (True, "XONE", D(222), None)
        z = (False, None, None, None)
        old = {"1": x, "2": x, "3": x, "4": z}
        new = {"1": y, "2": y, "3": x, "4": x, "5": y}
        # 2 has different ADT but is missing in the delta. 4 has no prior ADT.
        event = u.event_detail(old, {"1": x, "5": y}, new)
        self.assertEqual(event["common"], 4)
        self.assertEqual(event["comparable_turnover"], 3)
        self.assertEqual(event["changed_turnover"], 2)
        self.assertEqual(event["changed_also_in_delta"], 1)
        self.assertEqual(event["changed_liquid"], 1)
        self.assertEqual(event["only_in_delta"], 1)
        self.assertEqual(event["matched_delta"], 1)
        self.assertEqual(event["delta_different_from_next_full_first_three_fields"], 1)

    def test_historical_counts(self):
        r = json.loads(sources.REFERENCE.read_bytes())["checks"]["european_registers"]
        self.assertEqual(r["plan_sha256"], sources.digest(u.PLAN))
        self.assertEqual(r["firds"][u.ASOF]["pairs"], 719405)
        self.assertEqual(r["week_apart"]["added"]["also_published_later"], 1153)
        v = r["matched_to_earlier_snapshot"]
        self.assertEqual(sum(f["matching_any"] for f in v.values()), 221)
        self.assertEqual(sum(f["total_matched_rows"] for f in v.values()), 10019)
        self.assertEqual(v["EWG"]["mics"]["XETR"]["hits"], 0)
        self.assertEqual(v["EWG"]["mics"]["XETA"]["hits"], 56)
        self.assertEqual(sum(a["year_2018"] for a in r["fitrs"]["funds"].values()), 212)
        early = r["repeated_2018_statistics"]["2019-03-30"]
        self.assertEqual(early["november_over_this_amount"]["above_two"], 29)
        self.assertEqual(early["fields"]["daily_turnover"]["different"], 212)
        self.assertEqual(r["saris"]["action_types"]["Lifting of a suspension"], 9)
        self.assertEqual(r["saris"]["categories"]["Suspension"], 66)
        events = r["exploratory_revision_dates"]["announcement_dates"]
        for day, n, higher in (("2019-06-21", 206, 206), ("2019-09-23", 212, 133)):
            self.assertEqual(events[day]["common"], 212)
            self.assertEqual(events[day]["changed_turnover"], n)
            self.assertEqual(events[day]["increased_turnover"], higher)
            self.assertEqual(events[day]["changed_also_in_delta"], n)
            self.assertEqual(events[day]["delta_different_from_next_full_first_three_fields"], 0)
