@echo off
setlocal
set PYTHONUTF8=1
chcp 65001 >nul
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%" || exit /b 1
where python.exe >nul 2>nul || (
    echo Install 64-bit Python 3.12 before running this setup.
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    python.exe -m venv .venv || exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
if not exist ".env" copy ".env.example" ".env" >nul
".venv\Scripts\python.exe" -c "import sys; sys.path.insert(0, 'src'); from gemini_voice_input.launchers import desktop_link, write_shortcut; write_shortcut(desktop_link())" || exit /b 1
start "" /D "%ROOT%" "%ROOT%\.venv\Scripts\pythonw.exe" "%ROOT%\app.py" --open-settings
