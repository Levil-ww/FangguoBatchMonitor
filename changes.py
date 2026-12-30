"""Reconcile counts immediately and retry incomplete barcode snapshots fairly."""
from datetime import datetime, timedelta


def reconcile(batches, state, budget, baseline, fetch):
    pending = []
    alerts = []
    for b in batches:
        key, n = b["batchNo"], b["voidCount"]
        entry = state.get(key, {"count": 0, "bars": []})
        old = entry["count"]
        if key in state and n == old and "bars" in entry and not entry.get("pending"):
            continue
        # 只复制有变化的记录，写盘成功前不修改上一轮快照。
        entry = state[key] = entry.copy()
        if (baseline and n) or (old and entry.get("pending") and not entry.get("notify")
                                and not entry.get("bars")):
            entry.pop("bars", None)
        if n > old and not baseline:
            entry["notify"] = True
            alerts.append({"batchNo": key, "voidCount": n, "orders": [],
                           "note": "作废数增加，正在补查明细"})
        elif baseline or not n:
            entry.pop("notify", None)
        entry.update(count=n, updated=datetime.now().isoformat(timespec="seconds"))
        entry.pop("orders", None)
        if not n:
            entry.update(bars=[], pending=False)
        else:
            entry["pending"] = True
            pending.append((key, entry))

    current = {a["batchNo"]: a for a in alerts}
    for key, entry in sorted(pending, key=lambda p: p[1].get("attempt", ""))[:budget]:
        entry["attempt"] = datetime.now().isoformat(timespec="microseconds")
        rows = fetch(key)
        bars = {r["barCode"] for r in rows if r["barCode"]}
        if len(rows) != entry["count"] or len(bars) != len(rows):
            continue
        if entry.pop("notify", False):
            known = entry.get("bars")
            previous = set(known or [])
            added = [r for r in rows if r["barCode"] not in previous]
            alert = current.get(key)
            if alert is None and known is not None and not added:
                entry.update(bars=sorted(bars), pending=False)
                continue
            if alert is None:
                alert = {"batchNo": key, "voidCount": entry["count"]}
                alerts.append(alert)
            alert.update(orders=added if known is not None and added else rows,
                         note="新增条码" if known is not None and added else "当前作废明细，无法区分新增")
        entry.update(bars=sorted(bars), pending=False)
    state["_initialized"] = True
    return alerts


def prune_history(state, batches, days, now):
    """只清理已超出最大查询期的完整历史，保留未完成任务和无日期的旧记录。"""
    cutoff = (now.date() - timedelta(days=max(365, days))).isoformat()
    active = {b["batchNo"] for b in batches}
    for key, row in list(state.items()):
        if key in active or not isinstance(row, dict) or row.get("pending") or row.get("notify"):
            continue
        try:
            updated = datetime.fromisoformat(row["updated"]).date().isoformat()
        except (KeyError, TypeError, ValueError):
            continue
        if updated < cutoff:
            del state[key]
