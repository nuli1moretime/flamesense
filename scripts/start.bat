@echo off
chcp 65001 >nul
@rem 文件职责：供 Windows 双击启动，将所有参数转交给 PowerShell 启动脚本。
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
set "launchExitCode=%errorlevel%"
if not "%launchExitCode%"=="0" (
  echo.
  echo FlameSense failed to start. See .runtime\backend.err.log for details.
  pause
)
endlocal & exit /b %launchExitCode%
