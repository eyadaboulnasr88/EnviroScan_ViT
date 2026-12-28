@echo off
rem Double-click to start the virtual drone (Windows). The first start needs internet.
cd /d "%~dp0"
if not exist .venv\ready (
  py -3 -m venv .venv && .venv\Scripts\pip install -r requirements.txt && echo ok> .venv\ready
)
.venv\Scripts\python -u drone.py %*
pause
