@echo off
cd /d "%~dp0"
.venv\Scripts\python -m manamon_server %*
pause
