@echo off
setlocal
cd /d "%~dp0"
set PYTHONPATH=
if exist local.cmd call local.cmd
if not exist .venv\Scripts\python.exe (
  echo See README.md - set up .venv first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -E -X utf8 -m app %*
if errorlevel 1 pause
