@echo off
chcp 65001 >nul
title Cockpit - IA local
cd /d "%~dp0.."
set "PY=python"
where python >nul 2>&1 || set "PY=py -3"
if not exist "cockpit\cockpit.config.json" %PY% scripts\autopilot.py --write-cockpit
if not exist "cockpit\cockpit.config.json" (
  echo.
  echo  Nao consegui criar a configuracao. Rode antes: python scripts\autopilot.py
  pause
  exit /b 1
)
start "" /B cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:18089"
%PY% cockpit\cockpit.py
pause
