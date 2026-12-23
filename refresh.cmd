@echo off
chcp 65001 >nul
set "DIR=%~dp0"
if exist "D:\anaconda\python.exe" (
  set "PY=D:\anaconda\python.exe"
) else (
  set "PY=python"
)
"%PY%" "%DIR%skill-audit.py"
"%PY%" "%DIR%skill-panel.py" --open
