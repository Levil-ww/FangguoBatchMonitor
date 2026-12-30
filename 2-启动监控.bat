@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 启动监控中…… 窗口可以最小化，但请不要关闭。
echo 需要停止监控时，直接关闭这个窗口即可。
echo.
python fgmon.py
echo.
pause
