#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -c 'import tkinter, sys; assert sys.version_info >= (3, 11), "需要 Python 3.11 或更高版本"'
python3 -m venv .venv-mac
.venv-mac/bin/python -m pip install playwright pillow pyinstaller pyobjc-framework-Cocoa
.venv-mac/bin/python -m unittest -q
.venv-mac/bin/python -m PyInstaller --noconfirm FangguoMonitor.spec