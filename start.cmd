@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHON=.venv313\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo Create the virtual environment first. See README.md for setup.
    exit /b 1
)
"%PYTHON%" -m uvicorn app.main:app --host 127.0.0.1 --port 8001 --workers 1
