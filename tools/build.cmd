@echo off
setlocal
cd /d "%~dp0.."
set "PYINSTALLER_CONFIG_DIR=%CD%\build\cache"
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --onedir --windowed --name LocalGuard --specpath build --icon "%CD%\LocalGuard.ico" --add-data "%CD%\LocalGuard.ico:." --collect-data qtawesome --exclude-module tkinter --log-level WARN monitor.py
