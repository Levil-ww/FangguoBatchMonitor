import unittest
from changes import reconcile


class Changes(unittest.TestCase):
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
