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
        "danger": ("#fff5f5", "#efbdc5", "#bd3949"),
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


def setting_switch(parent, title, variable):
    def track(on):
        image = Image.new("RGBA", (114, 60))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((0, 0, 101, 59), radius=30, fill=GREEN if on else "#94a7bb")
        x = 48 if on else 6
        draw.ellipse((x, 6, x+47, 53), fill=WHITE)
        return ImageTk.PhotoImage(image.resize((38, 20), Image.Resampling.LANCZOS))

    off, on = track(False), track(True)
    switch = tk.Checkbutton(parent, text=title, variable=variable, image=off, selectimage=on,
                            indicatoron=False, compound="left", bg=WHITE, selectcolor=WHITE,
                            activebackground=WHITE, fg=INK, bd=0, relief="flat", cursor="hand2")
    switch.photos = off, on
    return switch


def setting_field(parent, variable, limits=None):
    # Keep native keyboard and validation behavior inside a shared rounded border.
    frame, inner = panel(parent, WHITE, "#c6d4e3", padx=6, pady=2)
    kind = "Spinbox" if limits else "Combobox"
    style = ttk.Style(parent)
    name = "Settings.T" + kind
    style.layout(name, [(kind + ".textarea", {"sticky": "nswe"})])
    style.configure(name, foreground=INK, background=WHITE, fieldbackground=WHITE)
    style.map(name, foreground=[("disabled", MUTED)], fieldbackground=[("disabled", WHITE),
                                                                       ("readonly", WHITE)])
    opts = dict(textvariable=variable, style=name, width=7, justify="center", font=(FONT, 10))
    if limits:
        field = ttk.Spinbox(inner, from_=limits[0], to=limits[1], **opts)
        for side, symbol, event in [("left", "−", "<<Decrement>>"), ("right", "+", "<<Increment>>")]:
            tk.Button(inner, text=symbol, font=(FONT, 10, "bold"), fg=GREEN, bg=WHITE,
                      activebackground=BG, activeforeground=GREEN, relief="flat", bd=0,
                      padx=0, pady=0, width=2, cursor="hand2", repeatdelay=450, repeatinterval=90,
                      command=lambda e=event: field.event_generate(e)).pack(side=side)
    else:
        field = ttk.Combobox(inner, state="readonly", values=("自动", "Edge", "Chrome"), **opts)
        arrow = tk.Canvas(inner, width=22, height=22, bg=WHITE, highlightthickness=0)
        arrow.place(relx=1, rely=0.5, anchor="e")
        arrow.create_line(6, 9, 11, 14, 16, 9, fill=MUTED, width=2)
        arrow.bind("<Button-1>", lambda e: field.event_generate("<Button-1>", x=5, y=5))
    field.pack(side="left", fill="both", expand=True)
    return frame, field


def center_on_open(win, parent=None):
    """Position the decorated Windows frame once, including deferred tray restores."""
    if sys.platform != "win32":
        return
    from ctypes.wintypes import RECT, HWND
    user = ctypes.windll.user32

    def frame(widget):
        rect = RECT()
        hwnd = HWND(user.GetParent(widget.winfo_id()))
        if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise ctypes.WinError()
        return rect

    def mapped(event):
        if event.widget is not win:
            return
        win.unbind("<Map>", binding)
        box = frame(win)
        if parent:
            area = frame(parent)
        else:
            area = RECT()
            if not user.SystemParametersInfoW(48, 0, ctypes.byref(area), 0):
                area = RECT(0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
        x = area.left + max(0, (area.right - area.left - (box.right - box.left)) // 2)
        y = area.top + max(0, (area.bottom - area.top - (box.bottom - box.top)) // 2)
        win.geometry(f"+{x}+{y}")

    binding = win.bind("<Map>", mapped, add="+")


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
    heading = tk.Frame(box, bg=WHITE)
    heading.pack(fill="x", pady=(0, 8))
    label(heading, "⚙   监控设置", 12, INK, True).pack(side="left")
    for title, var in [("提示音", app.sound), ("开机自动启动监控", app.autostart)]:
        setting_switch(heading, title, var).pack(side="right", padx=(18, 0))
    tk.Frame(box, height=1, bg=LINE).pack(fill="x", pady=(0, 7))

    actions = tk.Frame(box, bg=WHITE)
    actions.pack(side="right")
    action(actions, "✓   保存设置", app.save, 112, "green").pack(pady=(0, 9))
    action(actions, "预览弹窗", app.preview, 112).pack()
    tk.Frame(box, bg=LINE, width=1).pack(side="right", fill="y", padx=16)
    fields = tk.Frame(box, bg=WHITE)
    fields.pack(fill="x")
    browser, app.browser_box = setting_field(fields, app.browser)
    interval, _ = setting_field(fields, app.interval, (15, 86400))
    days, _ = setting_field(fields, app.days, (1, 365))
    controls = [("登录浏览器", browser), ("扫描间隔（秒）", interval), ("查询天数", days)]
    for col, (title, control) in enumerate(controls):
        fields.columnconfigure(col * 2, weight=1, uniform="field")
        if col:
            fields.columnconfigure(col * 2 - 1, minsize=16)
        label(fields, title, color=MUTED).grid(row=0, column=col * 2, sticky="w")
        control.grid(row=1, column=col * 2, pady=(4, 0), sticky="nsew")

    row = tk.Frame(box, bg=WHITE)
    row.pack(fill="x", pady=(10, 0))
    label(row, "弹窗位置", color=MUTED).pack(side="left", padx=(0, 12))
    options = {}
    for name in corners:
        btn = action(row, "", lambda c=name: app.corner.set(c), 98, height=33)
        btn.pack(side="left", expand=True)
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
    current = 0

    def select(index):
        for i, btn in enumerate(nav):
            paint(btn, "selected" if i == index else "nav")

    def navigate(index):
        nonlocal current
        current = index
        settings.pack_forget()
        history.pack_forget()
        if index != 1:
            settings.pack(fill="x", pady=(0, 10))
        if index != 2:
            history.pack(fill="both", expand=True)
        app.title.configure(text=["批次作废监控", "运行记录", "监控设置"][index])
        select(index)

    def manage():
        select(3)
        try:
            app.manage_data()
        finally:
            if root.winfo_exists():
                select(current)
    for i, title in enumerate(["⌂    监控首页", "◷    运行记录", "⚙    监控设置"]):
        btn = action(side, title, lambda n=i: navigate(n), 116, "nav", 43)
        btn.pack(pady=3)
        nav.append(btn)
    if MAC:
        action(side, "退出监控", app.close, 116, "nav").pack(side="bottom")
    else:
        data = action(side, "▤    数据管理", manage, 116, "nav", 43)
        data.pack(pady=3)
        nav.append(data)
    action(side, "ⓘ    关于方果", lambda: messagebox.showinfo("关于方果",
           "方果 · 批次作废监控\n\n"+("从程序坞恢复窗口，⌘Q 退出。" if MAC else "单击托盘图标恢复窗口，右键可退出监控。"), parent=root),
           116, "nav").pack(side="bottom")
    navigate(0)
    root.update_idletasks()
    min_width = max(852, root.winfo_reqwidth())
    # Leave space for the log scrollbar and longer batch counts at startup.
    width = max(880, min_width)
    height = max(560, root.winfo_reqheight())
    root.minsize(min_width, height - 60)
    root.geometry(f"{width}x{height}")


def data_dialog(win, icon, path, version, open_folder, clean):
    win.withdraw()
    win.title("数据管理")
    win.transient(win.master)
    win.iconbitmap(str(icon))
    win.resizable(False, False)
    win.configure(bg=BG, padx=16, pady=15)
    header = tk.Frame(win, bg=BG)
    header.pack(fill="x", pady=(0, 12))
    label(header, "▤   数据管理", 14, INK, True).pack(side="left")
    label(header, f"数据格式版本 {version}", 10, MUTED).pack(side="right")
    card, body = panel(win, padx=16, pady=2)
    card.pack(fill="both", expand=True)
    rows = [
        ("当前用户数据", str(path), "打开数据目录", open_folder, "green"),
        ("浏览器缓存", "保留登录资料、监控设置和提醒记录。", "清除缓存", lambda: clean(False), "plain"),
        ("恢复出厂设置", "删除本机监控数据并关闭自启，下次需重新登录。", "恢复出厂设置", lambda: clean(True), "danger"),
    ]
    for i, (title, description, caption, command, tone) in enumerate(rows):
        if i:
            tk.Frame(body, bg=LINE, height=1).pack(fill="x")
        row = tk.Frame(body, bg=WHITE)
        row.pack(fill="x", pady=14)
        action(row, caption, command, 124, tone).pack(side="right", padx=(18, 0))
        label(row, title, 11, INK, True).pack(anchor="w")
        label(row, description, 10, MUTED, wraplength=430, justify="left").pack(anchor="w", pady=(4, 0))
    label(win, "清除缓存或恢复出厂设置前，请先停止监控。", 10, MUTED).pack(anchor="w", pady=(11, 0))
    win.bind("<Escape>", lambda event: win.destroy())
    win.update_idletasks()
    center_on_open(win, win.master)
    win.deiconify()
    win.grab_set()
    win.focus_set()
    win.wait_window()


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
    header = tk.Frame(w, bg=NAV, padx=10, pady=2)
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
    body = tk.Frame(w, bg=WHITE, padx=9, pady=7)
    body.pack(fill="both", expand=True)
    card, box = panel(body, "#fdf3f4", "#fdf3f4", 10, 5)
    card.pack(fill="both", expand=True)
    w.content = scroll_text(box, 5, box["bg"])
    w.content.configure(width=38, spacing2=2, spacing3=2, pady=2)
    w.content.bind("<Map>", lambda e: fit_notice(e.widget))
    w.content.tag_configure("codes", lmargin2=69)
    w.content.tag_configure("heading", font=(FONT, 11, "bold"), spacing3=5)
    w.content.tag_configure("warning", foreground="#d94754", font=(FONT, 11, "bold"))
    w.content.tag_configure("field", foreground=MUTED)
    action(body, "知道了", w.destroy, 86, "green", 29).pack(side="right", pady=(6, 0))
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
        match = re.fullmatch(
            r"(\d+:\d+)\s+批次 (\S+)(?:  序号 (\S+))? · "
            r"(?:本次新增 (\d+) 条  )?批次作废总数 (\d+) 条\s*(.*)", head)
        if not match:
            t.insert("insert", head, "heading")
            if detail:
                t.insert("insert", "\n"+detail)
            continue
        stamp, batch, positions, added, count, note = match.groups()
        t.insert("insert", "●  ", "warning")
        t.insert("insert", "批次作废提醒    "+stamp, "heading")
        t.insert("insert", "\n批次号　　 ", "field")
        t.insert("insert", batch)
        t.insert("insert", "    序号  ", "field")
        t.insert("insert", positions or "—")
        if added:
            t.insert("insert", "\n本次新增　 ", "field")
            t.insert("insert", added+" 条", "warning")
        t.insert("insert", ("    " if added else "\n")+"批次作废总数  ", "field")
        t.insert("insert", count+" 条")
        if note:
            t.insert("insert", "\n"+note, "field")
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
    lines = int(t.index("end-1c").split(".")[0])
    t.configure(state="disabled", height=min(10, lines))
    t.yview_moveto(0)

    if t.winfo_ismapped():
        fit_notice(t)


def fit_notice(t):
    # Tk can measure wrapped barcodes only after the window has a width.
    if int(t["height"]) < 10:
        lines = t.count("1.0", "end", "displaylines")
        if lines:
            t.configure(height=min(10, lines[0]))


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


