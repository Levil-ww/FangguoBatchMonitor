@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 导出诊断：把批次接口的原始返回存到 dump 目录，
echo 如果弹窗里的批次号或订单号对不上，把这个 dump 目录发给技术同事排查。
echo.
python fgmon.py --dump
echo.
pause
