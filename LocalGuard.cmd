@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    call setup.cmd
    if errorlevel 1 goto failed
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0monitor.py" %*
exit /b 0
:failed
echo Setup failed. Check Python 3.11 x64 and Internet access.
pause
exit /b 1
