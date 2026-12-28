@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
title Qidian Hotel Finder

py -3 --version >nul 2>nul
if not errorlevel 1 (
    py -3 app.py --open %*
    if errorlevel 1 pause
    goto :end
)

python --version >nul 2>nul
if not errorlevel 1 (
    python app.py --open %*
    if errorlevel 1 pause
    goto :end
)

echo.
echo Python 3.10 or newer was not found.
echo Please install Python and tick "Add Python to PATH":
echo https://www.python.org/downloads/windows/
echo.
pause

:end
endlocal
