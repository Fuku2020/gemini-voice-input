@echo off
setlocal
set PYTHONUTF8=1
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo Run install.bat before launching Gemini Voice Input.
    exit /b 1
)
start "" /D "%~dp0." "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py"
