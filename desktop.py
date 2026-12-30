import ctypes
from datetime import datetime, timedelta
from ctypes.wintypes import RECT
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
import sys
import fgmon as f

INK, GREEN, BG = "#153246", "#08776b", "#eef3f6"
CORNERS = ("左上", "右上", "左下", "右下")


def create_tray(events):
    import pystray
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, 63, 63), radius=14, fill=GREEN)
    draw.line([(12, 33), (26, 47), (51, 17)], fill="white", width=8)
    menu = pystray.Menu(
        pystray.MenuItem("显示主窗口", lambda: events.put(("restore", "")), default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出监控", lambda: events.put(("exit", ""))),
    )
    icon = pystray.Icon("FangguoMonitor", image, "方果批次监控", menu)
    icon.run_detached()
    return icon


def position(corner, width, height):
    r = RECT()
    if not ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0):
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
        self.events.put(("alert", "\n\n".join(map(f.format_alert_text, alerts))))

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
    from playwright.sync_api import sync_playwright
    state = f.read_json(f.STATE_FILE, {})
    session = ScanSession(events, datetime.now())
    failures = 0
    with sync_playwright() as pw:
        while not stop.is_set():
            try:
                events.put(("status", "等待 Edge 登录" if visible else "正在连接方果…"))
                ctx = f.launch(pw, not visible, attempts=1)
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
                                events.put(("alert", "登录已失效，请在 Edge 窗口中重新登录。"))
                                visible = True
                                break
                            stop.wait(4)
                            continue
                        if status == "error":
                            raise RuntimeError("扫描失败，请检查网络或日志")
                        failures = 0
                        pending = sum(isinstance(v,dict) and v.get("pending",False) for v in state.values())
                        info = ("未查到批次，请检查日期或权限" if status == "empty" else
                                f'{result["rows"]} 个批次 · {result["offenders"]} 个有作废 · {result["alerts"]} 条变动提醒 · {pending} 个待补查')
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
                msg = str(exc).splitlines()[0][:110] or type(exc).__name__
                f.log(msg)
                events.put(("status", msg + "，20 秒后重试"))
                if failures == 3:
                    events.put(("alert","连续三次连接或扫描失败，请检查监控窗口。"))
                stop.wait(20)


class App:
    def __init__(self, root):
        self.root = root
        root.title("方果  ·  批次作废监控")
        root.configure(bg=BG)
        root.option_add("*Font", ("Microsoft YaHei UI",10))
        self.cfg = dict(f.DEFAULT_CONFIG, **f.read_json(f.CONFIG_FILE, {}))
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.busy = self.closing = False
        self.popup = None
        self.corner = tk.StringVar(value=self.cfg["corner"])
        self.sound = tk.BooleanVar(value=self.cfg["sound"])
        self.interval = tk.StringVar(value=self.cfg["interval_sec"])
        self.days = tk.StringVar(value=self.cfg["lookback_days"])
        top = tk.Frame(root,bg=INK,padx=22,pady=16)
        top.pack(fill="x")
        tk.Label(top,text="批次作废监控",bg=INK,fg="white",font=("Microsoft YaHei UI",16,"bold")).pack(anchor="w")
        self.status = tk.Label(top,text="已停止   ·   首次使用请先登录方果",bg=INK,fg="#97e5d9",wraplength=520,justify="left")
        self.status.pack(anchor="w",pady=(5,0))
        def card():
            box = tk.Frame(root,bg="white",padx=18,pady=14)
            box.pack(fill="both",padx=16,pady=(12,0))
            return box
        controls = card()
        self.toggle = self.button(controls,"开始监控",self.switch,True)
        self.login = self.button(controls,"登录方果",lambda:self.start(True))
        self.button(controls,"收起到托盘",self.hide)
        settings = card()
        for i,(label,var) in enumerate([("扫描间隔（秒）",self.interval),("查询天数",self.days)]):
            tk.Label(settings,text=label,bg="white",fg=INK).grid(row=0,column=i*2,sticky="w")
            ttk.Entry(settings,textvariable=var,width=7).grid(row=0,column=i*2+1,padx=(6,18))
        tk.Checkbutton(settings,text="提示音",variable=self.sound,bg="white").grid(row=0,column=4)
        tk.Label(settings,text="弹窗位置",bg="white",fg=INK).grid(row=1,column=0,sticky="w",pady=14)
        corners=tk.Frame(settings,bg="white")
        corners.grid(row=1,column=1,columnspan=4,sticky="w")
        for c in CORNERS:
            tk.Radiobutton(corners,text=c,value=c,variable=self.corner,bg="white",selectcolor="#d6f4ec",indicatoron=False,relief="flat",width=7,pady=5).pack(side="left",padx=3)
        actions=tk.Frame(settings,bg="white")
        actions.grid(row=2,columnspan=5,sticky="w")
        self.button(actions,"保存设置",self.save,True)
        self.button(actions,"预览弹窗",self.preview)
        history=card()
        tk.Label(history,text="本次运行记录",fg=INK,bg="white",font=("Microsoft YaHei UI",11,"bold")).pack(anchor="w")
        self.history=self.textbox(history,8)
        tk.Label(root,text="每日汇总  10:00、13:00、15:00、17:00\n点 × 收起到托盘，单击托盘图标恢复，右键退出监控。",fg="#486478",bg=BG).pack(pady=8)
        self.tray = None
        try:
            self.tray = create_tray(self.events)
        except Exception as exc:
            self.record(f"托盘初始化失败：{exc}")
        root.protocol("WM_DELETE_WINDOW",self.hide)
        root.bind("<Unmap>", self.on_minimize)
        root.after(150,self.poll)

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

    def button(self,parent,title,action,primary=False):
        b=tk.Button(parent,text=title,command=action,bg=GREEN if primary else BG,fg="white" if primary else INK,relief="flat",padx=17,pady=6,cursor="hand2")
        b.pack(side="left",padx=(0,10))
        return b

    def textbox(self,parent,height):
        box=tk.Frame(parent,bg="white")
        box.pack(fill="both",expand=True,pady=6)
        t=tk.Text(box,width=52 if height==8 else 39,height=height,wrap="char",relief="flat",fg=INK,state="disabled")
        scroll=ttk.Scrollbar(box,command=t.yview)
        scroll.pack(side="right",fill="y")
        t.configure(yscrollcommand=scroll.set)
        t.pack(fill="both",expand=True)
        return t

    def record(self,msg):
        self.history.configure(state="normal")
        self.history.insert("1.0",time.strftime("%H:%M:%S   ")+msg+"\n\n")
        self.history.delete("500.0","end")
        self.history.configure(state="disabled")

    def save(self):
        try:
            sec,days=int(self.interval.get()),int(self.days.get())
            if not 15<=sec<=86400 or not 1<=days<=365:
                raise ValueError
        except ValueError:
            messagebox.showwarning("检查设置","扫描间隔请输入 15 至 86400 秒，查询天数请输入 1 至 365 天。")
            return False
        new=dict(self.cfg,corner=self.corner.get(),sound=self.sound.get(),interval_sec=sec,lookback_days=days)
        try:
            f.write_json(f.CONFIG_FILE,new)
        except OSError as e:
            messagebox.showerror("无法保存",str(e))
            return False
        self.cfg.update(new)
        self.record("已保存设置，弹窗位置为"+new["corner"])
        return True

    def preview(self):
        self.show("示例批次 A001   ·   新增 1 条作废\n订单 DEMO-01   条码 000001",True)

    def show(self,msg,preview=False):
        if preview or not self.popup or not self.popup.winfo_exists():
            w=tk.Toplevel(self.root)
            w.withdraw()
            w.overrideredirect(True)
            w.attributes("-topmost",True)
            w.configure(bg="white",highlightbackground=GREEN,highlightthickness=2)
            tk.Label(w,text="弹窗预览" if preview else "方果  ·  监控提醒",bg=GREEN,fg="white",anchor="w",padx=14,pady=9).pack(fill="x")
            body=tk.Frame(w,bg="white",padx=12,pady=8)
            body.pack(fill="both")
            w.content=self.textbox(body,5)
            self.button(body,"知道了",w.destroy,True)
            if preview:
                w.after(7000,w.destroy)
            else:
                self.popup=w
        else:
            w=self.popup
        w.content.configure(state="normal")
        w.content.insert("1.0",msg+"\n\n")
        w.content.see("1.0")
        w.content.configure(state="disabled")
        w.update_idletasks()
        x,y=position(self.corner.get() if preview else self.cfg["corner"],w.winfo_reqwidth(),w.winfo_reqheight())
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
        self.toggle.configure(text="停止监控")
        self.login.configure(state="disabled")
        def run():
            try:
                worker(self.events,self.stop,self.cfg,visible or not f.PROFILE_DIR.exists())
            except Exception as e:
                self.events.put(("alert",str(e)))
            finally:
                self.events.put(("done","已停止"))
        threading.Thread(target=run,daemon=True).start()

    def poll(self):
        while not self.events.empty():
            kind,msg=self.events.get()
            if kind=="restore":
                self.restore()
                continue
            if kind=="exit":
                self.close()
                continue
            self.record(msg)
            if kind=="alert":
                self.show(msg)
            elif kind=="done":
                self.busy=False
                self.toggle.configure(text="开始监控",state="normal")
                self.login.configure(state="normal")
                self.status.configure(text=msg)
            elif not self.stop.is_set():
                self.status.configure(text=time.strftime("%H:%M:%S   ")+msg)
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


if __name__=="__main__":
    ctypes.windll.user32.SetProcessDPIAware()
    root=tk.Tk()
    lock=f.acquire_lock()
    if not lock:
        root.withdraw()
        messagebox.showinfo("方果","已有监控程序运行。请单击系统托盘里的绿色对勾图标恢复窗口。")
        root.destroy()
    else:
        app=App(root)
        if "--start" in sys.argv:
            app.start(False)
        root.mainloop()
