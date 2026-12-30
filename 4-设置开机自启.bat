@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -Command "$d='%~dp0'; $lnk=[Environment]::GetFolderPath('Startup')+'\方果批次作废监控.lnk'; $s=(New-Object -ComObject WScript.Shell).CreateShortcut($lnk); $s.TargetPath=(Join-Path $d '后台静默运行.vbs'); $s.WorkingDirectory=$d; $s.WindowStyle=7; $s.Save(); Write-Host ('已设置开机自启：'+$lnk)"
echo.
pause
