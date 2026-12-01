@echo off
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Run First Time Setup.bat before launching Register Vessels.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" register_vessels_app.py
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
