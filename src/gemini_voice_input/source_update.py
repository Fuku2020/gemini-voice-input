"""Update the configured upstream checkout without clobbering ignored data."""
import ast
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid

if __name__ == "__main__" and not __package__:
    _src_dir = str(Path(__file__).resolve().parents[1])
    if _src_dir not in sys.path:
        sys.path.insert(0, _src_dir)
    __package__ = "gemini_voice_input"

from .handoff import GATE, STAGE_ENV
from .updater import SemVer, UpdateError

PROTECTED_NAMES = {
    "ui_settings.json", "history.json", "quota_state.json", "voice_input.log",
    ".web_settings_profile", "local_models", "models", ".venv", "venv",
    ".git", ".cache", "evidence", "__pycache__", "build", "dist",
}
SHA = re.compile(r"[0-9a-f]{40,64}")
REF = re.compile(r"refs/heads/[A-Za-z0-9_./-]+")
REMOTE = re.compile(r"[A-Za-z0-9_.-]+")


def _plain(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
        raise UpdateError("unsafe_paths")


def _environment():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.pop("GEMINI_API_KEY", None)
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GIT_EDITOR="true", GIT_MERGE_AUTOEDIT="no")
    return env


def git(root, *args, timeout=20, code="git_failed", optional=False):
    executable = shutil.which("git")
    if not executable:
        raise UpdateError("git_required")
    try:
        p = subprocess.run([executable, "-c", "core.hooksPath=NUL", "-c", "maintenance.auto=false",
                            "-c", "protocol.ext.allow=never", "--no-optional-locks", *args],
                           cwd=root, env=_environment(), capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        raise UpdateError(code) from None
    if p.returncode:
        if optional:
            return None
        raise UpdateError(code)
    return p.stdout


def _lines(data):
    return data.decode("utf-8", errors="strict").strip()


def _assert_clean(root, old=None):
    top = git(root, "rev-parse", "--show-toplevel", code="git_required")
    if Path(_lines(top)).resolve() != root.resolve() or not (root / ".git").is_dir():
        raise UpdateError("git_required")
    _plain(root / ".git")
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "index.lock"):
        if (root / ".git" / name).exists():
            raise UpdateError("dirty_tree")
    if git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none"):
        raise UpdateError("dirty_tree")
    flags = git(root, "ls-files", "-v", "-z")
    if any(line.startswith(b"S ") or line[0:1].islower() for line in flags.split(b"\0") if line):
        raise UpdateError("dirty_tree")
    head = _lines(git(root, "rev-parse", "--verify", "HEAD"))
    if not SHA.fullmatch(head) or old and old != head:
        raise UpdateError("branch_changed")
    return head


def _safe_change(root, name, tracked_before):
    parts = name.split("/")
    if any(not p or p in {".", ".."} or p[-1] in " ." or "\\" in p or ":" in p or "~" in p
           or p.casefold() in PROTECTED_NAMES or
           (p.casefold().startswith(".env") and p != ".env.example")
           or p.casefold().startswith((".gvi-update", "secrets", "credentials", "cookies"))
           or p.casefold().endswith((".pem", ".pfx", ".p12", ".key", ".log", ".lnk", ".bin", ".onnx"))
           for p in parts):
        raise UpdateError("unsafe_paths")
    path = root
    for part in parts:
        path = path / part
        _plain(path)
        if path != root.joinpath(*parts) and path.exists() and not path.is_dir():
            raise UpdateError("unsafe_paths")
    if path.exists() and (name not in tracked_before or not path.is_file()):
        raise UpdateError("ignored_collision")


def _verify_change(root, old, new):
    if git(root, "merge-base", "--is-ancestor", old, new, optional=True) is None:
        raise UpdateError("not_fast_forward")
    before = set(git(root, "ls-files", "-z").decode("utf-8").split("\0"))
    if len(before) != len(set(map(str.casefold, before))):
        raise UpdateError("unsafe_paths")
    changes = git(root, "diff", "--name-only", "--no-renames", "-z", old, new).decode("utf-8").split("\0")
    for name in filter(None, changes):
        _safe_change(root, name, before)
    names = set()
    for entry in git(root, "ls-tree", "-r", "-z", new).decode("utf-8").split("\0"):
        if entry:
            fields, path = entry.split("\t", 1)
            if fields.split()[0] not in {"100644", "100755"} or path.casefold() in names:
                raise UpdateError("unsafe_paths")
            names.add(path.casefold())
    return "requirements.txt" in changes


def _version_at(root, commit):
    raw = git(root, "show", f"{commit}:src/gemini_voice_input/version.py", optional=True)
    if raw is None:
        raw = git(root, "show", f"{commit}:version.py")
    try:
        tree = ast.parse(raw.decode("utf-8"))
        return next(SemVer.parse(ast.literal_eval(node.value))
                    for node in tree.body if isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "VERSION" for t in node.targets))
    except (SyntaxError, StopIteration, ValueError, UnicodeError):
        raise UpdateError("version_mismatch") from None


def prepare_source(root, stage, expected):
    old = _assert_clean(root)
    output = git(root, "for-each-ref", "--format=%(refname)%09%(upstream:remotename)%09%(upstream:remoteref)")
    branch = _lines(git(root, "symbolic-ref", "-q", "HEAD", code="no_upstream"))
    remote, ref = "", ""
    for record in output.decode("utf-8").splitlines():
        if len(fields := record.split("\t")) == 3 and fields[0] == branch:
            remote, ref = fields[1:]
            break
    if (not REMOTE.fullmatch(remote) or remote in {".", ".."} or not REF.fullmatch(ref)
            or git(root, "remote", "get-url", remote, optional=True) is None):
        raise UpdateError("no_upstream")
    tmp = f"refs/gvi-update/{uuid.uuid4().hex}"
    try:
        git(root, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
            remote, f"{ref}:{tmp}", timeout=90, code="fetch_failed")
        new = _lines(git(root, "rev-parse", "--verify", f"{tmp}^{{commit}}"))
        if not SHA.fullmatch(new) or new == old or _version_at(root, new) != SemVer.parse(expected):
            raise UpdateError("version_mismatch")
        deps = _verify_change(root, old, new)
    finally:
        git(root, "update-ref", "-d", tmp, optional=True)
    python = root / ".venv/Scripts/python.exe"
    if not python.is_file():
        raise UpdateError("venv_required")
    _plain(root / ".venv")
    _plain(root / ".venv/Scripts")
    _plain(python)
    if subprocess.run([str(python), "-m", "pip", "--version"], cwd=root, env=_environment(),
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                      creationflags=subprocess.CREATE_NO_WINDOW, timeout=10).returncode:
        raise UpdateError("venv_required")
    from .version import VERSION
    meta = {"old": old, "new": new, "branch": branch, "dependencies": deps,
            "from_version": VERSION, "to_version": expected}
    (stage / "source-plan.json").write_text(json.dumps(meta), encoding="utf-8")
    return [str(python), "-B", str(root / "src" / "gemini_voice_input" / "source_update.py"), str(stage)]


def _wait_old(pid, created):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    p = kernel.OpenProcess(0x00101000, False, pid)
    if not p:
        if ctypes.get_last_error() == 87:  # PID no longer exists
            return
        raise UpdateError("old_identity")
    times = [ctypes.c_ulonglong() for _ in range(4)]
    try:
        if not kernel.GetProcessTimes(p, *(ctypes.byref(t) for t in times)) or times[0].value != created:
            raise UpdateError("old_identity")
        if kernel.WaitForSingleObject(p, 30000) != 0:
            raise UpdateError("old_running")
    finally:
        kernel.CloseHandle(p)


def _backup_venv(root, stage):
    # The running helper and subprocesses use the venv's immutable python.exe launcher.
    # Preserve everything pip may modify, including entry-point scripts.
    relative = ("Lib/site-packages", "Scripts", "Include", "share")
    for area in relative:
        origin = root / ".venv" / area
        if not origin.exists():
            continue
        _plain(origin)
        for item in origin.rglob("*"):
            _plain(item)
        shutil.copytree(origin, stage / "dependency-backup" / area, symlinks=False)
    return relative


def _restore_venv(root, stage, areas):
    for area in areas:
        backup = stage / "dependency-backup" / area
        dest = root / ".venv" / area
        if area == "Scripts":
            # A venv launcher is in use by this helper. Leave identical files alone.
            for item in dest.iterdir():
                original = backup / item.name
                if not original.exists():
                    item.unlink()
                elif item.read_bytes() != original.read_bytes():
                    shutil.copy2(original, item)
            for item in backup.iterdir():
                if not (dest / item.name).exists():
                    shutil.copy2(item, dest / item.name)
        else:
            if dest.exists():
                shutil.rmtree(dest)
            if backup.exists():
                shutil.copytree(backup, dest)


def _pip(root):
    command = [str(root / ".venv/Scripts/python.exe"), "-m", "pip", "--disable-pip-version-check"]
    for args in (["install", "--no-input", "--upgrade-strategy", "only-if-needed", "-r", "requirements.txt"],
                 ["check"]):
        subprocess.run(command + args, cwd=root, env=_environment(), stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=360,
                       creationflags=subprocess.CREATE_NO_WINDOW)


def _restart(root, stage, command, version):
    env = dict(os.environ, **{STAGE_ENV: stage.name})
    ready = stage / "ready"
    ready.unlink(missing_ok=True)
    p = subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
    try:
        until = time.monotonic() + 45
        while time.monotonic() < until:
            if p.poll() is not None:
                raise UpdateError("restart_failed")
            if ready.is_file():
                marker = ready.read_text(encoding="ascii").split()
                if len(marker) == 2 and marker[0].isdigit():
                    if SemVer.parse(marker[1]) != SemVer.parse(version):
                        raise UpdateError("version_mismatch")
                    return
            time.sleep(.1)
        raise UpdateError("restart_timeout")
    except Exception:
        if p.poll() is None:
            taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
            subprocess.run([str(taskkill), "/PID", str(p.pid), "/T", "/F"], check=True, timeout=15,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            p.wait(timeout=10)
        raise


def run(stage):
    root = stage.parent
    gate = root / GATE
    if gate.read_text(encoding="ascii").strip() != stage.name or not stage.name.startswith(".gvi-update-"):
        return
    plan = json.loads((stage / "source-plan.json").read_text(encoding="utf-8"))
    old = json.loads((stage / "handoff.json").read_text(encoding="utf-8"))
    result = root / ".gvi-update-result"
    areas = ()
    checked_out = False
    try:
        _wait_old(old["pid"], old["created"])
    except UpdateError:
        result.write_text("restored", encoding="ascii")
        gate.unlink()
        return
    try:
        _assert_clean(root, plan["old"])
        if _lines(git(root, "symbolic-ref", "-q", "HEAD")) != plan["branch"]:
            raise UpdateError("branch_changed")
        _verify_change(root, plan["old"], plan["new"])
        if plan["dependencies"]:
            areas = _backup_venv(root, stage)
        # The exact verified commit was already fetched from the configured upstream.
        # Do not refetch a moving branch between validation and application.
        trial = stage / "checkout"
        git(root, "worktree", "add", "--detach", str(trial), plan["old"])
        try:
            git(trial, "pull", "--ff-only", "--no-rebase", "--no-autostash", "--no-recurse-submodules",
                str(root), plan["new"])
            if _lines(git(trial, "rev-parse", "HEAD")) != plan["new"]:
                raise UpdateError("version_mismatch")
        finally:
            git(root, "worktree", "remove", str(trial))
        _assert_clean(root, plan["old"])
        _verify_change(root, plan["old"], plan["new"])
        # This final fast-forward explicitly makes Git refuse ignored-file replacements.
        git(root, "merge", "--ff-only", "--no-overwrite-ignore", plan["new"])
        checked_out = True
        if plan["dependencies"]:
            _pip(root)
        _restart(root, stage, old["command"], plan["to_version"])
        result.write_text("updated", encoding="ascii")
    except Exception:
        try:
            if checked_out:
                _assert_clean(root, plan["new"])
                _verify_change_for_rollback(root, plan)
                git(root, "reset", "--keep", plan["old"])
                if areas:
                    _restore_venv(root, stage, areas)
            _restart(root, stage, old["command"], plan["from_version"])
            result.write_text("restored", encoding="ascii")
        except Exception:
            result.write_text("recovery_required", encoding="ascii")
            return
    gate.unlink()
    if Path.cwd() == stage:
        os.chdir(root)
    shutil.rmtree(stage, ignore_errors=True)


def _verify_change_for_rollback(root, plan):
    before = set(git(root, "ls-files", "-z").decode("utf-8").split("\0"))
    for name in filter(None, git(root, "diff", "--name-only", "--no-renames", "-z",
                                 plan["new"], plan["old"]).decode("utf-8").split("\0")):
        _safe_change(root, name, before)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
