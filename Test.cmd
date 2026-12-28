@echo off
setlocal
cd /d "%~dp0"
if exist "LocalGuard.exe" (
  start "" /wait "LocalGuard.exe" --self-test
  if errorlevel 1 goto failed
) else (
  if not exist ".venv\Scripts\python.exe" call setup.cmd
  ".venv\Scripts\python.exe" -m unittest -v
  if errorlevel 1 goto failed
  ".venv\Scripts\python.exe" monitor.py --self-test
  if errorlevel 1 goto failed
)
echo [PASS] LocalGuard checks passed.
pause
exit /b 0
:failed
echo [FAIL] LocalGuard checks failed.
pause
exit /b 1
