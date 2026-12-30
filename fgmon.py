# -*- coding: utf-8 -*-
"""
方果 ERP 批次作废监控（本机版）

后台定时打开 https://fangguo.com/factory/usual/batchManage，
发现某个批次的作废数量变化时，在本机弹窗提醒：批次号 + 作废订单号（取不到就用条码）。

常用命令：
    python fgmon.py            后台常驻监控（默认每 60 秒扫一次）
    python fgmon.py --login    首次登录：弹出可见 Edge 窗口，手动登录后自动保存
    python fgmon.py --once     只扫一次，打印识别结果（核对用，不弹窗）
    python fgmon.py --dump     扫一次并把页面结构导出到 dump/（识别不准时用）
    python fgmon.py --visible  监控时也显示浏览器窗口（调试用）
    python fgmon.py --reset    清空已提醒记录
"""

import argparse
import json
import queue
import socket
import sys
import threading
import time
import traceback
import webbrowser
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / "edge-profile"
CONFIG_FILE = BASE_DIR / "config.json"
STATE_FILE = BASE_DIR / "state.json"
LOG_FILE = BASE_DIR / "fgmon.log"
DUMP_DIR = BASE_DIR / "dump"

LIST_URL = "https://fangguo.com/factory/usual/batchManage"
LOCK_PORT = 50573

DEFAULT_CONFIG = {
    "interval_sec": 60,          # 扫描间隔（秒），最小 15
    "headless": True,            # 后台无窗口运行
    "sound": True,               # 弹窗时响提示音
    "max_detail_per_scan": 5,    # 每轮最多进几个批次明细，避免拖太久
}

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------- 基础工具

def log(message):
    line = "%s  %s" % (datetime.now().strftime("%H:%M:%S"), message)
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        with LOG_FILE.open("a", encoding="utf-8") as fp:
            fp.write("%s  %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), message))
    except Exception:
        pass


def read_json(path, default):
    try:
        with Path(path).open("r", encoding="utf-8") as fp:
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


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    saved = read_json(CONFIG_FILE, {})
    if saved:
        cfg.update({k: v for k, v in saved.items() if k in DEFAULT_CONFIG})
    if not CONFIG_FILE.exists():
        write_json(CONFIG_FILE, cfg)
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


# ---------------------------------------------------------------- 页面解析
# 这段 JS 在页面里执行，返回 {list, detail, structures}。
# 逻辑与已验证的浏览器扩展版本一致：先用表头文字定位列，定位不到再用"标红数字"兜底。

PARSE_JS = r"""
() => {
  const RE_BATCH = /批次\s*号|批次编号|批次編號/;
  const RE_BATCH_EXCLUDE = /合并|合併|汇总|匯總|父级|父級/;
  const RE_VOID = /作废|作廢|废单|廢單/;
  const RE_STATUS = /状态|狀態/;
  const RE_ORDER = /订单号|訂單號|订单编号|订单編號|单据编号|單據編號/;
  const RE_BARCODE = /条码|條碼|条形码|條形碼|运单号|運單號|快递单号|快遞單號/;
  const MAX_ROWS = 300;

  const norm = (v) => String(v == null ? '' : v).replace(/\s+/g, ' ').trim();
  const textOf = (el) => norm(el && (el.innerText || el.textContent));
  const digitsOf = (v, min, max) => {
    const m = norm(v).match(new RegExp('\\d{' + min + ',' + max + '}'));
    return m ? m[0] : '';
  };

  const isReddish = (el) => {
    if (!el) return false;
    const nodes = [el, el.firstElementChild]
      .concat([...el.querySelectorAll('span,i,em,font')].slice(0, 3))
      .filter(Boolean);
    for (const node of nodes) {
      let color = '';
      try { color = getComputedStyle(node).color || ''; } catch (e) { continue; }
      const parts = color.match(/\d+/g);
      if (!parts || parts.length < 3) continue;
      const r = Number(parts[0]), g = Number(parts[1]), b = Number(parts[2]);
      if (r >= 150 && g <= 120 && b <= 120) return true;
    }
    return false;
  };

  const collect = () => {
    const list = [];

    const elTable = document.querySelector('.el-table');
    if (elTable) {
      const headers = [...elTable.querySelectorAll('.el-table__header-wrapper thead th')]
        .map((th) => textOf(th.querySelector('.cell') || th));
      const rows = [...elTable.querySelectorAll('.el-table__body-wrapper tbody tr')]
        .map((tr) => [...tr.querySelectorAll('td')])
        .filter((cells) => cells.length >= 3);
      if (rows.length) list.push({ name: 'el-table', headers, rows });
    }

    const antTable = document.querySelector('.ant-table');
    if (antTable) {
      const headers = [...antTable.querySelectorAll('.ant-table-thead th')].map(textOf);
      const rows = [...antTable.querySelectorAll('.ant-table-tbody tr')]
        .map((tr) => [...tr.querySelectorAll('td')])
        .filter((cells) => cells.length >= 3);
      if (rows.length) list.push({ name: 'ant-table', headers, rows });
    }

    const tables = [...document.querySelectorAll('table')]
      .map((table) => ({
        table,
        rows: [...table.querySelectorAll('tbody tr')]
          .map((tr) => [...tr.querySelectorAll('td')])
          .filter((cells) => cells.length >= 3)
      }))
      .filter((item) => item.rows.length)
      .sort((a, b) => b.rows.length - a.rows.length);

    if (tables.length) {
      const best = tables[0];
      const headers = [...best.table.querySelectorAll('thead tr:last-child th')].map(textOf);
      list.push({ name: 'table', headers, rows: best.rows });
    }

    return list;
  };

  const findColumn = (headers, include, exclude) => {
    for (let i = 0; i < headers.length; i += 1) {
      const header = norm(headers[i]);
      if (!header) continue;
      if (exclude && exclude.test(header)) continue;
      if (include.test(header)) return i;
    }
    return -1;
  };

  const guessVoidColumn = (rows) => {
    const width = rows.reduce((max, cells) => Math.max(max, cells.length), 0);
    let bestIndex = -1, bestScore = 0;
    for (let i = 0; i < width; i += 1) {
      let score = 0;
      for (const cells of rows) {
        const cell = cells[i];
        if (!cell) continue;
        const value = textOf(cell);
        if (/^\d{1,3}$/.test(value) && isReddish(cell)) score += 1;
      }
      if (score > bestScore) { bestScore = score; bestIndex = i; }
    }
    return bestScore >= 1 ? bestIndex : -1;
  };

  const guessBatchColumn = (rows) => {
    const width = rows.reduce((max, cells) => Math.max(max, cells.length), 0);
    let bestIndex = -1, bestScore = 0;
    for (let i = 0; i < width; i += 1) {
      const values = rows.map((cells) => digitsOf(textOf(cells[i]), 6, 16)).filter(Boolean);
      const unique = new Set(values);
      const score = unique.size >= Math.max(1, Math.floor(rows.length * 0.6)) ? values.length : 0;
      if (score > bestScore) { bestScore = score; bestIndex = i; }
    }
    return bestIndex;
  };

  const absLink = (a) => {
    const href = a.getAttribute('href') || '';
    if (!href || /^javascript:/i.test(href)) return '';
    try { return new URL(href, location.href).href; } catch (e) { return ''; }
  };

  const findLinkInRow = (cells) => {
    const links = [];
    for (const cell of cells) {
      for (const a of cell.querySelectorAll('a[href]')) {
        const href = absLink(a);
        if (href) links.push({ href, text: textOf(a) });
      }
    }
    const scored = links.filter((l) => /detail|batch|order|usual|id=/i.test(l.href));
    const preferred = scored.find((l) => /详情|查看|明细|編輯|编辑/.test(l.text));
    if (preferred) return preferred.href;
    if (scored.length) return scored[0].href;
    return links.length ? links[0].href : '';
  };

  const buildList = (structure) => {
    const rows = structure.rows.slice(0, MAX_ROWS);
    let batchIndex = findColumn(structure.headers, RE_BATCH, RE_BATCH_EXCLUDE);
    let voidIndex = findColumn(structure.headers, RE_VOID, null);

    if (batchIndex < 0) batchIndex = guessBatchColumn(rows);
    if (voidIndex < 0) voidIndex = guessVoidColumn(rows);
    if (batchIndex < 0) return null;

    const items = [];
    for (const cells of rows) {
      const batchNo = digitsOf(textOf(cells[batchIndex]), 6, 16);
      if (!batchNo) continue;

      let voidCount = 0;
      if (voidIndex >= 0 && cells[voidIndex]) {
        const raw = textOf(cells[voidIndex]);
        const m = raw.match(/\d{1,3}/);
        if (m && !raw.includes('/')) voidCount = Number(m[0]);
      }

      items.push({ batchNo, voidCount, href: findLinkInRow(cells) });
    }
    if (!items.length) return null;

    return {
      ok: true,
      strategy: structure.name,
      headers: structure.headers,
      batchColumn: batchIndex,
      voidColumn: voidIndex,
      items,
      sample: rows.slice(0, 3).map((cells) => cells.map(textOf))
    };
  };

  const buildDetail = (structure) => {
    const rows = structure.rows.slice(0, MAX_ROWS);
    if (!rows.length) return null;

    const statusIndex = findColumn(structure.headers, RE_STATUS, null);
    const orderIndex = findColumn(structure.headers, RE_ORDER, null);
    const barcodeIndex = findColumn(structure.headers, RE_BARCODE, null);

    const voids = [];
    for (const cells of rows) {
      const texts = cells.map(textOf);
      const statusText = statusIndex >= 0 ? (texts[statusIndex] || '') : '';
      const voided = statusIndex >= 0
        ? /作废|作廢|废/.test(statusText)
        : texts.some((t) => /^(作废|作廢)$/.test(t));
      if (!voided) continue;

      const plain = (v) => /^[A-Za-z0-9-]{8,32}$/.test(norm(v)) ? norm(v) : '';
      let orderNo = orderIndex >= 0 ? (plain(texts[orderIndex]) || digitsOf(texts[orderIndex], 8, 24)) : '';
      const barcode = barcodeIndex >= 0 ? (plain(texts[barcodeIndex]) || digitsOf(texts[barcodeIndex], 8, 24)) : '';
      if (!orderNo) {
        const candidates = texts.map((t) => digitsOf(t, 10, 24)).filter(Boolean)
          .sort((a, b) => b.length - a.length);
        orderNo = candidates[0] || '';
      }
      voids.push({ orderNo, barcode, row: texts.join(' | ').slice(0, 300) });
    }

    return {
      ok: true,
      strategy: structure.name,
      headers: structure.headers,
      statusIndex, orderIndex, barcodeIndex,
      totalRows: rows.length,
      voids
    };
  };

  const structures = collect();
  let list = null, detail = null;
  for (const structure of structures) {
    if (!list) list = buildList(structure);
    if (!detail) detail = buildDetail(structure);
  }

  return {
    ok: true,
    url: location.href,
    title: document.title,
    structures: structures.map((s) => ({ name: s.name, headers: s.headers, rowCount: s.rows.length })),
    list,
    detail
  };
}
"""

# 没有 <a href> 时，退一步在行内点「详情 / 查看」，靠点击打开明细
CLICK_DETAIL_JS = r"""
(batchNo) => {
  const rows = [...document.querySelectorAll('tr')];
  const row = rows.find((tr) => (tr.innerText || '').includes(batchNo));
  if (!row) return 'no-row';
  const hit = [...row.querySelectorAll('a,button,span,i,div')]
    .find((el) => el.children.length === 0 && /^(详情|查看|明细|批次明细)$/.test((el.innerText || '').trim()));
  if (hit) { hit.click(); return 'clicked'; }
  const anchor = row.querySelector('a[href]');
  if (anchor) { anchor.click(); return 'clicked'; }
  const cell = [...row.children].find((td) => (td.innerText || '').includes(batchNo));
  if (cell) { cell.click(); return 'clicked-cell'; }
  return 'no-target';
}
"""


def launch(pw, headless):
    return pw.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE_DIR),
        channel="msedge",
        headless=headless,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
        ],
        locale="zh-CN",
        viewport={"width": 1440, "height": 900},
    )


def evaluate(page):
    try:
        data = page.evaluate(PARSE_JS)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        return {"error": str(exc)}


def is_login_wall(data, page):
    if data.get("list") and data["list"].get("items"):
        return False
    url = page.url or ""
    if "redirect=" in url:
        return True
    if not (data.get("structures") or []):
        return True
    return False


def wait_list(page, attempts=10, delay=1.5):
    data = {}
    for _ in range(attempts):
        data = evaluate(page)
        if data.get("list") and data["list"].get("items"):
            return data
        page.wait_for_timeout(int(delay * 1000))
    return data


def scan_detail_page(ctx, href):
    page = None
    try:
        page = ctx.new_page()
        page.goto(href, wait_until="domcontentloaded", timeout=45000)
        for _ in range(6):
            data = evaluate(page)
            if data.get("detail") and data["detail"].get("totalRows"):
                return data["detail"]
            page.wait_for_timeout(1200)
        return None
    except Exception as exc:
        log("打开批次明细失败：%s" % exc)
        return None
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:
                pass


def scan_detail_by_click(ctx, page, batch_no):
    existing = {id(pg) for pg in ctx.pages}
    try:
        action = page.evaluate(CLICK_DETAIL_JS, batch_no)
    except Exception:
        return None
    if action in ("no-row", "no-target"):
        return None
    deadline = time.time() + 12
    while time.time() < deadline:
        newest = [pg for pg in ctx.pages if id(pg) not in existing]
        target = newest[0] if newest else page
        try:
            data = evaluate(target)
        except Exception:
            data = {}
        if data.get("detail") and data["detail"].get("totalRows"):
            detail = data["detail"]
            if newest:
                try:
                    target.close()
                except Exception:
                    pass
            return detail
        time.sleep(1.0)
    return None


# ---------------------------------------------------------------- 弹窗

class Notifier(threading.Thread):
    """tkinter 置顶窗口，全部 UI 操作都在本线程内完成。"""

    def __init__(self, cfg):
        super().__init__(daemon=True, name="notifier")
        self.cfg = cfg
        self.q = queue.Queue()

    def push(self, alerts):
        if alerts:
            self.q.put(alerts)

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
                    text.insert("end", "%s  登录已失效，请在浏览器窗口里重新登录方果。\n"
                                % datetime.now().strftime("%H:%M"))
                else:
                    text.insert("end", format_alert_text(item))
                text.insert("end", "\n")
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
                    alerts = self.q.get_nowait()
                    render(alerts)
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


def format_alert_text(alert):
    stamp = alert.get("at") or datetime.now().strftime("%H:%M")
    head = "%s  批次 %s · 作废 %d 单" % (stamp, alert.get("batchNo", ""), alert.get("voidCount", 0))
    orders = []
    for item in alert.get("orders") or []:
        label = item.get("orderNo") or item.get("barcode") or ""
        if not label:
            continue
        if item.get("barcode") and item.get("orderNo"):
            label = "%s（条码 %s）" % (item["orderNo"], item["barcode"])
        orders.append(label)
    if orders:
        return head + "\n    订单 " + "、".join(orders[:5]) + ("…" if len(orders) > 5 else "")
    return head + "\n    （没取到订单号，请到批次明细里看）"


# ---------------------------------------------------------------- 扫描主逻辑

def scan_cycle(ctx, page, cfg, state, notifier, dry=False, dump=False):
    """扫一轮。返回 {'status': 'ok'|'login'|'error', ...}"""
    page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)
    data = wait_list(page)

    if dump:
        DUMP_DIR.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            (DUMP_DIR / ("list-%s.html" % stamp)).write_text(page.content(), encoding="utf-8")
            (DUMP_DIR / ("parse-%s.json" % stamp)).write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            log("已导出页面结构到 dump/")
        except Exception as exc:
            log("导出失败：%s" % exc)

    if is_login_wall(data, page):
        return {"status": "login"}

    items = data["list"]["items"]
    meta = {
        "strategy": data["list"].get("strategy"),
        "headers": data["list"].get("headers"),
        "batchColumn": data["list"].get("batchColumn"),
        "voidColumn": data["list"].get("voidColumn"),
    }

    # 同一批次在固定列里可能出现两次，取作废数最大的那条
    merged = {}
    for item in items:
        key = item.get("batchNo")
        if not key:
            continue
        old = merged.get(key)
        if old is None or item.get("voidCount", 0) > old.get("voidCount", 0):
            if old and not item.get("href"):
                item["href"] = old.get("href", "")
            merged[key] = item
        elif not old.get("href") and item.get("href"):
            old["href"] = item["href"]
    rows = list(merged.values())

    if dry:
        log("共识别 %d 个批次（策略 %s，批次列 %s，作废列 %s）"
            % (len(rows), meta["strategy"], meta["batchColumn"], meta["voidColumn"]))
        log("表头：%s" % " | ".join(str(h) for h in (meta["headers"] or [])))
        for row in rows:
            mark = "  <<< 作废 %d" % row["voidCount"] if row.get("voidCount", 0) > 0 else ""
            log("  批次 %s  作废 %s%s%s" % (
                row["batchNo"], row.get("voidCount", 0), "  链接" if row.get("href") else "", mark))
        for row in rows:
            if row.get("voidCount", 0) <= 0:
                continue
            detail = scan_detail_page(ctx, row["href"]) if row.get("href") else None
            if detail is None:
                log("  批次 %s 明细没取到（无链接或解析不到状态列）" % row["batchNo"])
                continue
            log("  批次 %s 明细共 %d 行，作废 %d 行，表头：%s" % (
                row["batchNo"], detail["totalRows"], len(detail["voids"]),
                " | ".join(str(h) for h in (detail.get("headers") or []))))
            for item in detail["voids"][:10]:
                log("      作废行：订单 %s  条码 %s" % (item.get("orderNo") or "-", item.get("barcode") or "-"))
        return {"status": "ok", "dry": True}

    offenders = [row for row in rows if row.get("voidCount", 0) > 0]
    alerts = []
    budget = int(cfg.get("max_detail_per_scan", 5))

    for row in offenders:
        batch_no = row["batchNo"]
        count = row.get("voidCount", 0)
        known = state.get(batch_no) or {}
        if known.get("count") == count and known.get("resolved"):
            continue

        detail = None
        if row.get("href") and budget > 0:
            budget -= 1
            detail = scan_detail_page(ctx, row["href"])
        elif not row.get("href") and budget > 0:
            budget -= 1
            detail = scan_detail_by_click(ctx, page, batch_no)

        orders = []
        if detail:
            for item in detail.get("voids") or []:
                key = item.get("orderNo") or item.get("barcode")
                if key:
                    orders.append({"orderNo": item.get("orderNo"), "barcode": item.get("barcode")})

        keys = [o.get("orderNo") or o.get("barcode") for o in orders]
        old_orders = known.get("orders") or []
        new_orders = [o for o in orders if (o.get("orderNo") or o.get("barcode")) not in old_orders]

        if keys:
            if not new_orders and known.get("count") == count:
                continue
            alerts.append({
                "batchNo": batch_no, "voidCount": count,
                "orders": new_orders[:5], "at": datetime.now().strftime("%H:%M"),
            })
            state[batch_no] = {
                "count": count, "orders": keys, "resolved": True,
                "updated": datetime.now().isoformat(timespec="seconds"),
            }
        else:
            if known.get("count") == count:
                continue
            alerts.append({
                "batchNo": batch_no, "voidCount": count, "orders": [],
                "at": datetime.now().strftime("%H:%M"),
            })
            state[batch_no] = {
                "count": count, "orders": [], "resolved": False,
                "updated": datetime.now().isoformat(timespec="seconds"),
            }

    write_json(STATE_FILE, state)
    if alerts:
        notifier.push(alerts)
        log("发现 %d 个批次有作废：%s" % (
            len(alerts), "、".join("%s(%d单)" % (a["batchNo"], a["voidCount"]) for a in alerts)))
    else:
        log("扫描完成：%d 个批次，%d 个有作废，无新增" % (len(rows), len(offenders)))
    return {"status": "ok", "rows": len(rows), "offenders": len(offenders), "alerts": len(alerts)}


def run_session(pw, cfg, state, notifier, visible):
    ctx = launch(pw, headless=(cfg.get("headless", True) and not visible))
    try:
        page = ctx.new_page()
        interval = max(15, int(cfg.get("interval_sec", 60)))
        if visible:
            log("已打开浏览器窗口，请在窗口里登录方果（登录成功后会自动切回后台）。")
        while True:
            started = time.time()
            try:
                result = scan_cycle(ctx, page, cfg, state, notifier)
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
                time.sleep(15)
                continue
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
    lock = acquire_lock()
    if lock is None:
        log("已经有一个监控进程在运行了，本次不再启动。")
        return 0

    if not PROFILE_DIR.exists() or not any(PROFILE_DIR.iterdir()):
        log("还没登录过。请先双击「1-首次登录.bat」完成一次登录，再启动监控。")
        return 1

    state = read_json(STATE_FILE, {})
    notifier = Notifier(cfg)
    notifier.start()
    log("监控启动：每 %d 秒扫描一次，%s" % (
        max(15, int(cfg.get("interval_sec", 60))), "后台无窗口" if cfg.get("headless") else "显示窗口"))

    visible = False
    login_notified_at = 0.0
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        while True:
            try:
                outcome = run_session(pw, cfg, state, notifier, visible)
            except KeyboardInterrupt:
                log("已停止监控。")
                return 0
            except Exception as exc:
                log("浏览器进程异常：%s" % exc)
                time.sleep(20)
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
        ctx = launch(pw, headless=cfg.get("headless", True))
        try:
            page = ctx.new_page()
            result = scan_cycle(ctx, page, cfg, state, _Silent(), dry=True, dump=dump)
        finally:
            try:
                ctx.close()
            except Exception:
                pass

    if result.get("status") == "login":
        log("页面跳到了登录页：请先运行「1-首次登录.bat」登录一次。")
        return 1
    return 0


def do_login(cfg):
    from playwright.sync_api import sync_playwright
    log("正在打开浏览器窗口，请用你的方果账号登录（登录后窗口会自动关闭）。")
    with sync_playwright() as pw:
        ctx = launch(pw, headless=False)
        try:
            page = ctx.new_page()
            page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)
            deadline = time.time() + 900
            while time.time() < deadline:
                data = evaluate(page)
                if data.get("list") and data["list"].get("items"):
                    log("登录成功，登录状态已保存到 edge-profile，可以关掉浏览器了。")
                    page.wait_for_timeout(2500)
                    return 0
                page.wait_for_timeout(2000)
            log("等了 15 分钟还没检测到登录成功的批次列表，请重新运行本脚本。")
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
    parser.add_argument("--dump", action="store_true", help="扫描一次并导出页面结构")
    parser.add_argument("--visible", action="store_true", help="监控时显示浏览器窗口")
    parser.add_argument("--reset", action="store_true", help="清空已提醒记录")
    args = parser.parse_args()

    cfg = load_config()
    if args.visible:
        cfg["headless"] = False

    if args.reset:
        write_json(STATE_FILE, {})
        log("已清空提醒记录（下次扫描会全部重新提醒一次）。")
        if not (args.once or args.dump):
            return 0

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
