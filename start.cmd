@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONNOUSERSITE=1"
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Please create .venv and install requirements.txt first. See README.md.
  exit /b 1
)
if "%~1"=="" goto pilot
if /i "%~1"=="pilot" goto pilot
if /i "%~1"=="check" goto check
if /i "%~1"=="demo" goto demo
if /i "%~1"=="site" goto site
echo Usage: start.cmd [pilot^|check^|site^|demo]
exit /b 2
:pilot
"%PY%" -B hub.py pilot
exit /b %errorlevel%
:check
"%PY%" -B check_pilot.py
if errorlevel 1 exit /b 1
"%PY%" -B check_pilot.py --restart
if errorlevel 1 exit /b 1
"%PY%" -B check.py
exit /b %errorlevel%
:site
"%PY%" -B hub.py site
exit /b %errorlevel%
:demo
"%PY%" -B hub.py demo --pair-browser
exit /b %errorlevel%
