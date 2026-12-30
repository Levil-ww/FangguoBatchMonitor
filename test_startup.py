import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import desktop
import startup


class StartupTests(unittest.TestCase):
    def test_mac_login_agent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(startup.sys, "platform", "darwin"), \
                patch.object(startup, "AGENT", Path(tmp) / "LaunchAgents" / "test.plist"):
            self.assertFalse(startup.enabled())
            startup.configure(True)
            self.assertTrue(startup.enabled())
            with startup.AGENT.open("rb") as stream:
                args = startup.plistlib.load(stream)["ProgramArguments"]
            self.assertEqual(args[-2:], ["--start", "--background"])
            startup.configure(False)
            self.assertFalse(startup.enabled())

    def test_windows_login_command_quotes_paths(self):
        registry = Mock()
        with patch.dict("sys.modules", winreg=registry), patch.object(startup.sys, "platform", "win32"), \
                patch.object(startup.sys, "frozen", True, create=True), \
                patch.object(startup.sys, "executable", "App Folder/方果批次监控.exe"):
            registry.CreateKeyEx.return_value = unittest.mock.MagicMock()
            startup.configure(True)
            line = registry.SetValueEx.call_args.args[-1]
            self.assertEqual(line, f'"{Path(startup.sys.executable)}" --start --background')
            startup.configure(False)
            self.assertEqual(registry.DeleteValue.call_args.args[-1], startup.NAME)

    def test_tray_unavailable_keeps_window_accessible(self):
        app = Mock(busy=True, closing=False, tray=None)
        with patch.object(startup.sys, "platform", "win32"):
            desktop.App.background(app)
            app.root.deiconify.assert_called_once()
            app.tray = Mock(visible=True)
            desktop.App.background(app)
            app.root.withdraw.assert_called_once()
