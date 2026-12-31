import ctypes
from concurrent.futures import Future
from datetime import datetime, timedelta
from ctypes.wintypes import RECT
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox
import monitor_ui as ui
import startup
import storage
import os
import sys
from pathlib import Path
import fgmon as f

CORNERS = ("左上", "右上", "左下", "右下")
ICON_PATH = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "FangguoMonitor.ico"


def create_tray(events):
    import pystray
    from PIL import Image

    image = Image.open(ICON_PATH).convert("RGBA")
    menu = pystray.Menu(
        pystray.MenuItem("显示主窗口", lambda: events.put(("restore", "")), default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出监控", lambda: events.put(("exit", ""))),
    )
    icon = pystray.Icon("FangguoMonitor", image, "方果批次监控", menu)
    icon.run_detached()
    return icon


def position(corner, width, height):
    if sys.platform == "darwin":
        from AppKit import NSScreen
        screen = NSScreen.screens()[0]
        area = screen.visibleFrame()
        left = int(area.origin.x)
        top = int(screen.frame().size.height - area.origin.y - area.size.height)
        r = RECT(left, top, left + int(area.size.width), top + int(area.size.height))
    else:
        r = RECT()
    if sys.platform == "win32" and not ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0):
        raise ctypes.WinError()
    x = r.left+16 if corner.startswith("左") else r.right-width-16
    y = r.top+16 if corner.endswith("上") else r.bottom-height-16
    return max(r.left,x), max(r.top,y)


def next_summary(now):
    start = now.replace(minute=0, second=0, microsecond=0)
    for hour in (10, 13, 15, 17):
        slot = start.replace(hour=hour)
        if now < slot + timedelta(minutes=1):
            return slot
    return start.replace(hour=10) + timedelta(days=1)


class ScanSession:
    def __init__(self, events, now):
        self.events = events
        self.next_slot = next_summary(now)

    def push(self, alerts):
        shown = Future()
        self.events.put(("batch", ("\n\n".join(map(f.format_alert_text, alerts)), shown)))
        shown.result(timeout=10)

    def scan(self, page, cfg, state, now):
        # Skip expired slots after sleep or a prolonged outage.
        if now >= self.next_slot + timedelta(minutes=5):
            self.next_slot = next_summary(now)
        result = f.scan_cycle(page, cfg, state, self, baseline=not state)
        slot = self.next_slot
        if now < slot or result["status"] != "ok":
            return result
        key = slot.isoformat(timespec="minutes")
        if state.get("_last_summary") != key:
            today = [b for b in result["void_batches"]
                     if b["dateTime"][:10] == slot.date().isoformat()]
            today.sort(key=lambda b: b["batchNo"], reverse=True)
            total = sum(b["voidCount"] for b in today)
            head = f"{slot:%H:%M} 今日作废汇总 · {len(today)} 个批次，共 {total} 条"
            lines = [f'批次 {b["batchNo"]}    作废 {b["voidCount"]} 条' for b in today]
            self.events.put(("alert", "\n".join([head, *lines])))
            state["_last_summary"] = key
            f.write_json(f.STATE_FILE, state)
            f.log(head)
        self.next_slot = next_summary(slot + timedelta(minutes=1))
        return result


def worker(events, stop, cfg, visible):
    channel = f.select_browser(cfg["browser"])
    visible = visible or not f.has_profile(channel)
    name = f.BROWSERS[channel]
    from playwright.sync_api import sync_playwright
    state = f.read_json(f.STATE_FILE, {})
    session = ScanSession(events, datetime.now())
    failures = 0
    with sync_playwright() as pw:
        while not stop.is_set():
            try:
                f.deliver_pending(state, session)
                events.put(("status", f"等待 {name} 登录" if visible else f"正在通过 {name} 连接方果…"))
                ctx = f.launch(pw, not visible and cfg.get("headless", True), channel=channel, attempts=1)
                try:
                    page = f.open_page(ctx)
                    while not stop.is_set():
                        if page.is_closed():
                            if visible:
                                return
                            raise RuntimeError("浏览器已关闭")
                        result = session.scan(page, cfg.copy(), state, datetime.now())
                        status = result["status"]
                        if status == "login":
                            if not visible:
                                events.put(("alert", f"登录已失效，请在 {name} 窗口中重新登录。"))
                                visible = True
                                break
                            stop.wait(4)
                            continue
                        if status == "error":
                            raise RuntimeError("扫描失败，请检查网络或日志")
                        failures = 0
                        pending = sum(isinstance(v,dict) and v.get("pending",False) for v in state.values())
                        info = ("未查到批次，请检查日期或权限" if status == "empty" else
                                f'{result["summary"]} · 本轮提醒 {result["alerts"]} 个批次 · 待补查 {pending} 个批次')
                        events.put(("status", info))
                        if visible:
                            visible = False
                            break
                        until_slot = (session.next_slot - datetime.now()).total_seconds()
                        delay = max(15, int(cfg["interval_sec"]))
                        if status == "empty" and until_slot <= 0:
                            stop.wait(min(delay, 60))
                        else:
                            stop.wait(min(delay, max(0, until_slot)))
                finally:
                    ctx.close()
            except Exception as exc:
                failures += 1
                msg = (str(exc).strip() or type(exc).__name__).splitlines()[0][:110]
                delay = f.retry_delay(failures)
                remaining = (session.next_slot - datetime.now()).total_seconds()
                if remaining > 0:
                    delay = min(delay, max(1, int(remaining) + 1))
                f.log(msg)
                events.put(("status", msg + f"，{delay} 秒后重试"))
                if failures == 3:
                    events.put(("alert","连续三次连接或扫描失败，请检查监控窗口。"))
                stop.wait(delay)


class App:
    def __init__(self, root):
        self.root = root
        root.title("方果  ·  批次作废监控")
        if sys.platform == "win32":
            root.iconbitmap(str(ICON_PATH))
        root.option_add("*Font", (ui.FONT,10))
        self.cfg = dict(f.DEFAULT_CONFIG, **f.read_json(f.CONFIG_FILE, {}))
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.busy = self.closing = False
        self.popup = None
        self.browser = tk.StringVar(value=f.BROWSERS.get(self.cfg.get("browser"), "自动"))
        self.corner = tk.StringVar(value=self.cfg["corner"])
        self.autostart = tk.BooleanVar()
        try:
            self.autostart.set(startup.enabled())
        except OSError as exc:
            messagebox.showwarning("无法读取开机启动项", str(exc))
        self.sound = tk.BooleanVar(value=self.cfg["sound"])
        self.interval = tk.StringVar(value=self.cfg["interval_sec"])
        self.days = tk.StringVar(value=self.cfg["lookback_days"])
        ui.dashboard(self, root, ICON_PATH, CORNERS)
        self.tray = None
        if sys.platform == "darwin":
            root.protocol("WM_DELETE_WINDOW", root.iconify)
            root.createcommand("tk::mac::Quit", self.close)
        else:
            try:
                self.tray = create_tray(self.events)
            except Exception as exc:
                self.record(f"托盘初始化失败：{exc}")
            root.protocol("WM_DELETE_WINDOW",self.hide)
            root.bind("<Unmap>", self.on_minimize)
        root.after(150,self.poll)

    def background(self):
        if not self.busy or self.closing:
            self.root.deiconify()
        elif sys.platform == "darwin":
            self.root.iconify()
        elif self.tray and self.tray.visible:
            self.root.withdraw()
        else:
            self.root.deiconify()
            self.record("托盘暂不可用，已保留主窗口。")

    def on_minimize(self, event):
        if event.widget is self.root and self.root.state() == "iconic":
            self.root.after_idle(self.hide)

    def hide(self):
        if self.closing:
            return
        if self.tray and self.tray.visible:
            self.root.withdraw()
        else:
            self.root.deiconify()
            if messagebox.askyesno("方果", "托盘暂不可用。是否退出监控？", default="no"):
                self.close()

    def restore(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def record(self, msg, kind="status"):
        t = self.history
        t.configure(state="normal")
        head, _, more = msg.partition("\n")
        t.insert("1.0", time.strftime("%H:%M:%S\t"), "time",
                 "提醒\t" if kind == "alert" else "状态\t", kind,
                 head+"\n", "detail", more+"\n" if more else "", "extra")
        t.delete("500.0", "end")
        t.configure(state="disabled")
        t.yview_moveto(0)

    def save(self):
        try:
            sec,days=int(self.interval.get()),int(self.days.get())
            if not 15<=sec<=86400 or not 1<=days<=365:
                raise ValueError
        except ValueError:
            messagebox.showwarning("检查设置","扫描间隔请输入 15 至 86400 秒，查询天数请输入 1 至 365 天。")
            return False
        channel = next(k for k, v in f.BROWSERS.items() if v == self.browser.get())
        new=dict(self.cfg,browser=channel,corner=self.corner.get(),sound=self.sound.get(),interval_sec=sec,lookback_days=days)
        try:
            f.write_json(f.CONFIG_FILE,new)
        except OSError as e:
            messagebox.showerror("无法保存",str(e))
            return False
        self.cfg.update(new)
        try:
            if self.autostart.get() != startup.enabled():
                startup.configure(self.autostart.get())
                self.record("开机自动启动监控已" + ("开启" if self.autostart.get() else "关闭"))
        except OSError as exc:
            messagebox.showerror("无法修改开机启动项", str(exc))
            return False
        self.record("已保存设置，弹窗位置为"+new["corner"])
        return True

    def manage_data(self):
        win = tk.Toplevel(self.root)
        def clean(reset):
            if self.busy or self.closing:
                messagebox.showinfo("请先停止监控", "停止监控并等待浏览器关闭后再操作。", parent=win)
                return
            title = "恢复出厂设置" if reset else "清除缓存"
            text = ("将删除当前用户的监控设置、登录资料、提醒记录、日志和诊断导出，关闭开机自启并退出程序。"
                    "旧目录副本不受影响。下次需重新登录，操作无法撤销。确定继续？"
                    if reset else "仅删除监控专用浏览器的缓存，保留登录资料、设置和提醒记录。确定继续？")
            if not messagebox.askyesno(title, text, parent=win, default="no"):
                return
            try:
                if reset:
                    startup.configure(False)
                    self.autostart.set(False)
                storage.clean(f.BASE_DIR, reset)
            except (OSError, ValueError) as exc:
                messagebox.showerror(title, f"操作未全部完成，请关闭相关浏览器并重试。\n{exc}", parent=win)
                return
            self.record(title + "完成")
            win.destroy()
            if reset:
                self.close()
        ui.data_dialog(win, ICON_PATH, f.BASE_DIR, storage.VERSION, lambda: os.startfile(f.BASE_DIR), clean)

    def preview(self):
        self.show(f.format_alert_text(dict(batchNo="A001", voidCount=4, note="新增条码",
                  orders=[dict(tid="DEMO-01", barCode="000001", position=7),
                          dict(tid="DEMO-01", barCode="000002", position=8)])), True)

    def show(self,msg,preview=False):
        if preview or not self.popup or not self.popup.winfo_exists():
            w = ui.notification(self.root, preview)

            def anchor(event):
                if event.widget is w:
                    x, y = position(w.corner, event.width, event.height)
                    if (event.x, event.y) != (x, y):
                        w.geometry(f"+{x}+{y}")
            w.bind("<Configure>", anchor, add="+")
            if not preview:
                self.popup = w
        else:
            w = self.popup
        ui.append_notice(w, msg)
        corner = self.corner.get() if preview else self.cfg["corner"]
        w.corner = corner
        w.update_idletasks()
        x, y = position(corner, w.winfo_reqwidth(), w.winfo_reqheight())
        w.geometry(f"+{x}+{y}")
        w.deiconify()
        w.lift()
        if self.sound.get() if preview else self.cfg["sound"]:
            w.bell()
        return w

    def switch(self):
        if self.busy:
            self.stop.set()
            self.toggle.configure(state="disabled")
            self.status.configure(text="正在停止，请等待当前请求结束…")
        else:
            self.start(False)

    def start(self,visible):
        if self.busy or not self.save():
            return
        self.busy=True
        self.stop.clear()
        self.toggle.configure(text="■   停止监控")
        ui.paint(self.toggle, "stop")
        self.browser_box.configure(state="disabled")
        self.login.configure(state="disabled")
        def run():
            try:
                worker(self.events,self.stop,self.cfg,visible)
            except (Exception, SystemExit) as e:
                if isinstance(e, SystemExit):
                    e = RuntimeError("监控组件加载失败，请从托盘退出程序，再重新打开当前版本。")
                f.log(f"监控异常停止：{e}")
                self.events.put(("alert",str(e)))
            finally:
                self.events.put(("done","已停止"))
        threading.Thread(target=run,daemon=True).start()

    def poll(self):
        while not self.events.empty():
            kind,msg=self.events.get()
            if kind == "batch":
                text, shown = msg
                try:
                    self.record(text, "alert")
                    self.show(text)
                except Exception as exc:
                    shown.set_exception(exc)
                else:
                    shown.set_result(None)
                continue
            if kind=="restore":
                self.restore()
                continue
            if kind=="exit":
                self.close()
                continue
            self.record(msg, kind)
            if kind=="alert":
                self.show(msg)
            elif kind=="done":
                self.busy=False
                self.toggle.configure(text="▶   开始监控",state="normal")
                ui.paint(self.toggle, "green")
                self.browser_box.configure(state="readonly")
                self.login.configure(state="normal")
                self.status.configure(text=msg)
            elif not self.stop.is_set():
                self.status.configure(text=time.strftime("●   %H:%M:%S    ")+msg)
        if self.closing and not self.busy:
            if self.tray:
                self.tray.stop()
            self.root.destroy()
        else:
            self.root.after(150,self.poll)

    def close(self):
        self.closing=True
        if self.busy and not self.stop.is_set():
            self.switch()


def choose_legacy(previous):
    from tkinter import filedialog
    candidates = [f.APP_DIR]
    if previous:
        candidates.append(previous.parent)
    try:
        from win32com.client.dynamic import Dispatch
        shell = Dispatch("WScript.Shell")
        link = Path(shell.SpecialFolders("Desktop")) / "方果批次监控.lnk"
        if link.is_file():
            target = Path(shell.CreateShortcut(str(link)).TargetPath)
            if target.is_absolute():
                candidates.append(target.parent)
    except Exception:
        pass  # Folder selection is also available without Windows Script Host.
    for folder in candidates:
        if storage.legacy(folder):
            return folder
    answer = messagebox.askyesnocancel("首次使用", "是否从旧版导入登录资料、设置和提醒记录？\n\n"
                                      "选“是”选择旧程序所在文件夹。\n选“否”按新用户初始化。")
    if answer is False:
        return None
    folder = answer and filedialog.askdirectory(title="选择旧版方果批次监控所在目录", mustexist=True)
    if not folder:
        raise InterruptedError
    return Path(folder)


def prepare_windows():
    previous = startup.windows_target() if getattr(sys, "frozen", False) else None
    storage.prepare(f.BASE_DIR, lambda: choose_legacy(previous))
    if previous and previous != Path(sys.executable):
        try:
            startup.configure(True)
        except OSError as exc:
            messagebox.showwarning("开机自启路径未更新", str(exc))


def main(start=False, options=None, background=False):
    if sys.platform == "win32":
        ctypes.windll.user32.SetProcessDPIAware()
    root=tk.Tk()
    lock=f.acquire_lock()
    if not lock:
        root.withdraw()
        if not background:
            messagebox.showinfo("方果","已有监控程序运行或端口 50573 被占用。升级前请先从系统托盘或程序坞退出旧版，再打开新版。")
        root.destroy()
    else:
        if sys.platform == "win32":
            root.withdraw()
            try:
                prepare_windows()
            except InterruptedError:
                root.destroy()
                return
            except (OSError, ValueError) as exc:
                messagebox.showerror("数据初始化失败", f"{exc}\n未启动监控，原始数据已保留。")
                root.destroy()
                return
        app=App(root)
        if sys.platform == "win32":
            ui.center_on_open(root)
            if not background:
                root.deiconify()
        if options:
            app.days.set(options["lookback_days"])
            app.cfg["headless"] = options["headless"]
        if start:
            app.start(False)
        if background:
            root.after(800, app.background)
        root.mainloop()


if __name__ == "__main__":
    main("--start" in sys.argv, background="--background" in sys.argv)
