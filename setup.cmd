@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto deps
py -3.11 -m venv .venv 2>nul || python -m venv .venv || exit /b 1
:deps
".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
".venv\Scripts\python.exe" -m pip check || exit /b 1
".venv\Scripts\python.exe" monitor.py --self-test
