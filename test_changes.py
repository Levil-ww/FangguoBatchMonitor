import unittest
from changes import reconcile


class Changes(unittest.TestCase):
    def test_positions_sort_across_interleaved_orders(self):
        import fgmon as f
        from unittest.mock import Mock
        page = Mock()
        page.evaluate.return_value = {"json": {"code": 0, "data": [
            {"barcode": c} for c in "abcdefg"]}}
        alert = dict(batchNo="A", voidCount=3, orders=[
            dict(tid="one", barCode="g"), dict(tid="two", barCode="d"),
            dict(tid="one", barCode="b")])
        f.attach_positions(page, alert)
        page.evaluate.assert_called_once_with(f.API_JS, dict(
            url=f.BATCH_ROWS_API, payload={"batchNo": "A"}, method="GET"))
        msg = f.format_alert_text(alert)
        self.assertIn("批次 A  序号 2、4、7 · 批次作废总数 3 条", msg)
        self.assertIn("one（条码 b）、two（条码 d）、one（条码 g）", msg)

    def test_numeric_positions_and_unknown_last(self):
        import fgmon as f
        alert = dict(batchNo="A", voidCount=3, orders=[
            dict(tid="two", barCode="x"), dict(tid="one", barCode="b", position=10),
            dict(tid="one", barCode="a", position=2)])
        msg = f.format_alert_text(alert)
        self.assertIn("序号 2、10、—", msg)
        self.assertIn("one（条码 a、b）、two（条码 x）", msg)

    def test_missing_positions_preserve_alert(self):
        import fgmon as f
        from unittest.mock import Mock, patch
        alert = dict(batchNo="A", voidCount=2, orders=[
            dict(tid="one", barCode=c) for c in "ab"])
        with patch.object(f, "log"), patch.object(f, "api_call", return_value=("error", {})):
            f.attach_positions(Mock(), alert)
        msg = f.format_alert_text(alert)
        self.assertIn("序号 —、—", msg)
        self.assertIn("条码 a、b", msg)

    def test_scan_counts_barcodes_and_batches_separately(self):
        import fgmon as f
        from unittest.mock import Mock, patch
        counts = {1:1, 6:1, 7:1, 11:1, 13:6, 15:2, 18:1, 24:1, 26:2, 29:1, 31:1, 32:2, 34:2}
        state = {}
        for n, total in [(2, 22), (5, 25), (5, 25)]:
            counts[32] = n
            rows = [dict(batchNo=f"261230{i:02}", cancelTotal=counts.get(i, 0))
                    for i in range(1, 36)]
            with patch.object(f, "pages", return_value=("ok", {"list": rows})), \
                 patch.object(f, "write_json"), patch.object(f, "log"):
                result = f.scan_cycle(None, dict(f.DEFAULT_CONFIG, max_detail_per_scan=0),
                                      state, Mock(), baseline=not state)
            self.assertEqual(result["summary"], f"作废 {total} 条 · 涉及 13 个批次 · 共扫描 35 个批次")

    def test_tray_hide_restore_and_exit(self):
        import desktop as d
        from unittest.mock import Mock
        app = d.App.__new__(d.App)
        app.root = Mock()
        app.tray = Mock(visible=True)
        app.busy, app.closing = True, False
        app.stop = d.threading.Event()
        app.events = d.queue.Queue()
        app.toggle, app.status = Mock(), Mock()
        app.hide()
        app.root.withdraw.assert_called_once()
        self.assertFalse(app.stop.is_set())
        app.events.put(("restore", ""))
        app.poll()
        app.root.deiconify.assert_called_once()
        app.events.put(("exit", ""))
        app.poll()
        self.assertTrue(app.stop.is_set())
        app.root.destroy.assert_not_called()
        app.busy = False
        app.poll()
        app.tray.stop.assert_called_once()
        app.root.destroy.assert_called_once()

    def test_scheduled_summary(self):
        import desktop as d
        from datetime import datetime
        from unittest.mock import patch
        def at(hour, minute=0):
            return datetime(2026,12,30,hour,minute)
        rows = [dict(batchNo=k, cancelTotal=n, dateTime=date) for k,n,date in [
            ("26123034",1,"2026-12-30"), ("26123032",2,"2026-12-30"),
            ("old",3,"2026-12-29"), ("normal",0,"2026-12-30")]]
        state = {r["batchNo"]:dict(count=r["cancelTotal"], bars=list("abc")[:r["cancelTotal"]]) for r in rows}
        events = d.queue.Queue()
        session = d.ScanSession(events, at(9,59))
        with patch.object(d.f,"pages",return_value=("ok",dict(list=rows))), patch.object(d.f,"log"), patch.object(d.f,"write_json"):
            for hour in [10,13,15,17]:
                for now in [at(hour-1,59),at(hour),at(hour),at(hour,1)]:
                    session.scan(None,d.f.DEFAULT_CONFIG,state,now)
                kind, msg = events.get_nowait()
                self.assertEqual(kind,"alert")
                self.assertIn(f"{hour}:00",msg)
                self.assertIn("2 个批次",msg)
                self.assertIn("3 条",msg)
                self.assertIn("26123034",msg)
                self.assertIn("26123032",msg)
                self.assertNotIn("old",msg)
                self.assertTrue(events.empty())
                d.ScanSession(events,at(hour)).scan(None,d.f.DEFAULT_CONFIG,state,at(hour))
                self.assertTrue(events.empty())
        self.assertEqual(session.next_slot,datetime(2026,12,31,10))
        self.assertEqual(d.ScanSession(events,at(14)).next_slot,at(15))

    def setUp(self):
        self.state = {}

    def scan(self, n, bars, baseline=False):
        return reconcile([dict(batchNo="A",voidCount=n)],self.state,1,baseline,
                         lambda k:[dict(tid="one",barCode=b) for b in bars])

    def test_reset(self):
        self.assertFalse(self.scan(1,"a",True))
        self.assertFalse(self.scan(0,""))
        self.assertEqual(len(self.scan(1,"b")),1)

    def test_added_count_uses_confirmed_barcodes(self):
        import fgmon as f
        self.scan(2, "ab", True)
        msg = f.format_alert_text(self.scan(4, "abcd")[0])
        self.assertIn("本次新增 2 条  批次作废总数 4 条", msg)
        self.assertIn("条码 c、d", msg)
        # One old barcode disappears, so the net increase is only one.
        msg = f.format_alert_text(self.scan(5, "bcdef")[0])
        self.assertIn("本次新增 2 条  批次作废总数 5 条", msg)

    def test_unknown_added_count(self):
        import fgmon as f
        self.scan(1, "", True)
        for bars, reason in [("", "正在补查明细"), ("ab", "无法区分新增")]:
            msg = f.format_alert_text(self.scan(2, bars)[0])
            self.assertIn("批次作废总数 2 条", msg)
            self.assertIn(reason, msg)
            self.assertNotIn("本次新增", msg)

    def test_same_order(self):
        self.scan(1,"a",True)
        self.assertEqual(self.scan(2,"ab")[0]["orders"],[dict(tid="one",barCode="b")])

    def test_retry(self):
        self.scan(1,"a",True)
        self.assertFalse(self.scan(2,"a")[0]["orders"])
        self.assertEqual(self.scan(2,"ab")[0]["orders"][0]["barCode"],"b")
        self.assertFalse(self.scan(2,"ab"))

    def test_legacy(self):
        self.state["A"]=dict(count=1,orders=["one"])
        self.assertFalse(self.scan(1,"a"))
        self.assertEqual(self.state["A"]["bars"],["a"])

    def test_budget(self):
        batches=[dict(batchNo=k,voidCount=1) for k in "AB"]
        calls=[]
        for i in range(2):
            reconcile(batches,self.state,1,True,lambda k:calls.append(k) or [])
        self.assertEqual(calls,["A","B"])
    def test_first_error_then_success(self):
        import fgmon as f
        from unittest.mock import patch, Mock
        state = {}
        sink = Mock()
        batch = dict(list=[dict(batchNo="A",cancelTotal=1)])
        detail = dict(list=[dict(tid="one",barCode="a")])
        with patch.object(f,"pages",side_effect=[("error",{}),("ok",batch),("ok",detail)]), patch.object(f,"log"), patch.object(f,"write_json"):
            self.assertEqual(f.scan_cycle(None,f.DEFAULT_CONFIG,state,sink,baseline=not state)["status"],"error")
            self.assertFalse(state)
            f.scan_cycle(None,f.DEFAULT_CONFIG,state,sink,baseline=not state)
            sink.push.assert_not_called()
            self.assertEqual(state["A"]["bars"],["a"])
