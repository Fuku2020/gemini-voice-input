import ctypes
from ctypes import wintypes
import threading
import time
import winsound
import pyperclip

user32 = ctypes.windll.user32

# Hotkey modifier constants
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

VK_MENU = 0x12      # Alt key
VK_CONTROL = 0x11   # Ctrl key
VK_SHIFT = 0x10
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_V = 0x56
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP_ENABLE_REC_KEYS = 0x8001
WM_APP_DISABLE_REC_KEYS = 0x8002
WM_APP_UPDATE_COPY_LAST = 0x8003
HOTKEY_ID_COPY_LAST = 2
HOTKEY_ID_ENTER = 101
HOTKEY_ID_ESC = 102

# Supported virtual key codes
VK_MAP: dict[str, tuple[int, str]] = {
    **{chr(c).lower(): (c, chr(c)) for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): (ord(str(d)), str(d)) for d in range(10)},
    **{f"f{n}": (0x6F + n, f"F{n}") for n in range(1, 13)},
    "space": (0x20, "Space"),
    "tab": (0x09, "Tab"),
    "capslock": (0x14, "CapsLock"),
    "insert": (0x2D, "Insert"),
    "home": (0x24, "Home"),
    "end": (0x23, "End"),
    "pageup": (0x21, "PageUp"),
    "pagedown": (0x22, "PageDown"),
    "pause": (0x13, "Pause"),
    "backquote": (0xC0, "`"),
    "`": (0xC0, "`"),
    "-": (0xBD, "-"),
    "minus": (0xBD, "-"),
    "=": (0xBB, "="),
    "equal": (0xBB, "="),
    "[": (0xDB, "["),
    "]": (0xDD, "]"),
    ";": (0xBA, ";"),
    "'": (0xDE, "'"),
    ",": (0xBC, ","),
    ".": (0xBE, "."),
    "/": (0xBF, "/"),
    "\\": (0xDC, "\\"),
}

SOLO_ALLOWED_KEYS = {f"f{n}" for n in range(1, 13)} | {"insert", "pause", "capslock"}

# SendInput structures
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTunion(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTunion)]


def parse_hotkey(spec: str) -> tuple[int, int, str]:
    """Parses a hotkey string like 'Alt+E', 'Ctrl+Shift+Space', or 'F9'.
    Returns (win32_modifiers, vk_code, normalized_display_str).
    Raises ValueError if invalid or unsafe.
    """
    raw = (spec or "").strip()
    if not raw:
        raise ValueError("快捷键不能为空")

    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        raise ValueError("快捷键格式无效")

    mods = 0
    mod_names: list[str] = []
    key_token: str | None = None

    for p in parts:
        low = p.lower()
        if low in ("ctrl", "control"):
            if not (mods & MOD_CONTROL):
                mods |= MOD_CONTROL
                mod_names.append("Ctrl")
        elif low in ("alt", "option"):
            if not (mods & MOD_ALT):
                mods |= MOD_ALT
                mod_names.append("Alt")
        elif low == "shift":
            if not (mods & MOD_SHIFT):
                mods |= MOD_SHIFT
                mod_names.append("Shift")
        elif low in ("win", "meta", "super", "cmd"):
            if not (mods & MOD_WIN):
                mods |= MOD_WIN
                mod_names.append("Win")
        else:
            if key_token is not None:
                raise ValueError(f"不能同时包含多个主键：{key_token} 和 {p}")
            key_token = low

    if not key_token or key_token not in VK_MAP:
        raise ValueError(f"不支持的按键：{key_token or raw}")

    if mods == 0 and key_token not in SOLO_ALLOWED_KEYS:
        raise ValueError("字母/数字/空格键必须配合 Alt、Ctrl 或 Shift 使用（功能键 F1~F12 可单键使用）")

    vk, display_key = VK_MAP[key_token]
    # Canonical modifier order: Ctrl + Alt + Shift + Win + Key
    ordered_mods = [m for m in ("Ctrl", "Alt", "Shift", "Win") if m in mod_names]
    normalized = "+".join(ordered_mods + [display_key])
    return mods, vk, normalized


def get_foreground_window() -> int:
    """Return the current Win32 foreground window handle (HWND), or 0 if unavailable."""
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def is_window_valid(hwnd: int) -> bool:
    """Return True if the given Win32 HWND still refers to an existing window."""
    if not hwnd:
        return False
    try:
        return bool(user32.IsWindow(wintypes.HWND(hwnd)))
    except Exception:
        return False


def _send_key(vk: int, key_up: bool = False) -> int:
    flags = KEYEVENTF_KEYUP if key_up else 0
    inp = INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUTunion(
            ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=None)
        ),
    )
    return int(user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)))


def wait_for_modifiers_release(timeout: float = 0.5) -> None:
    """Wait until Alt/Shift/Win/Ctrl are released so Ctrl+V won't become Alt+Ctrl+V."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        held = any(
            (user32.GetAsyncKeyState(vk) & 0x8000) != 0
            for vk in (VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN)
        )
        if not held:
            break
        time.sleep(0.015)


def paste_text_at_cursor(text: str, restore_clipboard: bool = True) -> bool:
    if not text:
        return False

    old_clipboard = None
    if restore_clipboard:
        try:
            old_clipboard = pyperclip.paste()
        except Exception:
            old_clipboard = None

    try:
        pyperclip.copy(text)
    except Exception:
        return False

    wait_for_modifiers_release(0.5)
    time.sleep(0.04)

    sent = 0
    sent += _send_key(VK_CONTROL, key_up=False)
    sent += _send_key(VK_V, key_up=False)
    time.sleep(0.02)
    sent += _send_key(VK_V, key_up=True)
    sent += _send_key(VK_CONTROL, key_up=True)
    if sent < 4:
        return False

    if restore_clipboard and old_clipboard is not None:
        def _restore():
            time.sleep(0.35)
            try:
                if pyperclip.paste() == text:
                    pyperclip.copy(old_clipboard)
            except Exception:
                pass

        threading.Thread(target=_restore, daemon=True).start()
    return True


def play_beep(kind: str, enabled: bool = True) -> None:
    if not enabled:
        return

    def _run():
        try:
            if kind == "start":
                winsound.Beep(880, 70)
            elif kind == "stop":
                winsound.Beep(660, 70)
            elif kind == "done":
                winsound.Beep(1046, 55)
            elif kind == "error":
                winsound.Beep(330, 180)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


class GlobalHotkeyListener:
    """Registers a configurable global hotkey via Win32 RegisterHotKey with live reload, rollback,
    and temporary Enter (confirm) / Esc (cancel) capture active ONLY while recording.
    """

    def __init__(
        self,
        callback,
        hotkey_spec: str = "Alt+E",
        hotkey_id: int = 1,
        on_enter=None,
        on_escape=None,
        copy_last_hotkey_spec: str = "",
        on_copy_last=None,
    ):
        self.callback = callback
        self.on_enter = on_enter
        self.on_escape = on_escape
        self.on_copy_last = on_copy_last
        self.hotkey_id = hotkey_id
        self.hotkey_spec = hotkey_spec
        self._mods, self._vk, self.hotkey_spec = parse_hotkey(hotkey_spec)

        self.copy_last_hotkey_spec = ""
        self._copy_mods = 0
        self._copy_vk = 0
        if (copy_last_hotkey_spec or "").strip():
            try:
                self._copy_mods, self._copy_vk, self.copy_last_hotkey_spec = parse_hotkey(
                    copy_last_hotkey_spec
                )
            except ValueError:
                self.copy_last_hotkey_spec = ""

        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready_event = threading.Event()
        self.register_error: str | None = None
        self.copy_last_register_error: str | None = None
        self._lock = threading.Lock()
        self._rec_keys_active = False

    def set_recording_keys_active(self, active: bool) -> None:
        """Dynamically enables/disables global Enter & Esc interception ONLY during recording."""
        if self._thread_id:
            msg_id = WM_APP_ENABLE_REC_KEYS if active else WM_APP_DISABLE_REC_KEYS
            user32.PostThreadMessageW(self._thread_id, msg_id, 0, 0)

    def start(self) -> None:
        with self._lock:
            self._start_locked(self._mods, self._vk, self.hotkey_spec)

    def _start_locked(self, mods: int, vk: int, spec: str) -> None:
        self._ready_event = threading.Event()
        self.register_error = None
        self.copy_last_register_error = None
        self._thread = threading.Thread(
            target=self._loop,
            args=(mods, vk, spec, self._copy_mods, self._copy_vk, self.copy_last_hotkey_spec),
            daemon=True,
        )
        self._thread.start()
        if not self._ready_event.wait(timeout=3.0):
            self.register_error = "Windows did not confirm hotkey registration"

    def _stop_locked(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._thread_id = None

    def update_hotkey(self, new_spec: str) -> tuple[bool, str]:
        """Re-registers a new hotkey live. Rolls back automatically if occupied."""
        try:
            new_mods, new_vk, norm_spec = parse_hotkey(new_spec)
        except ValueError as e:
            return False, str(e)

        with self._lock:
            if self.copy_last_hotkey_spec and norm_spec == self.copy_last_hotkey_spec:
                return False, f"快捷键 {norm_spec} 与「复制上次转写」快捷键冲突，请换一个"
            if norm_spec == self.hotkey_spec and not self.register_error:
                return True, norm_spec

            old_mods, old_vk, old_spec = self._mods, self._vk, self.hotkey_spec
            self._stop_locked()
            self._start_locked(new_mods, new_vk, norm_spec)

            if self.register_error:
                # Roll back to previous working hotkey
                self._stop_locked()
                self._start_locked(old_mods, old_vk, old_spec)
                return False, f"快捷键 {norm_spec} 已被其他软件占用，已保留 {old_spec}"

            self._mods, self._vk, self.hotkey_spec = new_mods, new_vk, norm_spec
            return True, norm_spec

    def update_copy_last_hotkey(self, new_spec: str) -> tuple[bool, str]:
        """Re-registers or clears the optional 'copy last transcript' hotkey live."""
        raw = (new_spec or "").strip()
        if not raw:
            with self._lock:
                if not self.copy_last_hotkey_spec:
                    return True, ""
                self._copy_mods, self._copy_vk, self.copy_last_hotkey_spec = 0, 0, ""
                self._stop_locked()
                self._start_locked(self._mods, self._vk, self.hotkey_spec)
                return True, ""

        try:
            new_mods, new_vk, norm_spec = parse_hotkey(raw)
        except ValueError as e:
            return False, str(e)

        with self._lock:
            if norm_spec == self.hotkey_spec:
                return False, f"快捷键 {norm_spec} 与录音快捷键冲突，请换一个"
            if norm_spec == self.copy_last_hotkey_spec and not self.copy_last_register_error:
                return True, norm_spec

            old_mods, old_vk, old_spec = self._copy_mods, self._copy_vk, self.copy_last_hotkey_spec
            self._copy_mods, self._copy_vk, self.copy_last_hotkey_spec = new_mods, new_vk, norm_spec
            self._stop_locked()
            self._start_locked(self._mods, self._vk, self.hotkey_spec)

            if self.copy_last_register_error:
                self._copy_mods, self._copy_vk, self.copy_last_hotkey_spec = old_mods, old_vk, old_spec
                self._stop_locked()
                self._start_locked(self._mods, self._vk, self.hotkey_spec)
                kept = f"，已保留 {old_spec}" if old_spec else ""
                return False, f"快捷键 {norm_spec} 已被其他软件占用{kept}"

            return True, norm_spec

    def _loop(
        self,
        mods: int,
        vk: int,
        spec: str,
        copy_mods: int = 0,
        copy_vk: int = 0,
        copy_spec: str = "",
    ) -> None:
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        ok = user32.RegisterHotKey(None, self.hotkey_id, mods | MOD_NOREPEAT, vk)
        if not ok:
            err = ctypes.GetLastError()
            self.register_error = f"RegisterHotKey({spec}) failed, Win32 error={err}"
            self._ready_event.set()
            return

        copy_registered = False
        if copy_spec and copy_vk and self.on_copy_last:
            if user32.RegisterHotKey(None, HOTKEY_ID_COPY_LAST, copy_mods | MOD_NOREPEAT, copy_vk):
                copy_registered = True
            else:
                err = ctypes.GetLastError()
                self.copy_last_register_error = (
                    f"RegisterHotKey({copy_spec}) failed, Win32 error={err}"
                )

        self._ready_event.set()
        msg = wintypes.MSG()
        rec_keys_registered = False

        def _unregister_rec_keys():
            nonlocal rec_keys_registered
            if rec_keys_registered:
                user32.UnregisterHotKey(None, HOTKEY_ID_ENTER)
                user32.UnregisterHotKey(None, HOTKEY_ID_ESC)
                rec_keys_registered = False

        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == WM_APP_ENABLE_REC_KEYS:
                    if not rec_keys_registered:
                        if self.on_enter:
                            user32.RegisterHotKey(None, HOTKEY_ID_ENTER, MOD_NOREPEAT, VK_RETURN)
                        if self.on_escape:
                            user32.RegisterHotKey(None, HOTKEY_ID_ESC, MOD_NOREPEAT, VK_ESCAPE)
                        rec_keys_registered = True
                elif msg.message == WM_APP_DISABLE_REC_KEYS:
                    _unregister_rec_keys()
                elif msg.message == WM_HOTKEY:
                    if msg.wParam == self.hotkey_id:
                        threading.Thread(target=self.callback, daemon=True).start()
                    elif msg.wParam == HOTKEY_ID_COPY_LAST and self.on_copy_last:
                        threading.Thread(target=self.on_copy_last, daemon=True).start()
                    elif msg.wParam == HOTKEY_ID_ENTER and self.on_enter:
                        _unregister_rec_keys()
                        threading.Thread(target=self.on_enter, daemon=True).start()
                    elif msg.wParam == HOTKEY_ID_ESC and self.on_escape:
                        _unregister_rec_keys()
                        threading.Thread(target=self.on_escape, daemon=True).start()
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            _unregister_rec_keys()
            if copy_registered:
                user32.UnregisterHotKey(None, HOTKEY_ID_COPY_LAST)
            user32.UnregisterHotKey(None, self.hotkey_id)

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()
