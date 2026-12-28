@echo off
rem ============================================================
rem  SE-QA one-click launcher  (double-click this file)
rem  Fixed interpreter: D:\SE-QA-Env\venv\Scripts\python.exe (Python 3.10, deps ready)
rem  Keep this file ASCII-only with CRLF line endings. Do not add BOM.
rem ============================================================
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
rem offline wheels first, domestic mirror as backup
set "PIP_INDEX_URL=https://mirrors.huaweicloud.com/repository/pypi/simple"
set "PIP_TIMEOUT=60"

rem 1st choice: the project venv on D: (Python 3.10, all deps installed)
set "PY=D:\SE-QA-Env\venv\Scripts\python.exe"
if exist "%PY%" goto :run

rem 2nd choice: bare Python 3.10 on D: (launch.py will install deps into it)
set "PY=D:\SE-QA-Env\Python310\python.exe"
if exist "%PY%" goto :run

rem 3rd choice: whatever python is in PATH
echo [WARN] D:\SE-QA-Env venv not found, falling back to PATH python.
set "PY=python"
where python >nul 2>nul
if errorlevel 1 (
    where py >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Python not found. Install Python 3.10+ and add it to PATH.
        pause
        exit /b 1
    )
    set "PY=py"
)

:run
echo Interpreter: %PY%
echo Starting SE-QA ...
"%PY%" "%~dp0scripts\launch.py"
set "CODE=%errorlevel%"
echo.
if not "%CODE%"=="0" echo [ERROR] Startup failed, exit code %CODE%. Copy the messages above.
echo Press any key to close this window.
pause >nul
exit /b %CODE%
