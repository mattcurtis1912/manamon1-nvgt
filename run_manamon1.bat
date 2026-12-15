@echo off
rem Runs the Manamon 1 NVGT port from source.
rem First-time setup: python tools\convert_assets.py   (converts your Manamon 1 data.dat into game\)
cd /d "%~dp0game"
if not exist sounds (
  echo The game assets are missing. Run: python tools\convert_assets.py
  pause
  exit /b 1
)
copy /y "%~dp0native\m1sapi\m1sapi.dll" . >nul
if not exist manamon1.nvgt (
  > manamon1.nvgt echo #include "../src/manamon1.nvgt"
)
"C:\nvgt\nvgt.exe" manamon1.nvgt
