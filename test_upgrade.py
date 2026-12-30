import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import desktop
import storage


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.old = Path(tmp) / "旧版"
        self.root = Path(tmp) / "用户资料"
        self.old.mkdir()
        (self.old / "config.json").write_text('{"interval_sec": 90}')
        (self.old / "state.json").write_text('{"1":{"count":2,"bars":["A","B"]}}')
        for name in storage.PROFILES:
            profile = self.old / name / "Default"
            (profile / "Cache").mkdir(parents=True)
            (profile / "Cache" / "data").write_text("cache")
            (profile / "Cookies").write_text("login")
        (self.old / "fgmon.log").write_text("log")

    def test_import_once_preserves_user_changes_after_move(self):
        storage.prepare(self.root, lambda: self.old)
        self.assertEqual(storage.read(self.root, "state.json")["1"]["bars"], ["A", "B"])
        (self.root / "config.json").write_text('{"interval_sec":120}')
        storage.prepare(self.root, self.fail)
        self.assertEqual(storage.read(self.root, "config.json")["interval_sec"], 120)
        self.assertEqual(storage.read(self.old, "config.json")["interval_sec"], 90)

    def test_clean_and_reset_do_not_touch_legacy_or_reimport(self):
        storage.prepare(self.root, lambda: self.old)
        storage.clean(self.root)
        for name in storage.PROFILES:
            profile = self.root / name / "Default"
            self.assertFalse((profile / "Cache").exists())
            self.assertEqual((profile / "Cookies").read_text(), "login")
        self.assertTrue((self.root / "state.json").exists())
        storage.clean(self.root, reset=True)
        storage.prepare(self.root, self.fail)
        self.assertEqual([p.name for p in self.root.iterdir()], [storage.MARKER])
        self.assertTrue((self.old / "edge-profile/Default/Cache/data").exists())

    def test_copy_failure_retries_without_partial_data(self):
        with patch.object(storage.shutil, "copytree", side_effect=OSError):
            with self.assertRaises(OSError):
                storage.prepare(self.root, lambda: self.old)
        self.assertFalse(self.root.exists())
        storage.prepare(self.root, lambda: self.old)
        self.assertTrue((self.root / "fgmon.log").exists())

    def test_refuse_future_version_and_invalid_records(self):
        storage.prepare(self.root, lambda: None)
        for name, value in [("state.json", '{"1":{"count":"bad"}}'),
                            ("config.json", '{"browser":"unknown"}'),
                            (storage.MARKER, json.dumps({"version": 999}))]:
            path = self.root / name
            path.write_text(value)
            with self.assertRaises(ValueError):
                storage.prepare(self.root, self.fail)
            self.assertEqual(path.read_text(), value)
            path.unlink()

    def test_lock_precedes_data_access(self):
        with patch.object(desktop.tk, "Tk"), patch.object(desktop.f, "acquire_lock", return_value=None), \
                patch.object(desktop, "prepare_windows") as prepare:
            desktop.main(background=True)
            prepare.assert_not_called()

    @unittest.skipUnless(desktop.sys.platform == "win32", "Windows")
    def test_moved_autostart_is_rebound_only_if_enabled(self):
        with patch.object(desktop.sys, "frozen", True, create=True), \
                patch.object(desktop.startup, "windows_target", side_effect=[None, self.old / "old.exe"]), \
                patch.object(desktop.startup, "configure") as configure, \
                patch.object(desktop.f, "BASE_DIR", self.root), \
                patch.object(desktop, "choose_legacy", return_value=self.old):
            desktop.prepare_windows()
            configure.assert_not_called()
            desktop.prepare_windows()
            configure.assert_called_once_with(True)
