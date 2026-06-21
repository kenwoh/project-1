@echo off
setlocal enabledelayedexpansion

echo ============================================
echo   IBKR Wheel Screener — Dashboard Launcher
echo ============================================
echo.

:: Check for .env
if not exist ".env" (
    echo [SETUP] .env not found. Copying .env.example to .env...
    copy .env.example .env >nul
    echo [SETUP] Please edit .env with your IBKR connection settings before continuing.
    echo         Notepad will open .env now.
    notepad .env
    echo.
    echo Press any key after saving .env to continue...
    pause >nul
)

:: Check for Python
where python >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python not found in PATH.
    echo         Please install Python 3.11+ from https://www.python.org/
    echo         Ensure "Add Python to PATH" is checked during installation.
    pause
    exit /b 1
)

:: Display Python version
for /f "tokens=2" %%v in ('python --version 2^>^&1') do echo [INFO] Python %%v detected.

:: Check for venv
if not exist "venv\Scripts\activate.bat" (
    echo [SETUP] Creating virtual environment...
    python -m venv venv
    if %errorlevel% neq 0 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

:: Activate venv
call venv\Scripts\activate.bat

:: Install/update dependencies
echo [SETUP] Installing dependencies...
pip install -r requirements.txt --quiet
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

:: Create cache directory
if not exist "cache\yfinance" (
    mkdir cache\yfinance >nul 2>&1
)

echo.
echo [INFO] Make sure IB Gateway is running and logged in.
echo [INFO] Starting dashboard server at http://localhost:5000
echo [INFO] Press Ctrl+C to stop the server.
echo.

:: Start server
python -m src.server

:: Open browser (runs after server stops, or immediately if server is backgrounded)
start http://localhost:5000

endlocal
