@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 核对模式：只扫描一次，把识别到的批次号与作废数量打印出来，不弹窗。
echo 请对照方果页面确认数字是否正确。
echo.
python fgmon.py --once
echo.
pause
