@echo off
setlocal
cd /d "%~dp0"
py -3.14 -c "import sys, struct; sys.exit(0 if struct.calcsize('P') == 8 else 1)"
if errorlevel 1 (
    echo Install 64-bit Python 3.14 with its Python Launcher.
    exit /b 1
)
py -3.14 -m venv "magnetic_console\.venv"
if errorlevel 1 exit /b 1
"magnetic_console\.venv\Scripts\python.exe" -m pip install -r requirements-lock.txt
if errorlevel 1 exit /b 1
"magnetic_console\.venv\Scripts\python.exe" -m pip check
exit /b %errorlevel%
