@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 导出诊断：把批次页的原始页面结构存到 dump 目录，
echo 如果识别不准（批次号或作废数量对不上），把这个 dump 目录发给技术同事排查。
echo.
python fgmon.py --dump
echo.
pause
