@echo off
setlocal
set PYTHONUTF8=1
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
where python.exe >nul 2>nul || (
    echo Install 64-bit Python 3.12 before running this setup.
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    python.exe -m venv .venv || exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
if not exist ".env" copy ".env.example" ".env" >nul
".venv\Scripts\python.exe" -c "from launchers import desktop_link, write_shortcut; write_shortcut(desktop_link())" || exit /b 1
start "" ".venv\Scripts\pythonw.exe" "%~dp0app.py" --open-settings
