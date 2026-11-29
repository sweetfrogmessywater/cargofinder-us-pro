@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ==================================================
echo   CargoFinder AI Pro (US Edition) - Auto Launch
echo ==================================================

set PYTHON_CMD=
where py >nul 2>&1
if %errorlevel%==0 (
    set PYTHON_CMD=py -3
) else (
    where python >nul 2>&1
    if %errorlevel%==0 (
        set PYTHON_CMD=python
    )
)

if "%PYTHON_CMD%"=="" (
    echo [ERROR] Python 3 not found. Install Python from python.org ^(check Add Python to PATH^).
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating virtual environment .venv...
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv.
        pause
        exit /b 1
    )
)

if not exist ".venv\.deps_installed" (
    echo [2/2] Installing dependencies ^(takes 30-60s^)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies. Check your internet connection.
        pause
        exit /b 1
    )
    echo ok > ".venv\.deps_installed"
)

echo.
echo Launching CargoFinder AI Pro...
echo Press Ctrl+C or close this window to stop.
echo.
".venv\Scripts\python.exe" -m streamlit run app.py
pause
