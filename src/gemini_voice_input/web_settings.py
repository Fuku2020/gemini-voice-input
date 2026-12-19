import ctypes
import datetime
from ctypes import wintypes
import json
import logging
import os
import secrets
import subprocess
import threading
import time
import webbrowser
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

import pyperclip

from .config import (
    ENV_PATH,
    LOG_PATH,
    history_snapshot,
    is_autostart_enabled,
    load_config,
    load_ui_settings,
    save_api_key,
    save_copy_last_hotkey,
    save_enable_sound,
    save_enter_to_confirm,
    save_hotkey,
    save_local_fallback,
    save_preferred_mode,
    save_restore_clipboard,
    save_ui_settings,
    set_autostart,
)

from .paths import DATA_DIR, RESOURCE_DIR, SETTINGS_HTML_PATH
from .history_store import DEFAULT_RETENTION, history_query, retention_values
from .handoff import restart_result
from .updater import UpdateManager

logger = logging.getLogger("voice_input")
HTML_PATH = SETTINGS_HTML_PATH
WEB_PROFILE_DIR = DATA_DIR / ".web_settings_profile"
PUBLIC_ASSETS = {
    "/assets/wechat_yuanshan.jpg": ("wechat_yuanshan.jpg", "image/jpeg"),
    "/assets/shensuan_logo.png": ("shensuan_logo.png", "image/png"),
}

BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


class WebSettingsServer:
    """Hosts the modern HTML5 Settings Center on localhost and opens it as a crisp native app window."""

    def __init__(
        self,
        on_apply: Callable[[dict], None],
        on_desktop_preview: Callable[[dict, Optional[bool]], None],
        on_hide_desktop_preview: Callable[[], None],
        on_reset_cooldown: Callable[[], None],
        on_update_hotkey: Callable[[str], tuple[bool, str]],
        get_quota: Callable[[], dict],
        local_asr,
        updates=None,
        on_update_copy_last_hotkey: Optional[Callable[[str], tuple[bool, str]]] = None,
        get_failed_audio: Optional[Callable[[], Optional[dict]]] = None,
        on_retry_failed: Optional[Callable[[], tuple[bool, str]]] = None,
    ):
        self.on_apply = on_apply
        self.on_desktop_preview = on_desktop_preview
        self.on_hide_desktop_preview = on_hide_desktop_preview
        self.on_reset_cooldown = on_reset_cooldown
        self.on_update_hotkey = on_update_hotkey
        self.on_update_copy_last_hotkey = on_update_copy_last_hotkey
        self.get_failed_audio = get_failed_audio
        self.on_retry_failed = on_retry_failed
        self.get_quota = get_quota
        self.local_asr = local_asr
        self.updates = updates if updates is not None else UpdateManager()
        self.token = secrets.token_urlsafe(16)
        self._server: Optional[ThreadingHTTPServer] = None
        self._port: int = 0

    def start(self) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return  # Keep console/log clean

            def _check_auth(self) -> bool:
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                hdr = self.headers.get("X-Auth-Token", "")
                qtok = (qs.get("token") or [""])[0]
                return hdr == outer.token or qtok == outer.token

            def _valid_host(self):
                return self.headers.get("Host") == f"127.0.0.1:{outer._port}"

            def _valid_json_post(self):
                origin = self.headers.get("Origin")
                fetch_site = self.headers.get("Sec-Fetch-Site", "same-origin")
                hdr = self.headers.get("X-Auth-Token", "")
                return (hdr == outer.token and fetch_site == "same-origin"
                        and (origin is None or origin == f"http://127.0.0.1:{outer._port}")
                        and self.headers.get_content_type() == "application/json")

            def _send_json(self, obj: dict, status: int = 200) -> None:
                raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if not self._valid_host():
                    self._send_json({"error": "forbidden"}, 403)
                    return
                parsed = urlparse(self.path)
                if self.path in PUBLIC_ASSETS:
                    filename, mime = PUBLIC_ASSETS[self.path]
                    image_path = RESOURCE_DIR / "assets" / filename
                    try:
                        image = image_path.read_bytes()
                    except FileNotFoundError:
                        self._send_json({"error": "not_found"}, 404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", mime)
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Length", str(len(image)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(image)
                    return
                if parsed.path == "/":
                    if not self._check_auth():
                        self.send_error(403)
                        return
                    html = HTML_PATH.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("Content-Length", str(len(html)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(html)
                    return

                if not self._check_auth():
                    self._send_json({"error": "forbidden"}, 403)
                    return

                if parsed.path == "/api/version":
                    self._send_json(outer.updates.version())
                    return

                if parsed.path == "/api/update/status":
                    self._send_json(dict(outer.updates.status(), previous=restart_result()))
                    return

                if parsed.path == "/api/history":
                    try:
                        items, size, policy = history_snapshot()
                        result = history_query(items, size, policy, parse_qs(parsed.query, keep_blank_values=True))
                    except ValueError as exc:
                        self._send_json({"error": "invalid_query", "field": str(exc)}, 400)
                    except OSError:
                        self._send_json({"error": "history_unavailable"}, 500)
                    else:
                        self._send_json(result)
                    return

                if parsed.path == "/api/state":
                    cfg = load_config()
                    ui = load_ui_settings()
                    try:
                        items, _, policy = history_snapshot()
                    except OSError:
                        self._send_json({"error": "history_unavailable"}, 500)
                        return
                    today = datetime.date.today().isoformat()
                    local_status = outer.local_asr.get_status(cfg["local_asr_model"])
                    if not local_status.get("supported", True):
                        cfg["preferred_mode"] = "live"
                        cfg["local_fallback_enabled"] = False
                    failed_audio = outer.get_failed_audio() if outer.get_failed_audio else None
                    self._send_json(
                        {
                            "ui": ui,
                            "hotkey": cfg["hotkey"],
                            "copy_last_hotkey": cfg.get("copy_last_hotkey", ""),
                            "enable_sound": cfg["enable_sound"],
                            "enter_to_confirm": cfg["enter_to_confirm"],
                            "restore_clipboard": cfg["restore_clipboard"],
                            "preferred_mode": cfg["preferred_mode"],
                            "api_key": cfg["api_key"],
                            "has_key": bool(cfg["api_key"]),
                            "autostart": is_autostart_enabled(),
                            "today_count": sum(item["date"] == today for item in items),
                            "history": items[:20],
                            "history_total": len(items),
                            "retention": policy,
                            "quota": outer.get_quota(),
                            "local_fallback_enabled": cfg["local_fallback_enabled"],
                            "local_asr": local_status,
                            "failed_audio": failed_audio,
                        }
                    )
                    return

                if parsed.path == "/api/local_status":
                    cfg = load_config()
                    self._send_json(outer.local_asr.get_status(cfg["local_asr_model"]))
                    return

                self._send_json({"error": "not_found"}, 404)

            def do_POST(self):
                if not self._valid_host() or not self._check_auth():
                    self._send_json({"error": "forbidden"}, 403)
                    return

                parsed = urlparse(self.path)
                if parsed.path in {"/api/update/check", "/api/update/apply"}:
                    if not self._valid_json_post():
                        self._send_json({"error": "forbidden"}, 403)
                        return
                    starting = (outer.updates.check_async() if parsed.path.endswith("/check")
                                else outer.updates.apply_async())
                    self._send_json({"ok": starting}, 202 if starting else 409)
                    return

                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                except ValueError:
                    length = -1
                if not 0 <= length <= 65536:
                    self._send_json({"error": "invalid_body"}, 400)
                    return
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                    if not isinstance(body, dict):
                        raise ValueError
                except (UnicodeError, ValueError):
                    self._send_json({"error": "invalid_body"}, 400)
                    return

                if parsed.path == "/api/preview":
                    ui = body.get("ui") or load_ui_settings()
                    exp = body.get("expanded", None)
                    outer.on_desktop_preview(ui, exp)
                    self._send_json({"ok": True})
                    return

                if parsed.path == "/api/hide_preview":
                    outer.on_hide_desktop_preview()
                    self._send_json({"ok": True})
                    return

                if parsed.path in {"/api/save", "/api/settings", "/api/history/retention"}:
                    retention_only = parsed.path == "/api/history/retention"
                    ui = body.get("ui", {}) if not retention_only else {}
                    if not isinstance(ui, dict):
                        if ui is None and parsed.path == "/api/save":
                            ui = {}
                        else:
                            self._send_json({"error": "invalid_body"}, 400)
                            return
                    patch = {}
                    try:
                        for key in DEFAULT_RETENTION:
                            if key in ui and key in body and (type(ui[key]) != type(body[key]) or ui[key] != body[key]):
                                raise ValueError(key)
                            if key in body or key in ui:
                                patch[key] = body[key] if key in body else ui[key]
                        if patch or retention_only:
                            if not self._valid_json_post():
                                self._send_json({"error": "forbidden"}, 403)
                                return
                            if not patch:
                                raise ValueError("retention")
                            retention_values(patch)
                    except ValueError as exc:
                        self._send_json({"ok": False, "error": "invalid_retention", "field": str(exc)}, 400)
                        return

                    # The alias accepts partial settings. Keep the deployed /api/save
                    # behavior for legacy full-form requests.
                    legacy = parsed.path == "/api/save" and not patch
                    new_hotkey = str(body.get("hotkey", "")).strip()
                    if new_hotkey and not retention_only:
                        ok, hk_res = outer.on_update_hotkey(new_hotkey)
                        if not ok:
                            self._send_json({"ok": False, "error": hk_res}, 400)
                            return
                        save_hotkey(hk_res)

                    if "copy_last_hotkey" in body and not retention_only:
                        new_copy_hk = str(body.get("copy_last_hotkey") or "").strip()
                        if outer.on_update_copy_last_hotkey is not None:
                            ok_c, hk_c_res = outer.on_update_copy_last_hotkey(new_copy_hk)
                            if not ok_c:
                                self._send_json({"ok": False, "error": hk_c_res}, 400)
                                return
                            save_copy_last_hotkey(hk_c_res)
                        else:
                            save_copy_last_hotkey(new_copy_hk)

                    try:
                        if not retention_only:
                            for key, saver, default in (
                                ("enable_sound", save_enable_sound, False),
                                ("enter_to_confirm", save_enter_to_confirm, True),
                                ("restore_clipboard", save_restore_clipboard, True),
                            ):
                                if legacy or key in body:
                                    saver(bool(body.get(key, default)))
                            if legacy or {"preferred_mode", "local_fallback_enabled", "local_asr_model"} & body.keys():
                                cfg = load_config() if not legacy else {}
                                local_supported = outer.local_asr.is_supported()
                                if legacy or "preferred_mode" in body:
                                    mode = str(body.get("preferred_mode", "live"))
                                    save_preferred_mode("live" if not local_supported and mode == "local" else mode)
                                if legacy or {"local_fallback_enabled", "local_asr_model"} & body.keys():
                                    save_local_fallback(
                                        local_supported and bool(body.get("local_fallback_enabled", cfg.get("local_fallback_enabled", False))),
                                        str(body.get("local_asr_model", cfg.get("local_asr_model", "base"))),
                                    )
                            key_val = str(body.get("api_key", "")).strip()
                            if key_val:
                                save_api_key(key_val)
                            if "autostart" in body:
                                autostart = bool(body["autostart"])
                                if autostart != is_autostart_enabled():
                                    set_autostart(autostart)
                    except (OSError, subprocess.SubprocessError):
                        self._send_json({"ok": False, "error": "settings_write_failed"}, 500)
                        return
                    try:
                        saved_ui, stats = save_ui_settings(ui, patch or None)
                    except (ValueError, TypeError, OverflowError):
                        self._send_json({"ok": False, "error": "invalid_settings"}, 400)
                        return
                    except OSError:
                        error = "retention_write_failed" if patch else "settings_write_failed"
                        self._send_json({"ok": False, "error": error}, 500)
                        return
                    result = {"ok": True}
                    if stats is not None:
                        result.update(stats)
                    if not retention_only:
                        outer.on_hide_desktop_preview()
                        outer.on_apply(saved_ui)
                        latest_cfg = load_config()
                        result["hotkey"] = latest_cfg["hotkey"]
                        result["copy_last_hotkey"] = latest_cfg.get("copy_last_hotkey", "")
                    self._send_json(result)
                    return

                if parsed.path == "/api/copy":
                    txt = str(body.get("text", ""))
                    if txt:
                        pyperclip.copy(txt)
                    self._send_json({"ok": True})
                    return

                if parsed.path == "/api/copy_last":
                    try:
                        items, _, _ = history_snapshot()
                    except OSError:
                        self._send_json({"ok": False, "error": "history_unavailable"}, 500)
                        return
                    if not items:
                        self._send_json({"ok": False, "error": "no_history"}, 404)
                        return
                    txt = items[0].get("text", "")
                    if txt:
                        pyperclip.copy(txt)
                    self._send_json({"ok": True, "chars": len(txt)})
                    return

                if parsed.path == "/api/retry_failed":
                    if not self._valid_json_post():
                        self._send_json({"error": "forbidden"}, 403)
                        return
                    if outer.on_retry_failed is None:
                        self._send_json({"ok": False, "message": "当前模式不支持重试"}, 409)
                        return
                    ok, msg = outer.on_retry_failed()
                    self._send_json({"ok": ok, "message": msg}, 202 if ok else 409)
                    return

                if parsed.path == "/api/local_download":
                    m = str(body.get("model", "base")).strip().lower()
                    if not outer.local_asr.is_supported():
                        self._send_json({"ok": False, "message": outer.local_asr.get_status().get("message", "")}, 409)
                        return
                    save_local_fallback(True, m)
                    ok, msg = outer.local_asr.start_download_async(m)
                    self._send_json({"ok": ok, "message": msg})
                    return

                if parsed.path == "/api/action":
                    act = body.get("action")
                    if act == "reset_cooldown":
                        outer.on_reset_cooldown()
                    elif act == "open_env":
                        os.startfile(str(ENV_PATH))
                    elif act == "open_log":
                        os.startfile(str(LOG_PATH))
                    self._send_json({"ok": True})
                    return

                self._send_json({"error": "not_found"}, 404)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._port = self._server.server_address[1]
        t = threading.Thread(target=self._server.serve_forever, daemon=True)
        t.start()
        logger.info("Web settings server listening on 127.0.0.1:%d", self._port)

    def verify_startup(self):
        conn = HTTPConnection("127.0.0.1", self._port, timeout=2)
        try:
            headers = {"X-Auth-Token": self.token}
            conn.request("GET", "/", headers=headers)
            response = conn.getresponse()
            if response.status != 200 or not response.read():
                return False
            conn.request("GET", "/api/version")
            response = conn.getresponse()
            if response.status != 403:
                return False
            response.read()
            conn.request("GET", "/api/version", headers=headers)
            response = conn.getresponse()
            return response.status == 200 and json.loads(response.read())["version"] == self.updates.version()["version"]
        except (OSError, ValueError):
            return False
        finally:
            conn.close()

    def verify_history_startup(self):
        """Check the running server without logging credentials or history text."""
        conn = HTTPConnection("127.0.0.1", self._port, timeout=3)
        try:
            for path, (_, mime) in PUBLIC_ASSETS.items():
                conn.request("GET", path)
                response = conn.getresponse()
                if response.status != 200 or response.getheader("Content-Type") != mime or not response.read():
                    return None
            headers = {"X-Auth-Token": self.token}
            conn.request("GET", "/api/history?limit=1", headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                return None
            history = json.loads(response.read())
            conn.request("GET", "/api/state", headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                return None
            state = json.loads(response.read())
            if (not {"items", "total", "filtered_total", "file_size_bytes", "dates", "retention"} <= history.keys()
                    or state["history_total"] != history["total"] or state["retention"] != history["retention"]
                    or len(history["items"]) != min(1, history["total"])
                    or sum(group["count"] for group in history["dates"]) != history["filtered_total"]
                    or any(not {"id", "timestamp", "date", "minute", "time", "text", "model", "elapsed", "chars"}
                           <= item.keys() for item in history["items"])):
                return None
            return history["total"]
        except (OSError, KeyError, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def _compute_centered_rect(self) -> tuple[int, int, int, int]:
        user32 = ctypes.windll.user32
        rect = wintypes.RECT()
        # SPI_GETWORKAREA (0x0030) gives exact primary screen work area excluding taskbar
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            left, top = rect.left, rect.top
            sw, sh = rect.right - rect.left, rect.bottom - rect.top
        else:
            left, top = 0, 0
            sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        # 25% larger than 880x710 -> 1100x888, safely clamped inside work area
        w = min(1100, max(880, sw - 60))
        h = min(888, max(700, sh - 40))
        x = left + max(0, (sw - w) // 2)
        y = top + max(0, (sh - h) // 2)
        return x, y, w, h

    def _clear_cached_window_placement(self) -> None:
        """Clears Edge/Chrome cached window_placement in our isolated app profile so it opens centered."""
        pref_path = WEB_PROFILE_DIR / "Default" / "Preferences"
        if not pref_path.exists():
            return
        try:
            data = json.loads(pref_path.read_text(encoding="utf-8"))
            changed = False
            for k in ("browser", "window_placement"):
                if isinstance(data.get(k), dict) and "window_placement" in data[k]:
                    data[k].pop("window_placement", None)
                    changed = True
            if "browser" in data and isinstance(data["browser"], dict):
                if "app_window_placement" in data["browser"]:
                    data["browser"].pop("app_window_placement", None)
                    changed = True
            if changed:
                pref_path.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass

    def _center_window_async(self, x: int, y: int, w: int, h: int) -> None:
        """Finds the Settings Center window by substring title via EnumWindows and centers it reliably."""
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _find_settings_hwnd() -> Optional[int]:
            found: list[int] = []

            def _cb(hwnd, lparam):
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if "Gemini 语音输入" in buf.value and "设置中心" in buf.value:
                    found.append(hwnd)
                    return False
                return True

            user32.EnumWindows(WNDENUMPROC(_cb), 0)
            return found[0] if found else None

        def _worker():
            deadline = time.monotonic() + 6.0
            while time.monotonic() < deadline:
                hwnd = _find_settings_hwnd()
                if hwnd:
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    user32.MoveWindow(hwnd, x, y, w, h, True)
                    user32.SetForegroundWindow(hwnd)
                    # Re-apply once 250ms later in case Edge finishes restoring cached bounds
                    time.sleep(0.25)
                    user32.MoveWindow(hwnd, x, y, w, h, True)
                    return
                time.sleep(0.08)

        threading.Thread(target=_worker, daemon=True).start()

    def open_window(self, tab: str = "appearance") -> None:
        if not self._port:
            self.start()
        url = f"http://127.0.0.1:{self._port}/?token={self.token}&tab={tab}"
        WEB_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        self._clear_cached_window_placement()
        x, y, w, h = self._compute_centered_rect()
        for exe in BROWSER_CANDIDATES:
            if os.path.exists(exe):
                try:
                    subprocess.Popen(
                        [
                            exe,
                            f"--app={url}",
                            f"--window-size={w},{h}",
                            f"--window-position={x},{y}",
                            f"--user-data-dir={WEB_PROFILE_DIR}",
                            "--no-first-run",
                            "--no-default-browser-check",
                        ],
                        creationflags=0x00000008,  # DETACHED_PROCESS
                    )
                    self._center_window_async(x, y, w, h)
                    return
                except Exception as e:
                    logger.warning("Failed to open app window (%s)", type(e).__name__)
        webbrowser.open(url)

    def stop(self) -> None:
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
