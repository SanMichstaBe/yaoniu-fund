@echo off
chcp 65001 >nul
cd /d "%~dp0"
title YaoNiu Fund Analysis System

echo ========================================
echo   YaoNiu Fund Analysis System Launcher
echo ========================================
echo.

where python >nul 2>&1
if errorlevel 1 goto python_missing

python -c "import sys; v=sys.version_info; assert (3, 10) <= v[:2] < (3, 13)" >nul 2>&1
if errorlevel 1 goto python_bad

set "VENV_DIR=.venv"
set "PYTHON_EXE=%VENV_DIR%\Scripts\python.exe"

if exist "%PYTHON_EXE%" (
    "%PYTHON_EXE%" -c "import sys; v=sys.version_info; assert (3, 10) <= v[:2] < (3, 13)" >nul 2>&1
    if errorlevel 1 (
        echo Existing .venv uses an unsupported Python version; keeping it unchanged.
        set "VENV_DIR=.venv-supported"
        set "PYTHON_EXE=.venv-supported\Scripts\python.exe"
    )
)

if not exist "%PYTHON_EXE%" (
    echo [1/3] Creating virtual environment...
    python -m venv "%VENV_DIR%"
    if errorlevel 1 goto venv_failed
    echo [2/3] Installing dependencies...
    "%PYTHON_EXE%" -m pip install -r requirements.txt
    if errorlevel 1 goto install_failed
) else (
    echo [1/3] Virtual environment ready.
    echo [2/3] Verifying exact dependencies...
    "%PYTHON_EXE%" -m pip install -r requirements.txt
    if errorlevel 1 goto install_failed
)

echo [3/3] Starting app...
echo.
echo Open in browser: http://localhost:8505
echo.
start http://localhost:8505
"%PYTHON_EXE%" -m streamlit run app.py --server.address 127.0.0.1 --server.port 8505 --server.headless true
goto end

:python_missing
echo [Error] Python 3.10-3.12 is required, but python was not found.
echo Download: https://www.python.org/downloads/
pause
exit /b 1

:python_bad
echo [Error] Python 3.10-3.12 is required. Python 3.9 is no longer security-supported, and 3.13+ is not yet verified.
python --version
echo Download: https://www.python.org/downloads/
pause
exit /b 1

:venv_failed
echo [Error] Failed to create virtual environment.
pause
exit /b 1

:install_failed
echo [Error] Dependency installation failed. Please check network or Python environment.
pause
exit /b 1

:end
pause
