@echo off
setlocal
cd /d "%~dp0"
title Chess Screen Assistant

set PY=
where py >nul 2>nul
if not errorlevel 1 set PY=py -3
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 set PY=python
)
if not defined PY (
    echo Python 3.10 or newer was not found.
    echo Install it from https://python.org and tick "Add to PATH", then run this again.
    pause
    exit /b 1
)

%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 (
    echo Python 3.10 or newer is required. Yours is older.
    pause
    exit /b 1
)
for /f "delims=" %%v in ('%PY% -V 2^>^&1') do echo Python found: %%v

%PY% -m pip --version >nul 2>nul
if errorlevel 1 (
    echo pip is missing. Run:  %PY% -m ensurepip --upgrade
    pause
    exit /b 1
)

%PY% -c "import mss, cv2, numpy, chess, PySide6" >nul 2>nul
if errorlevel 1 (
    echo Installing dependencies into your user site ^(no virtual environment^)...
    %PY% -m pip install --user -r requirements.txt
    if errorlevel 1 (
        echo Install failed. Check your connection and run this again.
        pause
        exit /b 1
    )
)

where stockfish >nul 2>nul
if errorlevel 1 (
    if not exist "C:\Program Files\Stockfish\stockfish.exe" (
        echo.
        echo NOTE: Stockfish not found. Install it with:  winget install Stockfish
        echo       or use the "Stockfish..." button in the window.
        echo.
    )
)

%PY% main.py %*
if errorlevel 1 pause