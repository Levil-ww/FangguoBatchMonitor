import queue
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import desktop
import fgmon as f
import storage
from changes import reconcile, prune_history


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(f, "STATE_FILE", self.root / "state.json"))
        self.enterContext(patch.object(f, "LOG_FILE", self.root / "fgmon.log"))
        self.enterContext(patch("builtins.print"))
        self.state = {}

    def scan(self, count, codes, baseline=False):
        return reconcile(
            [dict(batchNo="A", voidCount=count)],
            self.state,
            1,
            baseline,
            lambda key: [dict(barCode=c) for c in codes],
        )

    def test_incomplete_baseline_is_unknown(self):
        self.scan(1, "", True)
        self.assertIn("无法区分新增", self.scan(2, "AB")[0]["note"])
        self.assertEqual(self.scan(3, "ABC")[0]["orders"], [dict(barCode="C")])

    def test_partial_reversal_during_retry(self):
        self.scan(1, "A", True)
        self.scan(3, "")
        self.assertEqual(self.scan(2, "AB")[0]["orders"], [dict(barCode="B")])
        self.assertFalse(self.scan(2, "AB"))
        self.scan(3, "")
        self.assertFalse(self.scan(2, "AB"))
        self.assertFalse(self.scan(1, "A"))

    def test_http_auth_error(self):
        page = Mock()
        for status in [401, 403, 500]:
            page.evaluate.return_value = dict(status=status, raw="error", json=None)
            self.assertEqual(f.api_call(page, "", {})[0], "login" if status != 500 else "error")

    def test_reset_replays_once(self):
        with patch.object(f, "acquire_lock"), patch.object(storage, "prepare"), patch.object(
            f, "load_config"
        ), patch.object(f.sys, "argv", ["fgmon.py", "--reset"]):
            self.assertEqual(f.main(), 0)
        self.state = storage.read(self.root, "state.json")
        self.assertTrue(self.scan(1, "A", not self.state))
        self.assertFalse(self.scan(1, "A", not self.state))

    def test_dry_pagination(self):
        def api(page, url, payload):
            if url == f.BATCH_API:
                return "ok", dict(list=[dict(batchNo="A", cancelTotal=101)])
            start = (payload["pageNo"] - 1) * 100
            return "ok", dict(
                list=[dict(barCode=str(i)) for i in range(start, min(start + 100, 101))]
            )

        with patch.object(f, "api_call", side_effect=api), patch.object(f, "log") as log:
            f.scan_cycle(None, f.DEFAULT_CONFIG, {}, Mock(), dry=True)
        self.assertIn("查到作废条码 101 条", log.call_args_list[2].args[0])
        self.assertFalse(f.STATE_FILE.exists())

    def test_replay_after_popup_failure(self):
        sink = Mock()
        sink.push.side_effect = RuntimeError("popup")
        batch = ("ok", dict(list=[dict(batchNo="A", cancelTotal=1)]))
        detail = ("ok", dict(list=[dict(barCode="A")]))
        with patch.object(f, "pages", side_effect=[batch, detail, batch, batch]), patch.object(
            f, "attach_positions"
        ):
            with self.assertRaises(RuntimeError):
                f.scan_cycle(None, f.DEFAULT_CONFIG, self.state, sink)
            storage.validate(self.root)
            saved = storage.read(self.root, "state.json")
            self.assertIn("undelivered", saved["A"])
            sink = Mock()
            for _ in range(2):
                f.scan_cycle(None, f.DEFAULT_CONFIG, saved, sink)
            sink.push.assert_called_once()
            self.assertNotIn("undelivered", storage.read(self.root, "state.json")["A"])

    def test_ui_confirmation(self):
        app = desktop.App.__new__(desktop.App)
        app.events, app.closing = queue.Queue(), False
        app.root, app.show, app.record = Mock(), Mock(), Mock()
        session = desktop.ScanSession(app.events, datetime.now())
        with patch.object(app.events, "put", wraps=app.events.put) as put:
            original = put._mock_wraps

            def dispatch(event):
                original(event)
                app.poll()

            put.side_effect = dispatch
            session.push([dict(batchNo="A", voidCount=1)])
            app.show.assert_called_once()
            app.show.side_effect = ValueError("UI")
            with self.assertRaises(ValueError):
                session.push([dict(batchNo="A", voidCount=1)])

    def test_empty_exception_retries(self):
        stop, events = threading.Event(), queue.Queue()

        def wait(delay):
            self.assertTrue(0 < delay <= 20)
            stop.set()

        with patch.object(f, "select_browser", return_value="msedge"), patch.object(
            f, "has_profile", return_value=True
        ), patch.object(f, "launch", side_effect=TimeoutError()), patch(
            "playwright.sync_api.sync_playwright"
        ), patch.object(
            stop, "wait", wait
        ):
            desktop.worker(events, stop, f.DEFAULT_CONFIG, False)
        self.assertIn("TimeoutError", events.get()[1] + events.get()[1])
        self.assertEqual([f.retry_delay(n) for n in range(1, 6)], [20, 40, 80, 120, 120])

    def test_history_retention(self):
        old = dict(updated="2023-01-01", count=0)
        state = dict(old=old, active=old, unknown={}, pending=dict(old, pending=True))
        prune_history(state, [dict(batchNo="active")], 1, datetime(2026, 1, 1))
        self.assertEqual(set(state), {"active", "unknown", "pending"})

    def test_log_rotation_and_reset(self):
        f.LOG_FILE.write_bytes(b"x" * (5 * 1024 * 1024))
        f.log("rotation")
        self.assertTrue((self.root / "fgmon.log.1").exists())
        self.assertIn("rotation", f.LOG_FILE.read_text())
        storage.clean(self.root, reset=True)
        self.assertFalse(list(self.root.glob("fgmon.log*")))
