@echo off
rem Builds "dist\Manamon Server Manager.exe" (needs the .venv: python -m venv .venv, then
rem .venv\Scripts\pip install wxPython accessible-output2 websockets argon2-cffi pyinstaller)
cd /d "%~dp0"
.venv\Scripts\pyinstaller --noconfirm --onefile --windowed --name "Manamon Server Manager" --paths ..\server --collect-all accessible_output2 --hidden-import manamon_server.server --hidden-import manamon_server.db manamon_manager.py
pause
