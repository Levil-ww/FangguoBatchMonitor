import unittest
from unittest.mock import patch, Mock
import tempfile
import fgmon as f
import desktop


class BrowserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(f, "BASE_DIR", f.Path(tmp.name)))
        self.available = self.enterContext(patch.object(f, "installed", return_value=True))

    def test_auto_prefers_existing_profile(self):
        with patch.object(f.sys, "platform", "win32"):
            self.assertEqual(f.select_browser("auto"), "msedge")
            folder = f.profile_dir("chrome")
            folder.mkdir()
            (folder / "Local State").touch()
            self.assertEqual(f.select_browser("auto"), "chrome")
            self.assertEqual(f.select_browser("msedge"), "msedge")

    def test_mac_default_and_missing_browser(self):
        with patch.object(f.sys, "platform", "darwin"):
            self.assertEqual(f.select_browser("auto"), "chrome")
        self.available.side_effect = lambda channel: channel == "chrome"
        self.assertEqual(f.select_browser("auto"), "chrome")
        with self.assertRaisesRegex(RuntimeError, "Edge"):
            f.select_browser("msedge")
        self.available.side_effect = None
        self.available.return_value = False
        with self.assertRaisesRegex(RuntimeError, "Chrome"):
            f.select_browser("auto")

    def test_persistent_profiles(self):
        pw = Mock()
        for channel, folder in [("msedge", "edge-profile"), ("chrome", "chrome-profile")]:
            for hidden in (False, True):
                f.launch(pw, hidden, channel=channel)
                args = pw.chromium.launch_persistent_context.call_args.kwargs
                self.assertEqual(args["user_data_dir"], str(f.BASE_DIR / folder))
                self.assertEqual(args["channel"], channel)
                self.assertEqual(args["headless"], hidden)

    def test_mac_popup_avoids_menu_and_dock(self):
        screen = Mock()
        screen.frame.return_value.size.height = 900
        area = screen.visibleFrame.return_value
        area.origin.x, area.origin.y = 0, 60
        area.size.width, area.size.height = 1440, 810
        kit = Mock()
        kit.NSScreen.screens.return_value = [screen]
        with patch.dict("sys.modules", AppKit=kit), patch.object(f.sys, "platform", "darwin"):
            self.assertEqual(desktop.position("左上", 400, 300), (16, 46))
            self.assertEqual(desktop.position("右下", 400, 300), (1024, 524))
