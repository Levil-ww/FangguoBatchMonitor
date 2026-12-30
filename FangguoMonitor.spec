# -*- mode: python ; coding: utf-8 -*-


import sys

mac = sys.platform == "darwin"
a = Analysis(
    ['desktop.py'],
    pathex=[],
    binaries=[],
    datas=[('FangguoMonitor.ico', '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    *([] if mac else [a.binaries, a.datas]),
    exclude_binaries=mac,
    name='方果批次监控',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None if mac else 'FangguoMonitor.ico',
)

if mac:
    collection = COLLECT(exe, a.binaries, a.datas, name="FangguoMonitor")
    app = BUNDLE(collection, name="方果批次监控.app",
                 bundle_identifier="com.fangguo.batchmonitor")
