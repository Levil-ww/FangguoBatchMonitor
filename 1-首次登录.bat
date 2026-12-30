@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  方果批次作废监控 - 首次登录
echo  会弹出一个 Edge 窗口，请在里面登录方果。
echo  登录成功、看到批次列表后窗口会自动关闭。
echo ============================================
echo.
python fgmon.py --login
echo.
pause
