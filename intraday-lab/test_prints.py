"""Small synthetic FINRA tapes. No network or market data required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import finra_prints as audit


class TradeReports(TestCase):
    def setUp(self):
        self.row=dict(rule="B.S",symbol="QQQ",date="2025-01-03",qty="22",entry_sec="3600",
                      exit_sec="23100",gross_bp="50")

    def test_exact_time_and_right_edges(self):
        tape={14:[(100,30)],15:[(103,15),(101,1)],26:[(105,1)],
              27:[(99,10)],74:[(101,2)],75:[(102,3)]}
        self.assertEqual(audit.lookup(tape,15),(102,0,17,29))
        self.assertEqual(audit.lookup(tape,76),(None,None,0,0))
        self.assertEqual(audit.lookup({27:[(109,2)]},15),(109,12,0,2))

    def test_same_second_equal_print_weights(self):
        marks={11:[(100,7),(100,7),(120,3000)]}
        self.assertEqual(audit.lookup(marks,10),(100,1,3014,3014))

    def sample(self,data):
        with TemporaryDirectory() as d:
            path=Path(d)/"raw.zip"
            with ZipFile(path,"w") as archive:
                archive.writestr("data.txt",audit.HEADER+b"\r\n"+data)
            return audit.read_month(path,[self.row])

    def test_day_symbol_side_and_second(self):
        data=(b"N|QQQ|20250103|10:30:01|S|25.1|100.0||\r\n"
              b"N|QQQ|20250103|15:55:02|E|19|101||\r\n"
              b"N|QQQ|20250102|15:55:00|E|10|99||\r\n"
              b"N|TQQQ|20250103|15:55:00|E|12|90||\r\n"
              b"N|QQQ|20250103|10:28:59|S|120|85||\r\n5\r\n")
        tape,qc=self.sample(data)
        self.assertEqual((qc["rows"],qc["same_day_prints"],qc["window_prints"]),(5,3,2))
        r=audit.event(self.row,tape)
        self.assertAlmostEqual(r["same_delta_bp"],50.)
        self.assertEqual((r["same_entry_lag"],r["same_exit_lag"]),(1,2))
        self.assertIsNone(r["late_delta_bp"])
        self.assertEqual(r["entry_shares_12"],25.1)

    def test_footer_or_unexpected_tag_fails(self):
        for bad in (b"N|QQQ|20250103|15:55:00|E|10|99||\n2\n",
                    b"N|QQQ|20250103|15:55:00|X|10|99||\n1\n"):
            with self.assertRaises(ValueError):
                self.sample(bad)

    def test_empty_window_distinct_from_unpublished(self):
        unpublished=audit.event(self.row,None)
        blank=audit.event(self.row,{})
        self.assertEqual((unpublished["available"],blank["available"]),(0,1))
        self.assertIsNone(unpublished["entry_shares_60"])
        self.assertEqual(blank["entry_shares_60"],0)
        self.assertIsNone(blank["same_delta_bp"])

    def test_clock_placebo_requires_every_pair(self):
        rows=[]
        for i in [0,1]:
            prices={audit.OPEN+3600+n:[(100.,40)] for n in (-60,0,60)}
            prices.update({audit.OPEN+23100+n:[(101.,40)] for n in (-60,0,60)})
            if i:
                del prices[audit.OPEN+23100+60]
            rows.append(audit.event(self.row,{b"QQQ|20250103":prices}))
        summary,clock=audit.aggregate(rows)
        self.assertEqual([r["pairs"] for r in summary if r["rule"]=="B.S"],[2,2])
        self.assertEqual([r["pairs"] for r in clock if r["rule"]=="B.S"],[1,1,1])

    def test_twelve_seconds_and_sixty_seconds(self):
        tape={b"QQQ|20250103":{audit.OPEN+3600+12:[(100.,20)],audit.OPEN+23100:[(101.,25)]}}
        r=audit.event(self.row,tape)
        a,b=[x for x in audit.aggregate([r])[0] if x["rule"]=="B.S"]
        self.assertEqual((a["pairs"],b["pairs"],b["both_at_least_order_size"]),(0,1,0))
        self.assertIsNone(a["med_abs_bp"])
        self.assertAlmostEqual(b["med_abs_bp"],50)


class EventCheck(TestCase):
    def test_pooled_same_second_and_full_window_volumes(self):
        from decimal import Decimal as D
        from event_prints import summarize
        tape=[(34233,D("10"),D("0.5")),(34233,D("12"),D("12.5")),
              (34234,D("80"),D("30")),(34299,D("11.11"),D("300"))]
        order={"entry_sec":33,"exit_sec":99,"gross_bp":"95.5"}
        result=summarize("pooled",tape,order,12)
        self.assertEqual(result["delta_bp"],D("4.5"))
        self.assertEqual(result["entry_shares"],43)
        self.assertEqual(result["entry_prints"],3)
        self.assertEqual(summarize("pooled",tape,order,1)["entry_shares"],13)

    def test_missing_side_has_no_price(self):
        from decimal import Decimal as D
        from event_prints import summarize
        order={"entry_sec":0,"exit_sec":100,"gross_bp":"15"}
        result=summarize("B",[(34212,D("100"),D("56"))],order,12)
        self.assertIsNone(result["entry_lag"])
        self.assertIsNone(result["gross_bp"])
        result=summarize("B",[(34212,D("100"),D("56"))],order,60)
        self.assertEqual(result["entry_lag"],12)
        self.assertIsNone(result["delta_bp"])
