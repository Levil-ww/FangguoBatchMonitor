"""Desktop presentation for the batch monitor."""
import ctypes
import sys
import re
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageDraw, ImageTk

NAV, INK, GREEN = "#173653", "#142b45", "#098779"
BG, LINE, MUTED = "#f2f6fb", "#dce5ef", "#587087"
WHITE = "#ffffff"
MAC = sys.platform == "darwin"
FONT = "PingFang SC" if MAC else "Microsoft YaHei UI"


def label(parent, text, size=10, color=INK, bold=False, **kw):
    return tk.Label(parent, text=text, fg=color, bg=parent["bg"], bd=0,
                    font=(FONT, size, "bold" if bold else "normal"), **kw)


def tile(width, height, fill, edge, radius=8):
    im = Image.new("RGBA", (width*3, height*3))
    ImageDraw.Draw(im).rounded_rectangle((0, 0, width*3-1, height*3-1),
        radius=radius*3, fill=fill, outline=edge, width=3)
    return ImageTk.PhotoImage(im.resize((width, height), Image.Resampling.LANCZOS))


def paint(button, tone):
    fill, edge, ink = {
        "plain": (WHITE, "#c6d4e3", INK),
        "green": (GREEN, GREEN, WHITE),
        "stop": ("#d94754", "#d94754", WHITE),
        "nav": (NAV, NAV, WHITE),
        "selected": ("#09998c", "#09998c", WHITE),
    }[tone]
    button.photo = tile(*button.dimensions, fill, edge)
    button.configure(image=button.photo, fg=ink, activeforeground=ink)


def action(parent, text, command, width=105, tone="plain", height=38):
    b = tk.Button(parent, command=command, text=text, compound="center",
                  font=(FONT, 10, "bold"), relief="flat", bd=0, padx=0, pady=0,
                  bg=parent["bg"], activebackground=parent["bg"], cursor="hand2",
                  highlightthickness=0)
    b.dimensions = width, height
    paint(b, tone)
    return b


def login_button(parent, command):
    # Classic Tk stipples the entire disabled image button, including its text.
    style = ttk.Style(parent)
    style.layout("Login.TButton", [("Button.label", {"sticky": "nsew"})])
    style.configure("Login.TButton", font=(FONT, 10, "bold"), anchor="center",
                    background=parent["bg"], foreground=INK, padding=0)
    style.map("Login.TButton", foreground=[("disabled", "#53677f")])
    normal = tile(123, 38, WHITE, "#c6d4e3")
    muted = tile(123, 38, "#e7edf5", "#cdd9e6")
    button = ttk.Button(parent, text="登录方果", command=command, style="Login.TButton",
                        compound="center", image=(normal, "disabled", muted))
    button.photos = normal, muted
    return button


def panel(parent, fill=WHITE, edge=LINE, padx=18, pady=14):
    canvas = tk.Canvas(parent, bg=parent["bg"], bd=0, highlightthickness=0,
                       width=1, height=1)
    face = canvas.create_image(0, 0, anchor="nw")
    inner = tk.Frame(canvas, bg=fill)
    inner.pack(fill="both", expand=True, padx=padx, pady=pady)

    def resize(event):
        canvas.photo = tile(event.width, event.height, fill, edge, 13)
        canvas.itemconfigure(face, image=canvas.photo)
    canvas.bind("<Configure>", resize)
    return canvas, inner


def dashboard(app, root, icon, corners):
    root.configure(bg=BG)
    side = tk.Frame(root, bg=NAV, padx=8, pady=19)
    side.pack(side="left", fill="y")
    brand = tk.Frame(side, bg=NAV)
    brand.pack(pady=(0, 8))
    with Image.open(icon) as src:
        brand.logo = ImageTk.PhotoImage(src.resize((38, 38), Image.Resampling.LANCZOS))
    tk.Label(brand, image=brand.logo, bg=NAV).pack(side="left")
    label(brand, " 方果", 18, WHITE, True).pack(side="left")
    label(side, "批次作废监控", 10, "#bed3e5").pack(pady=(0, 30))
    page = tk.Frame(root, bg=BG, padx=14, pady=14)
    page.pack(fill="both", expand=True)
    top = tk.Frame(page, bg=BG)
    top.pack(fill="x", pady=(0, 10))
    app.title = label(top, "批次作废监控", 19, INK, True)
    app.title.pack(side="left")
    app.login = login_button(top, lambda: app.start(True))
    app.toggle = action(top, "▶   开始监控", app.switch, 123, "green")
    minimize = action(top, "收起到程序坞", root.iconify, 123) if MAC else action(top, "▰   收起到托盘", app.hide, 123)
    for b in (minimize, app.login, app.toggle):
        b.pack(side="right", padx=(9, 0))
    app.status = label(page, "●   已停止    ·    首次使用请先登录方果", 10, GREEN,
                       anchor="w", justify="left", wraplength=660)
    app.status.pack(anchor="w", pady=(0, 10))
    footer = tk.Frame(page, bg=BG)
    footer.pack(side="bottom", fill="x", pady=(10, 0))
    label(footer, "◷   每日汇总", 10, INK, True).pack(side="left")
    label(footer, "     10:00     13:00     15:00     17:00", 10, MUTED).pack(side="left")
    label(footer, "关闭窗口后继续运行，⌘Q 退出" if MAC else "关闭窗口后继续在托盘运行", 9, MUTED).pack(side="right")

    settings, box = panel(page, padx=14, pady=11)
    label(box, "⚙   监控设置", 12, INK, True).pack(anchor="w", pady=(0, 12))
    browser = tk.Frame(box, bg=WHITE)
    browser.pack(side="top", anchor="w", pady=(0, 10))
    label(browser, "登录浏览器").pack(side="left")
    app.browser_box = ttk.Combobox(browser, textvariable=app.browser, state="readonly",
                                   values=("自动", "Edge", "Chrome"), width=9)
    app.browser_box.pack(side="left", padx=10)
    tk.Checkbutton(browser, text="开机自动启动监控", variable=app.autostart, bg=WHITE,
                   activebackground=WHITE, fg=INK, cursor="hand2").pack(side="left", padx=(12, 0))
    actions = tk.Frame(box, bg=WHITE)
    actions.pack(side="right")
    action(actions, "✓   保存设置", app.save, 112, "green").pack(pady=(0, 9))
    action(actions, "预览弹窗", app.preview, 112).pack()
    tk.Frame(box, bg=LINE, width=1).pack(side="right", fill="y", padx=14)
    fields = tk.Frame(box, bg=WHITE)
    fields.pack(anchor="w")
    for name, var, limit in [("扫描间隔（秒）", app.interval, 86400), ("查询天数", app.days, 365)]:
        label(fields, name).pack(side="left")
        ttk.Spinbox(fields, textvariable=var, from_=15 if var is app.interval else 1,
                    to=limit, width=7, justify="center").pack(side="left", padx=(7, 20), ipady=4)
    tk.Checkbutton(fields, text="提示音", variable=app.sound, bg=WHITE,
                   activebackground=WHITE, fg=INK, cursor="hand2").pack(side="left")
    row = tk.Frame(box, bg=WHITE)
    row.pack(anchor="w", pady=(11, 0))
    label(row, "弹窗位置").pack(side="left", padx=(0, 18))
    options = {}
    for name in corners:
        btn = action(row, "", lambda c=name: app.corner.set(c), 83, height=35)
        btn.pack(side="left", padx=(0, 7))
        options[name] = btn

    def select(*_):
        for name, btn in options.items():
            chosen = name == app.corner.get()
            btn.configure(text=name+("  ✓" if chosen else ""))
            paint(btn, "green" if chosen else "plain")
    app.corner.trace_add("write", select)
    select()

    history, log = panel(page, padx=14, pady=11)
    label(log, "☷   运行记录", 12, INK, True).pack(anchor="w", pady=(0, 10))
    table_head = tk.Frame(log, bg="#edf2f8", pady=7)
    table_head.pack(fill="x")
    time_width, kind_width = 80, 55
    detail_start = time_width + kind_width
    for title, width in [("时间", time_width), ("类型", kind_width), ("记录详情", 150)]:
        cell = tk.Frame(table_head, bg=table_head["bg"], width=width, height=22)
        cell.pack(side="left")
        cell.pack_propagate(False)
        label(cell, title, 10, INK, True).pack(anchor="w", padx=9)
    app.history = scroll_text(log, 5, WHITE)
    app.history.configure(tabs=(time_width, detail_start), padx=9, spacing1=6, spacing3=6)
    app.history.tag_configure("time", foreground=MUTED)
    app.history.tag_configure("status", foreground=GREEN)
    app.history.tag_configure("alert", foreground="#bd3949")
    app.history.tag_configure("detail", lmargin2=detail_start)
    app.history.tag_configure("extra", lmargin1=detail_start, lmargin2=detail_start)
    nav = []

    def navigate(index):
        settings.pack_forget()
        history.pack_forget()
        if index != 1:
            settings.pack(fill="x", pady=(0, 10))
        if index != 2:
            history.pack(fill="both", expand=True)
        app.title.configure(text=["批次作废监控", "运行记录", "监控设置"][index])
        for i, btn in enumerate(nav):
            paint(btn, "selected" if i == index else "nav")
    for i, title in enumerate(["⌂    监控首页", "◷    运行记录", "⚙    监控设置"]):
        btn = action(side, title, lambda n=i: navigate(n), 116, "nav", 43)
        btn.pack(pady=3)
        nav.append(btn)
    if MAC:
        action(side, "退出监控", app.close, 116, "nav").pack(side="bottom")
    action(side, "ⓘ    关于方果", lambda: messagebox.showinfo("关于方果",
           "方果 · 批次作废监控\n\n"+("从程序坞恢复窗口，⌘Q 退出。" if MAC else "单击托盘图标恢复窗口，右键可退出监控。"), parent=root),
           116, "nav").pack(side="bottom")
    navigate(0)
    root.update_idletasks()
    width = max(852, root.winfo_reqwidth())
    height = max(560, root.winfo_reqheight())
    root.minsize(width, height - 60)
    root.geometry(f"{width}x{height}")


def scroll_text(parent, height, bg):
    t = tk.Text(parent, width=1, height=height, wrap="word", relief="flat", bd=0,
                highlightthickness=0, bg=bg, fg=INK, spacing2=3, state="disabled")
    bar = ttk.Scrollbar(parent, command=t.yview)
    def sync(first, last):
        if float(first) <= 0 and float(last) >= 1:
            bar.pack_forget()
        elif not bar.winfo_manager():
            bar.pack(side="right", fill="y", before=t)
        bar.set(first, last)
    t.configure(yscrollcommand=sync)
    t.pack(fill="both", expand=True)
    return t

def notification(root, preview):
    w = tk.Toplevel(root)
    w.withdraw()
    w.overrideredirect(True)
    w.attributes("-topmost", True)
    w.configure(bg="#b7c8d9", padx=1, pady=1)
    header = tk.Frame(w, bg=NAV, padx=15, pady=9)
    header.pack(fill="x")
    bell = tk.Canvas(header, bg=NAV, width=24, height=24, highlightthickness=0)
    bell.pack(side="left", padx=(0, 8))
    bell.create_line(12, 3, 12, 1, fill="#23d4ba", width=2)
    bell.create_line(3, 18, 6, 15, 6, 4, 12, 3, 18, 4, 18, 15, 21, 18,
                     smooth=True, fill="#23d4ba", width=2)
    bell.create_line(3, 18, 21, 18, fill="#23d4ba", width=2)
    bell.create_oval(10, 20, 14, 22, fill="#23d4ba", outline="")
    label(header, "弹窗预览" if preview else "监控提醒", 11, WHITE, True).pack(side="left")
    tk.Button(header, text="×", command=w.destroy, font=(FONT, 13), bg=NAV, fg=WHITE,
              activebackground=NAV, activeforeground=WHITE, bd=0, padx=3, pady=0,
              cursor="hand2").pack(side="right")
    body = tk.Frame(w, bg=WHITE, padx=14, pady=13)
    body.pack(fill="both", expand=True)
    card, box = panel(body, "#fdf3f4", "#fdf3f4", 14, 10)
    card.pack(fill="both", expand=True)
    w.content = scroll_text(box, 5, box["bg"])
    w.content.configure(width=46, spacing3=4)
    w.content.tag_configure("codes", lmargin2=69)
    w.content.tag_configure("heading", font=(FONT, 11, "bold"), spacing3=7)
    w.content.tag_configure("warning", foreground="#d94754", font=(FONT, 11, "bold"))
    w.content.tag_configure("field", foreground=MUTED)
    action(body, "知道了", w.destroy, 108, "green", 35).pack(side="right", pady=(11, 0))
    if not MAC:
        w.bind("<Configure>", lambda e: round_window(w) if e.widget is w else None)
    if preview:
        w.after(7000, w.destroy)
    return w


def append_notice(w, msg):
    t = w.content
    t.configure(state="normal")
    if t.compare("end-1c", ">", "1.0"):
        t.insert("1.0", "\n\n")
    t.mark_set("insert", "1.0")
    for i, block in enumerate(msg.split("\n\n")):
        if i:
            t.insert("insert", "\n\n")
        head, _, detail = block.partition("\n")
        match = re.fullmatch(r"(\d+:\d+)\s+批次 (\S+) · 当前作废 (\d+) 条\s*(.*)", head)
        if not match:
            t.insert("insert", head, "heading")
            if detail:
                t.insert("insert", "\n"+detail)
            continue
        stamp, batch, count, note = match.groups()
        t.insert("insert", "●  ", "warning")
        t.insert("insert", "批次作废提醒    "+stamp, "heading")
        t.insert("insert", "\n批次号　　 ", "field")
        t.insert("insert", batch)
        t.insert("insert", "\n当前作废　 ", "field")
        t.insert("insert", count+" 条    "+note)
        detail = detail.strip()
        if detail.startswith("订单 "):
            for order in detail[3:].split("）、"):
                number, _, codes = order.rstrip("）").partition("（条码 ")
                t.insert("insert", "\n订单信息　 ", "field")
                t.insert("insert", number)
                if codes:
                    t.insert("insert", "\n条码　　　 ", "field")
                    t.insert("insert", codes.replace("、", "   "), "codes")
        elif detail:
            t.insert("insert", "\n"+detail)
    t.configure(state="disabled", height=min(10, int(t.index("end-1c").split(".")[0])+1))
    t.yview_moveto(0)


def round_window(w):
    # Tk owns the outer HWND. Windows takes ownership of a successful region.
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    user.GetParent.restype = gdi.CreateRoundRectRgn.restype = ctypes.c_void_p
    hwnd = user.GetParent(ctypes.c_void_p(w.winfo_id()))
    size = w.winfo_width(), w.winfo_height()
    if getattr(w, "rounded_size", None) == size:
        return
    w.rounded_size = size
    region = ctypes.c_void_p(gdi.CreateRoundRectRgn(0, 0, w.winfo_width()+1,
                                                   w.winfo_height()+1, 26, 26))
    if region and not user.SetWindowRgn(ctypes.c_void_p(hwnd), region, True):
        gdi.DeleteObject(region)


