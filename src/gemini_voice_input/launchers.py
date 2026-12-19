"""Windows entry points shared by the settings and the updater."""
import os
from pathlib import Path
import subprocess
import sys

from .paths import DATA_DIR, FROZEN, RESOURCE_DIR, get_icon_path

LINK_NAME = "Gemini 语音输入.lnk"
POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def desktop_link():
    import winreg
    folder = Path(os.environ["USERPROFILE"]) / "Desktop"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            value, _ = winreg.QueryValueEx(key, "Desktop")
            if (resolved := Path(os.path.expandvars(value))).is_absolute():
                folder = resolved
    except OSError:
        pass
    return folder / LINK_NAME


def startup_link():
    # shell:Startup resolves the user's actual known folder, including redirection.
    folder = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup"
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            value, _ = winreg.QueryValueEx(key, "Startup")
            resolved = Path(os.path.expandvars(value))
            if resolved.is_absolute():
                folder = resolved
    except OSError:
        pass
    return folder / LINK_NAME


def launch_command(data=DATA_DIR):
    if FROZEN:
        return [str(Path(sys.executable).resolve())]
    preferred = data / ".venv/Scripts/pythonw.exe"
    target = preferred if preferred.is_file() else Path(sys.executable).with_name("pythonw.exe")
    return [str(target), str(data / "app.py")]


def write_shortcut(path):
    command = launch_command()
    icon = command[0] if FROZEN else str(get_icon_path(RESOURCE_DIR))
    env = dict(os.environ, GVI_LINK=str(path), GVI_TARGET=command[0],
               GVI_ARGUMENTS=f'"{command[1]}"' if len(command) > 1 else "",
               GVI_WORK=str(DATA_DIR), GVI_ICON=icon)
    subprocess.run([str(POWERSHELL), "-NoProfile", "-NonInteractive", "-Command",
        "$ErrorActionPreference='Stop';"
        "$l=(New-Object -ComObject WScript.Shell).CreateShortcut($env:GVI_LINK);"
        "$l.TargetPath=$env:GVI_TARGET;$l.Arguments=$env:GVI_ARGUMENTS;"
        "$l.WorkingDirectory=$env:GVI_WORK;$l.IconLocation=$env:GVI_ICON+',0';$l.Save()"],
        env=env, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
