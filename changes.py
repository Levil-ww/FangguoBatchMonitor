"""Reconcile counts immediately and retry incomplete barcode snapshots fairly."""
from datetime import datetime


def reconcile(batches, state, budget, baseline, fetch):
    pending = []
    alerts = []
    for b in batches:
        key, n = b["batchNo"], b["voidCount"]
        entry = state.setdefault(key, {"count": 0, "bars": []})
        old = entry["count"]
        if n == old and "bars" in entry and not entry.get("pending"):
            continue
        if n > old and not baseline:
            entry["notify"] = True
            alerts.append({"batchNo": key, "voidCount": n, "orders": [],
                           "note": "作废数增加，正在补查明细"})
        elif baseline or n < old:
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
            added = [r for r in rows if r["barCode"] not in (known or [])]
            alert = current.get(key)
            if alert is None:
                alert = {"batchNo": key, "voidCount": entry["count"]}
                alerts.append(alert)
            alert.update(orders=added if known is not None and added else rows,
                         note="新增条码" if known is not None and added else "当前作废明细，无法区分新增")
        entry.update(bars=sorted(bars), pending=False)
    state["_initialized"] = True
    return alerts
