"""当前用户登录后启动，系统启动项是复选框状态的唯一来源。"""
from pathlib import Path
import plistlib
import subprocess
import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "FangguoBatchMonitor"
LABEL = "com.fangguo.batchmonitor.autostart"
AGENT = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")


def command():
    exe = Path(sys.executable)
    args = [str(exe)]
    if not getattr(sys, "frozen", False):
        if sys.platform == "win32" and exe.with_name("pythonw.exe").exists():
            args[0] = str(exe.with_name("pythonw.exe"))
        args.append(str(Path(__file__).resolve().with_name("desktop.py")))
    return [*args, "--start", "--background"]


def enabled():
    if sys.platform == "darwin":
        try:
            with AGENT.open("rb") as stream:
                entry = plistlib.load(stream)
            return entry.get("ProgramArguments") == command() and entry.get("RunAtLoad") is True
        except (FileNotFoundError, plistlib.InvalidFileException):
            return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, NAME)
            return value == subprocess.list2cmdline(command())
    except FileNotFoundError:
        return False


def configure(active):
    if sys.platform == "darwin":
        if active:
            AGENT.parent.mkdir(parents=True, exist_ok=True)
            tmp = AGENT.with_suffix(".tmp")
            tmp.write_bytes(plistlib.dumps(dict(Label=LABEL, ProgramArguments=command(),
                                                RunAtLoad=True, ProcessType="Interactive")))
            tmp.replace(AGENT)
        else:
            AGENT.unlink(missing_ok=True)
        return
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if active:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command()))
        else:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass

def windows_target():
    """Return the previous packaged startup target, never an arbitrary command."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, NAME)
    except FileNotFoundError:
        return None
    if isinstance(value, str) and value.endswith(" --start --background"):
        target = Path(value.removesuffix(" --start --background").strip('"'))
        if target.is_absolute() and target.suffix.lower() == ".exe" and '"' not in str(target):
            return target
    return None
