# -*- coding: utf-8 -*-
"""
方果 ERP 批次作废监控（本机版）

后台定时调用方果 ERP 的批次接口，发现某个批次的作废数量变化时，
在本机弹窗提醒：批次号 + 作废订单号（附带条码）。

常用命令：
    python fgmon.py            后台常驻监控（默认每 60 秒扫一次）
    python fgmon.py --login    首次登录：弹出可见浏览器窗口，手动登录后自动保存
    python fgmon.py --once     只扫一次，打印识别结果（核对用，不弹窗）
    python fgmon.py --dump     扫一次并把接口原始返回导出到 dump/
    python fgmon.py --visible  监控时也显示浏览器窗口（调试用）
    python fgmon.py --reset    清空已提醒记录
"""

import argparse
import os
import json
import logging
from contextlib import closing
import queue
import socket
import sys
import threading
import time
import traceback
import webbrowser
from concurrent.futures import Future
from logging.handlers import RotatingFileHandler
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
APP_DIR = BASE_DIR
if sys.platform == "win32":
    BASE_DIR = Path(os.environ["LOCALAPPDATA"]) / "FangguoBatchMonitor"
if sys.platform == "darwin":
    BASE_DIR = Path.home() / "Library/Application Support/FangguoBatchMonitor"
    BASE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)

BROWSERS = {"auto": "自动", "msedge": "Edge", "chrome": "Chrome"}

CONFIG_FILE = BASE_DIR / "config.json"
STATE_FILE = BASE_DIR / "state.json"
LOG_FILE = BASE_DIR / "fgmon.log"
DUMP_DIR = BASE_DIR / "dump"

LIST_URL = "https://fangguo.com/factory/usual/batchManage"
BATCH_API = "/fgapp/manufacture/factory/batch/pageList"
BATCH_ROWS_API = "/fgapp/manufacture/factory/batch/detailList"
DETAIL_API = "/fgapp/order/factory/trade/details/page"
LOCK_PORT = 50573

DEFAULT_CONFIG = {
    "browser": "auto",
    "corner": "右下",
    "interval_sec": 60,      # 扫描间隔（秒），最小 15
    "headless": True,        # 后台无窗口运行
    "sound": True,           # 弹窗时响提示音
    "lookback_days": 1,      # 往前看几天内的批次，1 = 只看当天
    "max_detail_per_scan": 5 # 每轮最多查几个批次的作废明细
}

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------- 基础工具

_log_lock = threading.Lock()


def retry_delay(failures):
    return min(120, 20 * 2 ** min(3, max(0, failures - 1)))


def log(message):
    line = "%s  %s" % (datetime.now().strftime("%H:%M:%S"), message)
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        with _log_lock:
            with closing(RotatingFileHandler(LOG_FILE, maxBytes=5*1024*1024,
                                             backupCount=3, encoding="utf-8")) as handler:
                handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S"))
                handler.emit(logging.LogRecord("monitor", logging.INFO, "", 0, message, (), None))
    except Exception:
        pass


def read_json(path, default):
    try:
        with Path(path).open("r", encoding="utf-8-sig") as fp:
            data = json.load(fp)
        return data if isinstance(data, type(default)) else default
    except Exception:
        return default


def write_json(path, data):
    try:
        tmp = Path(str(path) + ".tmp")
        with tmp.open("w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
        tmp.replace(path)
    except Exception as exc:
        log("写入 %s 失败：%s" % (Path(path).name, exc))
        raise


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    saved = read_json(CONFIG_FILE, {})
    if saved:
        cfg.update({k: v for k, v in saved.items() if k in DEFAULT_CONFIG})
    write_json(CONFIG_FILE, cfg)  # 每次写回，保证新增配置项也能在文件里看到
    return cfg


def acquire_lock():
    """同一时间只允许一个监控进程，避免重复弹窗。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", LOCK_PORT))
        sock.listen(1)
        return sock
    except OSError:
        sock.close()
        return None


# ---------------------------------------------------------------- 页面内调接口

# 在页面里发请求，自动带上页面自身的登录 token 和租户，避免自己维护鉴权。
API_JS = r"""
async (args) => {
  const unwrap = (raw) => {
    if (!raw) return '';
    let v = raw;
    try { const obj = JSON.parse(raw); if (obj && typeof obj === 'object' && 'v' in obj) v = obj.v; } catch (e) {}
    if (typeof v === 'string') { try { const again = JSON.parse(v); if (typeof again === 'string') v = again; } catch (e) {} }
    return String(v == null ? '' : v).replace(/^"|"$/g, '');
  };
  const token = unwrap(localStorage.getItem('ACCESS_TOKEN') || localStorage.getItem('SHARED_SESSION_TOKEN'));
  const tenant = unwrap(localStorage.getItem('LAST_LOGIN_TENANT'));
  if (!token) return { login: true };
  const headers = {
    'Content-Type': 'application/json',
    'authorization': 'Bearer ' + token,
    'tenant-id': tenant,
  };
  try {
    const get = args.method === 'GET';
    const url = get ? args.url + '?' + new URLSearchParams(args.payload) : args.url;
    const resp = await fetch(url, {
      signal: AbortSignal.timeout(25000), method: args.method, headers,
      body: get ? undefined : JSON.stringify(args.payload), credentials: 'include',
    });
    const text = await resp.text();
    let json = null;
    try { json = JSON.parse(text); } catch (e) {}
    return { status: resp.status, json, raw: json ? '' : text.slice(0, 200) };
  } catch (e) {
    return { error: String(e) };
  }
}
"""


def api_call(page, url, payload, method="POST"):
    """返回 (状态, 数据)。状态：ok / login / error"""
    try:
        result = page.evaluate(API_JS, {"url": url, "payload": payload, "method": method})
    except Exception as exc:
        return "error", {"msg": "页面调用失败：%s" % exc}
    if not isinstance(result, dict):
        return "error", {"msg": "接口无返回"}
    if result.get("login"):
        return "login", {}
    if result.get("error"):
        return "error", {"msg": result["error"]}

    if result.get("status") in (401, 403):
        return "login", {"msg": "HTTP %s" % result["status"]}
    body = result.get("json")
    if not isinstance(body, dict):
        return "error", {"msg": "接口返回非 JSON：%s" % (result.get("raw") or "")}
    if body.get("code") != 0:
        msg = str(body.get("msg") or "")
        if body.get("code") in (401, 403) or "登录" in msg or "token" in msg.lower():
            return "login", {"msg": msg}
        return "error", {"msg": "接口报错 code=%s %s" % (body.get("code"), msg)}
    return "ok", body.get("data") or {}


def day_range(days):
    now = datetime.now()
    start = datetime(now.year, now.month, now.day) - timedelta(days=max(1, int(days)) - 1)
    end = datetime(now.year, now.month, now.day, 23, 59, 59)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def batch_list_payload(days):
    start_ms, end_ms = day_range(days)
    return {
        "startTime": start_ms, "endTime": end_ms,
        "printLabelStatus": "", "imageExportStatus": "", "materialIdList": [],
        "deliveryListStatus": "", "picStatus": "", "shellPrintStatus": "", "layoutStatus": "",
        "waybillPrintStatus": "", "multipleFlag": "", "storeLocationNo": "", "category": "",
        "remark": "", "packetStatus": "", "batchNosOrBarcodes": [],
        "pageNo": 1, "pageSize": 500, "subFactoryIds": [],
        "sortFiled": "batchNo", "sortType": "desc",
    }


def detail_payload(batch_no, days):
    start_ms, end_ms = day_range(days)
    return {
        "timeType": 3, "startTime": start_ms, "endTime": end_ms, "timeRange": [],
        "factoryEncode": "", "inquiryModeByEncode": 0, "barCodeStrs": "", "batchNo": batch_no,
        "tidStrs": "", "deliveryOrderNo": "", "cpNumStrs": "", "platformList": [], "shopIds": [],
        "picStatus": "", "selectBarcodeStatusList": [], "printExpressFlag": "", "cpCode": "",
        "cpNumFlag": "", "merchantIds": [], "shellPrintStatus": "", "barCode": "", "tid": "",
        "barCodeStatusList": [], "temuUrgencyType": "", "settlementType": "",
        "temuIsCustomGoods": None, "sheInIsCustomGoods": None, "num": 0, "numEqualType": None,
        "status": "cancel", "pageNo": 1, "sortField": "", "sortType": "", "pageSize": 100,
        "materialIds": [], "deptIdList": [], "picCheckStatusList": [], "nodeStatusList": [],
        "performanceNodeDoneStatusList": [], "cpCodeList": [], "tkUrgencyType": "",
        "unfinishedProcessName": "", "warehouseIds": [], "picTechnologyList": [], "searchCount": False,
    }


# ---------------------------------------------------------------- 弹窗

class Notifier(threading.Thread):
    """tkinter 置顶窗口，全部 UI 操作都在本线程内完成。"""

    def __init__(self, cfg):
        super().__init__(daemon=True, name="notifier")
        self.cfg = cfg
        self.q = queue.Queue()

    def push(self, alerts):
        if alerts:
            shown = Future()
            self.q.put((alerts, shown))
            shown.result(timeout=10)

    def run(self):
        try:
            import tkinter as tk
        except Exception as exc:
            log("弹窗不可用：%s" % exc)
            return

        root = tk.Tk()
        root.withdraw()
        state = {"win": None, "text": None}

        def hide():
            if state["win"] is not None:
                state["win"].withdraw()

        def build():
            win = tk.Toplevel(root)
            win.title("批次作废提醒 · 方果ERP")
            win.configure(bg="#ffffff")
            win.attributes("-topmost", True)
            try:
                win.geometry("480x420+%d+%d" % (win.winfo_screenwidth() - 520, 80))
            except Exception:
                pass
            tk.Label(
                win, text="批次出现作废单", bg="#e8463a", fg="#ffffff",
                font=("Microsoft YaHei", 14, "bold"), pady=10
            ).pack(fill="x")
            text = tk.Text(
                win, wrap="word", font=("Microsoft YaHei", 11), padx=14, pady=12,
                relief="flat", bg="#ffffff", highlightthickness=0, state="disabled"
            )
            text.pack(fill="both", expand=True)
            bar = tk.Frame(win, bg="#ffffff")
            bar.pack(fill="x", padx=14, pady=(0, 14))
            tk.Button(
                bar, text="打开批次管理页", command=lambda: webbrowser.open(LIST_URL),
                font=("Microsoft YaHei", 10), padx=10, pady=4
            ).pack(side="left")
            tk.Button(
                bar, text="我知道了", command=hide,
                font=("Microsoft YaHei", 10, "bold"), padx=18, pady=4,
                bg="#e8463a", fg="#ffffff", activebackground="#c93a30",
                activeforeground="#ffffff", relief="flat"
            ).pack(side="right")
            win.protocol("WM_DELETE_WINDOW", hide)
            return win, text

        state["win"], state["text"] = build()
        hide()

        def render(alerts):
            text = state["text"]
            text.configure(state="normal")
            for item in alerts:
                if item.get("kind") == "login":
                    text.insert("end", "%s  登录已失效，请在浏览器窗口里重新登录方果。\n\n"
                                % datetime.now().strftime("%H:%M"))
                else:
                    text.insert("end", format_alert_text(item) + "\n\n")
            text.configure(state="disabled")
            text.see("end")
            state["win"].deiconify()
            state["win"].lift()
            state["win"].attributes("-topmost", True)
            try:
                state["win"].bell()
            except Exception:
                pass

        def pump():
            try:
                while True:
                    alerts, shown = self.q.get_nowait()
                    try:
                        render(alerts)
                    except Exception as exc:
                        shown.set_exception(exc)
                        continue
                    shown.set_result(None)
                    if self.cfg.get("sound", True):
                        try:
                            import winsound
                            winsound.MessageBeep(winsound.MB_ICONHAND)
                        except Exception:
                            pass
            except queue.Empty:
                pass
            root.after(400, pump)

        root.after(400, pump)
        root.mainloop()


def attach_positions(page, alert):
    # 方果展开表的序号是完整 detailList 的行号，含正常条码。
    if not alert.get("orders"):
        return
    key = alert["batchNo"]
    status, rows = api_call(page, BATCH_ROWS_API, {"batchNo": key}, method="GET")
    if status != "ok" or not isinstance(rows, list):
        log("批次 %s 无法获取条码序号" % key)
        return
    positions = {}
    for number, row in enumerate(rows, 1):
        if isinstance(row, dict):
            code = str(row.get("barcode") or row.get("barCode") or "")
            positions[code] = number if code not in positions else None
    for order in alert["orders"]:
        order["position"] = positions.get(order["barCode"])


def format_alert_text(alert):
    stamp = alert.get("at") or datetime.now().strftime("%H:%M")

    # 按批次行号升序，未知行号放最后。只合并相邻的同一订单，避免打乱序号。
    groups = []
    orders = sorted(alert.get("orders") or [], key=lambda row: row.get("position") or float("inf"))
    for order in orders:
        main = order.get("tid") or order.get("sysTid") or ""
        barcode = order.get("barCode") or ""
        if not (main or barcode):
            continue
        if main and groups and groups[-1]["main"] == main:
            group = groups[-1]
        else:
            group = {"main": main, "barcodes": {}}
            groups.append(group)
        if barcode and barcode not in group["barcodes"]:
            group["barcodes"][barcode] = str(order.get("position") or "—")

    positions = [p for group in groups for p in group["barcodes"].values()]
    note = alert.get("note", "")
    summary = "批次作废总数 %d 条" % alert.get("voidCount", 0)
    if note == "新增条码" and positions:
        summary = "本次新增 %d 条  " % len(positions) + summary
    elif note:
        summary += "  " + note
    head = "%s  批次 %s  序号 %s · %s" % (
        stamp, alert.get("batchNo", ""), "、".join(positions) or "—", summary)
    labels = []
    for group in groups:
        if group["barcodes"]:
            labels.append("%s（条码 %s）" % (group["main"] or "—", "、".join(group["barcodes"])))
        else:
            labels.append(group["main"])

    if not labels:
        return head + "\n    （没查到作废订单号，请到条码详情里按批次号查）"
    return head + "\n    订单 " + "、".join(labels)


# ---------------------------------------------------------------- 扫描主逻辑

def pages(page, url, payload):
    rows = []
    while True:
        status, data = api_call(page, url, payload)
        if status != "ok":
            return status, data
        part = data.get("list") or []
        if part and rows and part[0] == rows[-len(part):][0]:
            return "error", {"msg": "接口返回重复页"}
        rows.extend(part)
        if len(part) < payload["pageSize"]:
            return "ok", dict(data, list=rows)
        payload["pageNo"] += 1


def deliver_pending(state, notifier, alerts=None):
    if alerts is None:
        if getattr(notifier, "delivery_checked", False) is True:
            return
        alerts = [r["undelivered"] for r in state.values()
                  if isinstance(r, dict) and "undelivered" in r]
    if not alerts:
        notifier.delivery_checked = True
        return
    notifier.delivery_checked = False
    notifier.push(alerts)
    saved = state.copy()
    for alert in alerts:
        key = alert["batchNo"]
        saved[key] = saved[key].copy()
        saved[key].pop("undelivered", None)
    write_json(STATE_FILE, saved)
    state.update(saved)
    notifier.delivery_checked = True


def scan_cycle(page, cfg, state, notifier, dry=False, dump=False, baseline=False):
    """扫一轮。返回 {'status': 'ok'|'login'|'error', ...}"""
    days = int(cfg.get("lookback_days", 2))
    if not dry:
        deliver_pending(state, notifier)

    status, data = pages(page, BATCH_API, batch_list_payload(days))
    if status == "login":
        return {"status": "login"}
    if status == "error":
        log("查批次列表失败：%s" % data.get("msg"))
        return {"status": "error"}

    rows = data.get("list") or []
    if dump:
        DUMP_DIR.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            (DUMP_DIR / ("batch-%s.json" % stamp)).write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            log("已导出批次接口返回：dump/batch-%s.json（%d 条）" % (stamp, len(rows)))
        except Exception as exc:
            log("导出失败：%s" % exc)

    if not rows:
        log("接口返回 0 个批次，请检查时间范围和权限。")
        return {"status": "empty", "alerts": 0}

    batches = []
    for row in rows:
        batch_no = str(row.get("batchNo") or "").strip()
        if not batch_no:
            continue
        batches.append({
            "batchNo": batch_no,
            "voidCount": int(row.get("cancelTotal") or 0),
            "total": int(row.get("total") or 0),
            "auditPlan": row.get("auditPlanName") or "",
            "dateTime": row.get("dateTime") or "",
        })

    offenders = [b for b in batches if b["voidCount"] > 0]
    total_void = sum(b["voidCount"] for b in offenders)
    summary = f"作废 {total_void} 条 · 涉及 {len(offenders)} 个批次 · 共扫描 {len(batches)} 个批次"

    if dry:
        log("接口返回 %d 个批次（近 %d 天），其中 %d 个有作废"
            % (len(batches), days, len(offenders)))
        for b in offenders:
            log("  批次 %s  作废 %d 单  总数 %d  %s"
                % (b["batchNo"], b["voidCount"], b["total"], b["auditPlan"]))
        for b in offenders:
            status, data = pages(page, DETAIL_API, detail_payload(b["batchNo"], days))
            if status == "login":
                return {"status": "login"}
            if status != "ok":
                log("  批次 %s 作废明细查询失败：%s" % (b["batchNo"], data.get("msg")))
                continue
            orders = extract_orders(data)
            log("  批次 %s 查到作废条码 %d 条（批次行作废数 %d）："
                % (b["batchNo"], len(orders), b["voidCount"]))
            if len(orders) != b["voidCount"]:
                log("      注意：作废数量与明细条数不一致，接口口径可能变了")
            for order in orders[:10]:
                log("      订单 %s  条码 %s  %s"
                    % (order.get("tid") or order.get("sysTid") or "-",
                       order.get("barCode") or "-",
                       order.get("factoryEncode") or ""))
        return {"status": "ok", "dry": True}

    from changes import reconcile, prune_history

    login_required = False

    def fetch(key):
        nonlocal login_required
        if login_required:
            return []
        status, data = pages(page, DETAIL_API, detail_payload(key, days))
        login_required = status == "login"
        if status != "ok":
            log("批次 %s 明细查询失败，稍后重试" % key)
            return []
        return extract_orders(data)

    next_state = state.copy()
    now = datetime.now()
    if getattr(notifier, "last_cleanup", None) != now.date():
        prune_history(next_state, batches, days, now)
    alerts = reconcile(batches, next_state, int(cfg["max_detail_per_scan"]), baseline, fetch)
    for alert in alerts:
        attach_positions(page, alert)
        alert["at"] = datetime.now().strftime("%H:%M")
        next_state[alert["batchNo"]]["undelivered"] = alert
    if next_state != state:
        write_json(STATE_FILE, next_state)
        state.clear()
        state.update(next_state)
    notifier.last_cleanup = now.date()
    if baseline:
        log("已建立基线：" + summary)
    elif alerts:
        deliver_pending(state, notifier, alerts)
        log(summary + " · 本轮提醒：" + "、".join(
            "%s(当前%d条)" % (a["batchNo"], a["voidCount"]) for a in alerts))
    else:
        log("扫描完成：" + summary + " · 无新增")
    if login_required:
        return {"status": "login"}
    return {"status": "ok", "rows": len(batches), "offenders": len(offenders),
            "alerts": len(alerts), "void_batches": offenders, "summary": summary}


def extract_orders(data):
    orders = []
    for row in data.get("list") or []:
        tid = str(row.get("tid") or "")
        sys_tid = str(row.get("sysTid") or "")
        barcode = str(row.get("barCode") or "")
        if not (tid or sys_tid or barcode):
            continue
        orders.append({
            "tid": tid, "sysTid": sys_tid, "barCode": barcode,
            "factoryEncode": row.get("factoryEncode") or "",
            "storeName": row.get("storeName") or "",
        })
    return orders


def order_key(order):
    return order.get("tid") or order.get("sysTid") or order.get("barCode") or ""


# ---------------------------------------------------------------- 运行控制

def profile_dir(channel):
    return BASE_DIR / ("edge-profile" if channel == "msedge" else "chrome-profile")


def has_profile(channel):
    path = profile_dir(channel)
    return path.is_dir() and any(path.iterdir())


def installed(channel):
    edge = channel == "msedge"
    if sys.platform == "darwin":
        name = "Microsoft Edge" if edge else "Google Chrome"
        return (Path("/Applications") / f"{name}.app/Contents/MacOS/{name}").is_file()
    relative = "Microsoft/Edge/Application/msedge.exe" if edge else "Google/Chrome/Application/chrome.exe"
    return any((Path(os.environ[key]) / relative).is_file()
               for key in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)") if os.environ.get(key))


def select_browser(choice):
    if choice == "auto":
        order = ("chrome", "msedge") if sys.platform == "darwin" else ("msedge", "chrome")
        available = [c for c in order if installed(c)]
        if available:
            return next((c for c in available if has_profile(c)), available[0])
        raise RuntimeError("未找到浏览器，请安装 Chrome 或 Edge 稳定版。")
    if choice not in ("chrome", "msedge"):
        raise ValueError("浏览器配置应为 auto、chrome 或 msedge。")
    if not installed(choice):
        raise RuntimeError(f"未找到 {BROWSERS[choice]}，请安装该浏览器或选择「自动」。")
    return choice


def launch(pw, headless, *, channel, attempts=4):
    """启动浏览器。配置目录偶尔会被上一轮残留的浏览器占用，这里重试几次。"""
    last_error = None
    for attempt in range(attempts):
        try:
            return pw.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir(channel)),
                channel=channel,
                headless=headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
                locale="zh-CN",
                viewport={"width": 1440, "height": 900},
            )
        except Exception as exc:
            last_error = exc
            first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            log("浏览器启动失败（第 %d/%d 次）：%s" % (attempt + 1, attempts, first_line))
            if attempt + 1 < attempts:
                time.sleep(5)
    raise last_error


def open_page(ctx):
    page = ctx.new_page()
    page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2500)
    return page


def run_session(pw, cfg, state, notifier, visible):
    ctx = launch(pw, channel=cfg["browser"], headless=(cfg.get("headless", True) and not visible))
    try:
        page = open_page(ctx)
        interval = max(15, int(cfg.get("interval_sec", 60)))
        first_round = not state
        failures = 0
        if visible:
            log("已打开浏览器窗口，请在里面登录方果（登录成功后会自动切回后台）。")
        while True:
            started = time.time()
            try:
                result = scan_cycle(page, cfg, state, notifier, baseline=first_round)
                if result["status"] == "ok":
                    first_round = False
            except Exception as exc:
                log("扫描出错：%s" % exc)
                log(traceback.format_exc(limit=2))
                result = {"status": "error"}

            if result.get("status") == "login":
                if visible:
                    log("还没检测到登录状态，请在弹出的窗口里完成方果登录……")
                    time.sleep(8)
                    continue
                return "need_login"
            if result.get("status") == "error":
                failures += 1
                time.sleep(retry_delay(failures))
                continue
            failures = 0
            if visible:
                log("登录状态正常，切回后台无窗口监控。")
                return "ok"
            time.sleep(max(5, interval - (time.time() - started)))
    finally:
        try:
            ctx.close()
        except Exception:
            pass


def monitor(cfg):
    if sys.platform == "darwin":
        # Cocoa requires Tk on the main thread.
        import desktop
        return desktop.main(start=True, options=cfg)
    if not has_profile(cfg["browser"]):
        log("还没登录过。请先在桌面版点击「登录方果」完成登录，再启动监控。")
        return 1

    state = read_json(STATE_FILE, {})
    notifier = Notifier(cfg)
    notifier.start()
    log("监控启动：每 %d 秒扫一次近 %d 天的批次，%s" % (
        max(15, int(cfg.get("interval_sec", 60))), int(cfg.get("lookback_days", 2)),
        "后台无窗口" if cfg.get("headless") else "显示窗口"))

    visible = False
    login_notified_at = 0.0
    failures = 0
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        while True:
            try:
                deliver_pending(state, notifier)
                outcome = run_session(pw, cfg, state, notifier, visible)
                failures = 0
            except KeyboardInterrupt:
                log("已停止监控。")
                return 0
            except Exception as exc:
                log("浏览器进程异常：%s" % exc)
                failures += 1
                time.sleep(retry_delay(failures))
                continue

            if outcome == "need_login":
                if time.time() - login_notified_at > 1800:
                    notifier.push([{"kind": "login"}])
                    login_notified_at = time.time()
                log("登录失效，改用可见窗口等待登录……")
                visible = True
            elif outcome == "ok":
                visible = False


def run_once(cfg, dump=False):
    from playwright.sync_api import sync_playwright
    state = read_json(STATE_FILE, {})

    class _Silent:
        def push(self, alerts):
            for alert in alerts:
                log("（核对模式不弹窗）" + format_alert_text(alert).replace("\n", " "))

    with sync_playwright() as pw:
        ctx = launch(pw, channel=cfg["browser"], headless=cfg.get("headless", True))
        try:
            page = open_page(ctx)
            result = scan_cycle(page, cfg, state, _Silent(), dry=True, dump=dump)
        finally:
            try:
                ctx.close()
            except Exception:
                pass

    if result.get("status") == "login":
        log("页面没有登录状态：请先在桌面版点击「登录方果」重新登录。")
        return 1
    if result.get("status") == "error":
        log("这次没取到数据，看上面日志里的原因。")
        return 2
    return 0


def do_login(cfg):
    from playwright.sync_api import sync_playwright
    log("正在打开浏览器窗口，请用你的方果账号登录（登录后窗口会自动关闭）。")
    with sync_playwright() as pw:
        ctx = launch(pw, channel=cfg["browser"], headless=False)
        try:
            page = ctx.new_page()
            page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)
            deadline = time.time() + 900
            while time.time() < deadline:
                status, _data = api_call(page, BATCH_API, batch_list_payload(1))
                if status == "ok":
                    log("登录成功，登录状态已保存。")
                    page.wait_for_timeout(2000)
                    return 0
                page.wait_for_timeout(2500)
            log("等了 15 分钟还没检测到登录成功，请重新运行本脚本。")
            return 1
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def main():
    parser = argparse.ArgumentParser(description="方果ERP 批次作废监控（本机版）")
    parser.add_argument("--login", action="store_true", help="首次登录 / 重新登录")
    parser.add_argument("--once", action="store_true", help="只扫描一次并打印结果（核对用）")
    parser.add_argument("--dump", action="store_true", help="扫描一次并导出接口原始返回")
    parser.add_argument("--visible", action="store_true", help="监控时显示浏览器窗口")
    parser.add_argument("--days", type=int, default=0, help="查询最近几天的批次（默认 1 = 当天）")
    parser.add_argument("--reset", action="store_true", help="清空已提醒记录")
    args = parser.parse_args()

    if sys.platform != "darwin" or args.login or args.once or args.dump or args.reset:
        lock = acquire_lock()
        if lock is None:
            parser.error("请先退出正在运行的监控程序。")
    if sys.platform == "win32":
        import storage
        def source():
            if not storage.legacy(APP_DIR):
                parser.error("请先打开桌面版完成首次数据初始化。")
            return APP_DIR
        storage.prepare(BASE_DIR, source)
    cfg = load_config()
    if args.visible:
        cfg["headless"] = False
    if args.days and args.days > 0:
        cfg["lookback_days"] = args.days

    if args.reset:
        write_json(STATE_FILE, {"_initialized": True})
        log("已清空提醒记录（下次扫描会全部重新提醒一次）。")
        if not (args.once or args.dump):
            return 0

    try:
        cfg["browser"] = select_browser(cfg["browser"])
    except (RuntimeError, ValueError) as exc:
        log(str(exc))
        return 1
    if args.login:
        code = do_login(cfg)
        if code == 0 and not args.once:
            log("登录完成，顺手核对一遍识别结果（不弹窗）：")
            code = run_once(cfg, dump=args.dump)
        return code
    if args.once or args.dump:
        return run_once(cfg, dump=args.dump)

    try:
        return monitor(cfg)
    except KeyboardInterrupt:
        log("已停止监控。")
        return 0


if __name__ == "__main__":
    sys.exit(main())
