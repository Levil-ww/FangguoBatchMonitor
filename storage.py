"""Windows per-user data. Call prepare only while holding the application lock."""
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

VERSION = 1
MARKER = "data-version.json"
PROFILES = ("edge-profile", "chrome-profile")
FILES = ("config.json", "state.json", "fgmon.log")
CACHE = ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache")


def check_path(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
        raise ValueError(f"为保护原始数据，无法处理链接或联接点：{path}")


def check_tree(path):
    check_path(path)
    if path.is_dir():
        for child in path.iterdir():
            check_tree(child)


def read(root, name):
    path = root / name
    check_path(path)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ValueError(f"{path} 无法解析，请检查文件或恢复备份。") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} 格式不兼容。")
    return data


def validate(root):
    check_path(root)
    if (root / MARKER).exists():
        version = read(root, MARKER).get("version")
        if type(version) is not int or version != VERSION:
            raise ValueError(f"数据版本 {version} 与当前程序不兼容，请使用匹配的版本。")
    cfg = read(root, "config.json")
    for key, low, high in (("interval_sec", 15, 86400), ("lookback_days", 1, 365),
                           ("max_detail_per_scan", 0, None)):
        value = cfg.get(key, low)
        if type(value) is not int or value < low or (high and value > high):
            raise ValueError(f"config.json 中的 {key} 无效。")
    if (cfg.get("browser", "auto") not in ("auto", "msedge", "chrome")
            or cfg.get("corner", "右下") not in ("左上", "右上", "左下", "右下")
            or any(type(cfg.get(k, True)) is not bool for k in ("sound", "headless"))):
        raise ValueError("config.json 设置格式不兼容。")
    for key, row in read(root, "state.json").items():
        if key == "_initialized" and isinstance(row, bool):
            continue
        if key == "_last_summary" and isinstance(row, str):
            continue
        if (not isinstance(row, dict) or type(row.get("count")) is not int or row["count"] < 0
                or not isinstance(row.get("bars", []), list)
                or not all(isinstance(b, str) for b in row.get("bars", []))
                or not isinstance(row.get("attempt", ""), str)):
            raise ValueError("state.json 提醒记录格式不兼容，请检查原文件。")
        if "undelivered" in row:
            alert = row["undelivered"]
            if not (isinstance(alert, dict) and alert.get("batchNo") == key
                    and type(alert.get("voidCount")) is int and isinstance(alert.get("orders"), list)
                    and all(isinstance(o, dict) and isinstance(o.get("barCode"), str)
                            for o in alert["orders"])):
                raise ValueError("state.json 待发提醒格式不兼容，请检查原文件。")
    for name in (*PROFILES, "dump", "fgmon.log"):
        check_path(root / name)


def legacy(root):
    return (root / "config.json").is_file() and any(
        (root / name).exists() for name in (*PROFILES, "state.json", "fgmon.log"))


def prepare(root, choose):
    validate(root)
    if (root / MARKER).exists():
        return
    root.parent.mkdir(parents=True, exist_ok=True)
    if root.exists() and any(root.iterdir()):
        if not legacy(root) and not (root / "config.json").exists():
            raise ValueError(f"数据目录含未知文件，未覆盖：{root}")
        source = None
    else:
        source = choose()
    with tempfile.TemporaryDirectory(dir=root.parent, prefix="fg-import-") as tmp:
        stage = Path(tmp) / "data"
        stage.mkdir()
        if source:
            if not legacy(source):
                raise ValueError("未找到旧版设置和监控资料，请选择原程序所在文件夹。")
            validate(source)
            for name in (*FILES, *PROFILES):
                item = source / name
                if not item.exists():
                    continue
                check_tree(item)
                if name in PROFILES:
                    shutil.copytree(item, stage / name)
                else:
                    shutil.copyfile(item, stage / name)
            validate(stage)
        marker = stage / MARKER
        marker.write_text(json.dumps({"version": VERSION}), encoding="utf-8")
        if root.exists() and not source:
            marker.replace(root / MARKER)
        else:
            if root.exists():
                root.rmdir()
            stage.rename(root)


def clean(root, reset=False):
    check_path(root)
    targets = []
    for name in PROFILES:
        profile = root / name
        check_path(profile)
        if reset:
            targets.append(profile)
        else:
            check_path(profile / "Default")
            targets.extend(profile / "Default" / item for item in CACHE)
            targets.extend(profile / item for item in ("ShaderCache", "GrShaderCache", "GPUPersistentCache"))
    if reset:
        targets.extend(root / f"fgmon.log.{i}" for i in range(1, 4))
        targets.extend(root / name for name in (*FILES, "dump", "config.json.tmp", "state.json.tmp"))
    for path in targets:
        check_tree(path)
    for path in targets:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
