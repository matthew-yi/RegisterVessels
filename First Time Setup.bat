@echo off
cd /d "%~dp0" || exit /b 1
where py >nul 2>nul
if not errorlevel 1 (
    py -3 install_register_vessels.py
) else (
    python install_register_vessels.py
)
set "result=%errorlevel%"
if not "%result%"=="0" echo Setup failed. Check the message above. Python 3.11+ is available from https://www.python.org/downloads/
pause
exit /b %result%
