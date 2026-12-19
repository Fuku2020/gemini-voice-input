@echo off
setlocal
set PYTHONUTF8=1
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
if not exist "%ROOT%\.venv\Scripts\pythonw.exe" (
    echo Run scripts\install.bat before launching Gemini Voice Input.
    exit /b 1
)
start "" /D "%ROOT%" "%ROOT%\.venv\Scripts\pythonw.exe" "%ROOT%\app.py"
