@echo off
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
cd /d "%~dp0"
cl /nologo /O2 /EHsc /std:c++17 /MT /LD m1sapi.cpp /Fe:m1sapi.dll ole32.lib sapi.lib user32.lib advapi32.lib winhttp.lib
