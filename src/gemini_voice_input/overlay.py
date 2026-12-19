import ctypes
from ctypes import wintypes
import math
import os
import time
import tkinter as tk
from typing import Callable, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import save_overlay_position

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
SW_SHOWNOACTIVATE = 4
SW_HIDE = 0
HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0

NO_LINE_START_PUNCT = set("，。！？、；：）》】”’,.!?;:)]}")


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(BITMAPINFO),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND,
    wintypes.HDC,
    ctypes.POINTER(POINT),
    ctypes.POINTER(SIZE),
    wintypes.HDC,
    ctypes.POINTER(POINT),
    wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION),
    wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL


THEME_PALETTES = {
    "A": {
        "bg": (255, 255, 255, 255),
        "border": (226, 232, 240, 255),
        "divider": (241, 245, 249, 255),
        "shadow": (15, 23, 42, 20),
        "text": (24, 24, 27, 255),
        "muted": (113, 113, 122, 255),
        "wave": (39, 39, 42, 255),
        "hover_bg": (241, 245, 249, 255),
        "ok_bg": (24, 24, 27, 255),
        "ok_hover": (52, 52, 58, 255),
        "ok_fg": (255, 255, 255, 255),
        "red_dot": False,
    },
    "B": {
        "bg": (20, 20, 25, 246),
        "border": (255, 255, 255, 38),
        "divider": (255, 255, 255, 24),
        "shadow": (0, 0, 0, 62),
        "text": (250, 250, 250, 255),
        "muted": (161, 161, 170, 255),
        "wave": (52, 211, 153, 255),
        "hover_bg": (255, 255, 255, 24),
        "ok_bg": (16, 185, 129, 255),
        "ok_hover": (5, 150, 105, 255),
        "ok_fg": (255, 255, 255, 255),
        "red_dot": False,
    },
    "C": {
        "bg": (255, 255, 255, 255),
        "border": (212, 212, 216, 255),
        "divider": (228, 228, 231, 255),
        "shadow": (15, 23, 42, 18),
        "text": (24, 24, 27, 255),
        "muted": (113, 113, 122, 255),
        "wave": (63, 63, 70, 255),
        "hover_bg": (241, 245, 249, 255),
        "ok_bg": (24, 24, 27, 255),
        "ok_hover": (52, 52, 58, 255),
        "ok_fg": (255, 255, 255, 255),
        "red_dot": True,
    },
    "D": {
        "bg": (245, 249, 255, 255),
        "border": (191, 219, 254, 255),
        "divider": (219, 234, 254, 255),
        "shadow": (37, 99, 235, 20),
        "text": (15, 23, 42, 255),
        "muted": (100, 116, 139, 255),
        "wave": (37, 99, 235, 255),
        "hover_bg": (219, 234, 254, 255),
        "ok_bg": (37, 99, 235, 255),
        "ok_hover": (29, 78, 216, 255),
        "ok_fg": (255, 255, 255, 255),
        "red_dot": False,
    },
}


def _load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont:
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for name in candidates:
        path = os.path.join(win_fonts, name)
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


class FloatingVoiceOverlay:
    """Customizable, anti-aliased floating voice capsule with smooth waveform and full-text expand."""

    MARGIN = 18
    SCALE = 2

    def __init__(
        self,
        root: tk.Tk,
        ui_settings: dict,
        on_cancel: Callable[[], None],
        on_confirm: Callable[[], None],
        on_dismiss_processing: Optional[Callable[[], None]] = None,
        on_open_history: Optional[Callable[[], None]] = None,
        on_copy_notice: Optional[Callable[[str], None]] = None,
        on_retry_failed: Optional[Callable[[], None]] = None,
    ):
        self.root = root
        self.on_cancel = on_cancel
        self.on_confirm = on_confirm
        self.on_dismiss_processing = on_dismiss_processing
        self.on_open_history = on_open_history
        self.on_copy_notice = on_copy_notice
        self.on_retry_failed = on_retry_failed
        self.settings = dict(ui_settings)

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)

        self._visible = False
        self._mode = "hidden"  # hidden | recording | processing | preview | notice | retry
        self._expanded = bool(self.settings.get("default_expanded", False))
        self._manual_collapsed = False
        self._dynamic_ph: Optional[int] = None
        self._last_dims: Optional[tuple[int, int, int, int]] = None
        self._measure_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        self._start_time = 0.0
        self._processing_start_time = 0.0
        self._processing_status = ""
        self._live_text = ""
        self._final_text = ""
        self._interim_text = ""
        self._level = 0.0
        self._smooth_level = 0.06
        self._wave_history = [0.06] * 8
        self._hwnd: Optional[int] = None

        # Anti-loss notice / retry recovery banner state
        self._notice_title = ""
        self._notice_subtitle = ""
        self._notice_text = ""
        self._notice_kind = "saved"  # saved | copied | retry
        self._notice_duration = 8.0
        self._notice_remaining = 0.0
        self._notice_last_tick = 0.0
        self._notice_copied_until = 0.0
        self._pointer_inside = False

        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        # Restore user's dragged spot if saved; otherwise place cleanly above chat input boxes
        saved_cx = self.settings.get("anchor_cx")
        saved_bottom = self.settings.get("anchor_bottom")
        self._anchor_cx = int(saved_cx) if saved_cx is not None else sw // 2
        self._anchor_bottom = int(saved_bottom) if saved_bottom is not None else (sh - 195)
        self._pos_x = 0
        self._pos_y = 0

        self._drag_start_x = 0
        self._drag_start_y = 0
        self._dragging = False
        self._hover_btn: Optional[str] = None
        self._btn_rects: dict[str, tuple[int, int, int, int]] = {}

        self._bg_cache: dict[tuple, Image.Image] = {}
        self._rebuild_fonts_and_geometry()

        self.win.bind("<ButtonPress-1>", self._on_mouse_down)
        self.win.bind("<Double-Button-1>", self._on_mouse_double_click)
        self.win.bind("<B1-Motion>", self._on_mouse_drag)
        self.win.bind("<ButtonRelease-1>", self._on_mouse_up)
        self.win.bind("<Motion>", self._on_mouse_move)
        self.win.bind("<Leave>", self._on_mouse_leave)

        self.win.update_idletasks()
        self._apply_layered_noactivate_style()
        self.root.after(40, self._tick)

    def _effective_layout(self) -> tuple[bool, int, int, list[str]]:
        """Returns (is_multiline, pill_w, pill_h, wrapped_lines).
        When auto_grow is enabled, dynamically grows from 1 line -> 2 lines -> 3 lines...
        up to expanded_height based on actual live text width.
        """
        base_w = int(self.settings.get("width", 360))
        base_h = int(self.settings.get("height", 38))
        exp_h = int(self.settings.get("expanded_height", 180))
        fs = int(self.settings.get("font_size", 12))
        S = self.SCALE
        line_h_l = fs + 8

        # Anti-loss completion / retry card layout
        if self._mode in ("notice", "retry"):
            pw = max(base_w, 468)
            body_src = self._notice_text if (self._mode == "notice" and self._notice_text) else self._notice_subtitle
            lines = self._wrap_text_lines(self._measure_draw, body_src, (pw - 32) * S) if body_src else []
            shown_lines = min(2, max(1, len(lines))) if body_src else 0
            header_h = 38
            footer_h = 38
            body_h = (shown_lines * (max(11, fs) + 6) + 12) if shown_lines else 8
            ph = header_h + body_h + footer_h
            return True, pw, ph, lines

        # Case 1: Explicitly expanded
        if self._expanded:
            pw = max(base_w, 440)
            ph = max(exp_h, base_h + 64)
            lines = self._wrap_text_lines(self._measure_draw, self._live_text, (pw - 32) * S)
            return True, pw, ph, lines

        # Case 2: Auto-grow mode (grows dynamically when text exceeds 1 line)
        if self.settings.get("auto_grow", True) and not self._manual_collapsed and self._live_text:
            # Check if text fits on single-line pill header
            single_text_w = max(60, base_w - 178) * S
            clean_one = " ".join(self._live_text.splitlines()).strip()
            if self._measure_draw.textlength(clean_one, font=self._font_text) > single_text_w:
                pw = max(base_w, 440)
                lines = self._wrap_text_lines(self._measure_draw, self._live_text, (pw - 32) * S)
                needed_lines = max(1, len(lines))
                raw_h = base_h + 22 + needed_lines * line_h_l
                ph = min(max(exp_h, base_h + 44), raw_h)
                return True, pw, ph, lines

        # Case 3: Compact single-line pill (widen gently during long processing so reassurance copy never clips)
        if self._mode == "processing" and (
            self._processing_status
            or (self._processing_start_time > 0 and (time.monotonic() - self._processing_start_time) >= 3.0)
        ):
            return False, max(base_w, 440), base_h, []

        return False, base_w, base_h, []

    def _current_dims(self) -> tuple[int, int, int, int]:
        _, pw, ph, _ = self._effective_layout()
        return pw, ph, pw + self.MARGIN * 2, ph + self.MARGIN * 2

    def _rebuild_fonts_and_geometry(self) -> None:
        S = self.SCALE
        fs = int(self.settings.get("font_size", 12))
        # Always use CJK-complete Microsoft YaHei so Chinese glyphs NEVER render as tofu boxes
        self._font_text = _load_font(["msyh.ttc", "msyh.ttf", "simhei.ttf"], fs * S)
        self._font_bold = _load_font(["msyhbd.ttc", "msyhbd.ttf", "msyh.ttc", "simhei.ttf"], fs * S)
        self._font_sub = _load_font(["msyh.ttc", "msyh.ttf", "simhei.ttf"], max(10, fs - 1) * S)
        self._font_btn = _load_font(["msyhbd.ttc", "msyh.ttc", "simhei.ttf"], max(10, fs - 1) * S)
        self._font_timer = _load_font(["segoeui.ttf", "msyh.ttc"], max(10, fs - 1) * S)
        self._bg_cache.clear()
        self._sync_window_geometry()

    def _sync_window_geometry(self) -> None:
        pw, ph, ww, wh = self._current_dims()
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        x = max(0, min(sw - ww, self._anchor_cx - ww // 2))
        y = max(0, min(sh - wh, self._anchor_bottom - wh))
        self._pos_x = x
        self._pos_y = y
        self.win.geometry(f"{ww}x{wh}+{x}+{y}")

    def _get_bg(self, pw: int, ph: int, is_multi: bool) -> Image.Image:
        theme = self.settings.get("theme", "A")
        key = (theme, pw, ph, is_multi)
        if key in self._bg_cache:
            return self._bg_cache[key]

        pal = THEME_PALETTES.get(theme, THEME_PALETTES["A"])
        S = self.SCALE
        M = self.MARGIN * S
        W = (pw + self.MARGIN * 2) * S
        H = (ph + self.MARGIN * 2) * S
        r = (ph * S) // 2 if not is_multi else 18 * S

        # Soft, wide ambient shadow without sharp offset band (eliminates double bottom border)
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            [M + 2 * S, M + 2 * S, W - M - 2 * S, H - M + 1 * S],
            radius=r,
            fill=pal["shadow"],
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=7 * S))

        pill = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(pill).rounded_rectangle(
            [M, M, W - M, H - M],
            radius=r,
            fill=pal["bg"],
            outline=pal["border"],
            width=S,
        )
        comp = Image.alpha_composite(shadow, pill)
        self._bg_cache[key] = comp
        return comp

    def _apply_layered_noactivate_style(self) -> None:
        try:
            self._hwnd = user32.GetParent(self.win.winfo_id())
            if not self._hwnd:
                self._hwnd = self.win.winfo_id()
            ex = user32.GetWindowLongW(self._hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                self._hwnd,
                GWL_EXSTYLE,
                ex | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
            )
        except Exception:
            pass

    def _hit_test(self, x: int, y: int) -> Optional[str]:
        for name, (x1, y1, x2, y2) in self._btn_rects.items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return name
        return None

    def _on_mouse_move(self, event) -> None:
        self._pointer_inside = True
        self._hover_btn = self._hit_test(event.x, event.y)

    def _on_mouse_leave(self, event) -> None:
        self._pointer_inside = False
        self._hover_btn = None

    def _on_mouse_down(self, event) -> None:
        hit = self._hit_test(event.x, event.y)
        if self._mode in ("notice", "retry"):
            if hit == "notice_close":
                self.hide()
                return
            if hit == "notice_copy":
                if self.on_copy_notice:
                    self.on_copy_notice(self._notice_text)
                self._notice_copied_until = time.monotonic() + 1.8
                self._notice_remaining = max(self._notice_remaining, 2.5)
                self._render_and_blit()
                return
            if hit == "notice_history":
                self.hide()
                if self.on_open_history:
                    self.on_open_history()
                return
            if hit == "notice_retry":
                self.hide()
                if self.on_retry_failed:
                    self.on_retry_failed()
                return
            self._dragging = True
            self._drag_start_x = event.x
            self._drag_start_y = event.y
            return

        if hit == "cancel":
            if self._mode == "preview":
                self.hide()
            elif self._mode == "processing":
                if self.on_dismiss_processing:
                    self.on_dismiss_processing()
                else:
                    self.hide()
            else:
                self.on_cancel()
            return
        if hit == "confirm":
            if self._mode == "preview":
                self.hide()
            elif self._mode == "recording":
                self.on_confirm()
            return
        if hit == "expand":
            is_multi, _, _, _ = self._effective_layout()
            if is_multi:
                self._expanded = False
                self._manual_collapsed = True
            else:
                self._expanded = True
                self._manual_collapsed = False
            self._sync_window_geometry()
            self._render_and_blit()
            return
        self._dragging = True
        self._drag_start_x = event.x
        self._drag_start_y = event.y

    def _on_mouse_double_click(self, event) -> None:
        if self._mode in ("notice", "retry"):
            return
        if self._hit_test(event.x, event.y) is None:
            is_multi, _, _, _ = self._effective_layout()
            if is_multi:
                self._expanded = False
                self._manual_collapsed = True
            else:
                self._expanded = True
                self._manual_collapsed = False
            self._sync_window_geometry()
            self._render_and_blit()

    def _on_mouse_drag(self, event) -> None:
        if not self._dragging:
            return
        dx = event.x - self._drag_start_x
        dy = event.y - self._drag_start_y
        self._anchor_cx += dx
        self._anchor_bottom += dy
        self._sync_window_geometry()
        self._render_and_blit()

    def _on_mouse_up(self, event) -> None:
        if self._dragging:
            self._dragging = False
            try:
                save_overlay_position(self._anchor_cx, self._anchor_bottom)
            except Exception:
                pass

    # --- Thread-safe public API ---
    def apply_settings(self, new_settings: dict) -> None:
        def _do():
            self.settings = dict(new_settings)
            self._expanded = bool(self.settings.get("default_expanded", False))
            self._rebuild_fonts_and_geometry()
            if self._visible:
                self._render_and_blit()

        self.root.after(0, _do)

    def show_preview(self, preview_settings: dict, force_expanded: Optional[bool] = None) -> None:
        def _do():
            self.settings = dict(preview_settings)
            if force_expanded is not None:
                self._expanded = bool(force_expanded)
            else:
                self._expanded = bool(self.settings.get("default_expanded", False))
            self._mode = "preview"
            self._start_time = time.monotonic() - 8.0
            self._live_text = (
                "这是一段实时语音转写预览文字，点击右侧展开按钮可以查看完整多行内容，"
                "双击文本框也可以随时收起成紧凑胶囊。"
            )
            self._level = 0.55
            self._wave_history = [0.22, 0.45, 0.78, 0.92, 0.58, 0.85, 0.36, 0.25]
            self._rebuild_fonts_and_geometry()
            self._show_window_noactivate()

        self.root.after(0, _do)

    def hide_preview_if_active(self) -> None:
        def _do():
            if self._mode == "preview":
                self._mode = "hidden"
                self._visible = False
                self._hide_window()

        self.root.after(0, _do)

    def show_recording(self) -> None:
        def _do():
            self._mode = "recording"
            self._expanded = bool(self.settings.get("default_expanded", False))
            self._manual_collapsed = False
            self._start_time = time.monotonic()
            self._processing_start_time = 0.0
            self._processing_status = ""
            self._live_text = ""
            self._final_text = ""
            self._interim_text = ""
            self._level = 0.0
            self._smooth_level = 0.06
            self._wave_history = [0.06] * 8
            self._sync_window_geometry()
            self._show_window_noactivate()

        self.root.after(0, _do)

    def show_processing(self, current_text: str = "", status: str = "") -> None:
        def _do():
            self._mode = "processing"
            self._processing_start_time = time.monotonic()
            self._processing_status = status
            if current_text:
                self._live_text = current_text
            self._sync_window_geometry()
            self._show_window_noactivate()

        self.root.after(0, _do)

    def set_processing_status(self, status: str) -> None:
        self._processing_status = status or ""

    def show_notice(
        self,
        title: str,
        subtitle: str,
        text: str = "",
        duration: float = 8.0,
        kind: str = "saved",
    ) -> None:
        """Show a non-focus-stealing anti-loss completion notice with Copy & History actions."""
        def _do():
            self._mode = "notice"
            self._notice_title = title
            self._notice_subtitle = subtitle
            self._notice_text = text
            self._notice_kind = kind
            self._notice_duration = max(2.0, float(duration))
            self._notice_remaining = self._notice_duration
            self._notice_last_tick = time.monotonic()
            self._notice_copied_until = 0.0
            self._hover_btn = None
            self._pointer_inside = False
            self._sync_window_geometry()
            self._show_window_noactivate()

        self.root.after(0, _do)

    def show_retry_notice(
        self,
        title: str,
        subtitle: str,
        duration: float = 12.0,
    ) -> None:
        """Show a non-focus-stealing failure recovery banner with one-click Retry."""
        def _do():
            self._mode = "retry"
            self._notice_title = title
            self._notice_subtitle = subtitle
            self._notice_text = ""
            self._notice_kind = "retry"
            self._notice_duration = max(3.0, float(duration))
            self._notice_remaining = self._notice_duration
            self._notice_last_tick = time.monotonic()
            self._notice_copied_until = 0.0
            self._hover_btn = None
            self._pointer_inside = False
            self._sync_window_geometry()
            self._show_window_noactivate()

        self.root.after(0, _do)

    def is_visible(self) -> bool:
        return bool(self._visible)

    def update_live_text(self, final_text: str, interim_text: str = "") -> None:
        self._final_text = final_text
        self._interim_text = interim_text
        self._live_text = (final_text + interim_text).strip()

    def update_audio_level(self, rms_norm: float) -> None:
        self._level = max(0.0, min(1.0, rms_norm))

    def hide(self) -> None:
        self._mode = "hidden"
        self._visible = False
        self._pointer_inside = False
        self.root.after(0, self._hide_window)

    def _show_window_noactivate(self) -> None:
        self._visible = True
        self.win.deiconify()
        self._apply_layered_noactivate_style()
        self._render_and_blit()
        if self._hwnd:
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(
                self._hwnd,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )

    def _hide_window(self) -> None:
        if self._hwnd:
            user32.ShowWindow(self._hwnd, SW_HIDE)
        self.win.withdraw()

    def _fit_text_left(self, draw: ImageDraw.ImageDraw, text: str, max_w: int, font=None) -> str:
        fnt = font or self._font_text
        clean = " ".join(text.splitlines()).strip()
        if not clean:
            return ""
        if draw.textlength(clean, font=fnt) <= max_w:
            return clean
        lo, hi = 1, len(clean)
        best = clean[:1] + "…"
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = clean[:mid] + "…"
            if draw.textlength(cand, font=fnt) <= max_w:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _fit_text_right(self, draw: ImageDraw.ImageDraw, text: str, max_w: int) -> str:
        clean = " ".join(text.splitlines()).strip()
        if not clean:
            return ""
        if draw.textlength(clean, font=self._font_text) <= max_w:
            return clean
        lo, hi = 1, len(clean)
        best = clean[-1:]
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = "…" + clean[-mid:]
            if draw.textlength(cand, font=self._font_text) <= max_w:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _wrap_text_lines(self, draw: ImageDraw.ImageDraw, text: str, max_w: int) -> list[str]:
        """Word-wraps CJK + Latin text without leaving leading punctuation on a new line."""
        clean = " ".join(text.splitlines()).strip()
        if not clean:
            return []
        lines: list[str] = []
        cur = ""
        for ch in clean:
            cand = cur + ch
            if draw.textlength(cand, font=self._font_text) <= max_w:
                cur = cand
            else:
                if ch in NO_LINE_START_PUNCT and len(cur) >= 2:
                    # Pull last char down with the punctuation so punctuation never starts a line
                    lines.append(cur[:-1])
                    cur = cur[-1] + ch
                else:
                    if cur:
                        lines.append(cur)
                    cur = ch
        if cur:
            lines.append(cur)
        return lines

    def _render_notice_frame(
        self, pw: int, ph: int, ww: int, wh: int, wrapped_lines: list[str], pal: dict, now: float
    ) -> Image.Image:
        S = self.SCALE
        M = self.MARGIN * S
        img = self._get_bg(pw, ph, True).copy()
        d = ImageDraw.Draw(img)
        self._btn_rects = {}

        is_retry = self._mode == "retry"
        accent = (245, 158, 11, 255) if is_retry else (16, 185, 129, 255)
        header_h = 38
        footer_h = 38
        cy = M + (header_h * S) // 2
        cy_l = self.MARGIN + header_h // 2

        # Left status badge circle
        badge_x = (self.MARGIN + 20) * S
        badge_r = 7.5 * S
        d.ellipse([badge_x - badge_r, cy - badge_r, badge_x + badge_r, cy + badge_r], fill=accent)
        if is_retry:
            # Exclamation mark inside amber circle
            d.line([(badge_x, cy - 3.6 * S), (badge_x, cy + 0.8 * S)], fill=(255, 255, 255, 255), width=max(2, int(1.8 * S)))
            d.ellipse([badge_x - 1.0 * S, cy + 2.4 * S, badge_x + 1.0 * S, cy + 4.4 * S], fill=(255, 255, 255, 255))
        else:
            # Crisp checkmark inside emerald circle
            d.line(
                [
                    (badge_x - 3.2 * S, cy + 0.1 * S),
                    (badge_x - 0.8 * S, cy + 2.5 * S),
                    (badge_x + 3.4 * S, cy - 2.3 * S),
                ],
                fill=(255, 255, 255, 255),
                width=max(2, int(1.6 * S)),
                joint="curve",
            )

        # Right close X button
        close_x_l = self.MARGIN + pw - 20
        self._btn_rects["notice_close"] = (close_x_l - 13, cy_l - 13, close_x_l + 13, cy_l + 13)
        close_x = close_x_l * S
        if self._hover_btn == "notice_close":
            d.ellipse([close_x - 11 * S, cy - 11 * S, close_x + 11 * S, cy + 11 * S], fill=pal["hover_bg"])
        x_col = pal["text"] if self._hover_btn == "notice_close" else pal["muted"]
        arm = 3.6 * S
        d.line([close_x - arm, cy - arm, close_x + arm, cy + arm], fill=x_col, width=max(2, int(1.6 * S)))
        d.line([close_x + arm, cy - arm, close_x - arm, cy + arm], fill=x_col, width=max(2, int(1.6 * S)))

        # Header title (clamped safely before close X)
        title_left_l = 36
        title_max_w = max(80, (pw - title_left_l - 38)) * S
        title_str = self._fit_text_left(d, self._notice_title, title_max_w, font=self._font_bold)
        d.text(((self.MARGIN + title_left_l) * S, cy), title_str, font=self._font_bold, fill=pal["text"], anchor="lm")

        # Divider below header
        div1_y = M + header_h * S
        d.line([M + 14 * S, div1_y, M + (pw - 14) * S, div1_y], fill=pal["divider"], width=S)

        # Body preview (1-2 clean lines)
        fs = int(self.settings.get("font_size", 12))
        line_h = int((max(11, fs) + 6) * S)
        body_x = M + 16 * S
        body_w = (pw - 32) * S
        body_top = div1_y + 7 * S
        lines = list(wrapped_lines)
        if len(lines) > 2:
            second = lines[1]
            # Fit truncated second line cleanly
            lines = [lines[0], self._fit_text_left(d, second + " " + lines[2], body_w, font=self._font_text)]
        for idx, ln in enumerate(lines[:2]):
            d.text(
                (body_x, body_top + idx * line_h),
                ln,
                font=self._font_text,
                fill=pal["text"] if not is_retry else pal["muted"],
                anchor="lt",
            )

        # Bottom action row
        footer_top = M + (ph - footer_h) * S
        d.line([M + 14 * S, footer_top, M + (pw - 14) * S, footer_top], fill=pal["divider"], width=S)
        fy = footer_top + (footer_h * S) // 2
        fy_l = self.MARGIN + ph - footer_h // 2

        # Right-aligned pill buttons (measured dynamically so zero text clipping)
        btn_h_l = 24
        btn_pad_x = 11
        btn_gap = 7
        right_cursor_l = self.MARGIN + pw - 12

        def _draw_pill_btn(name: str, label: str, primary: bool) -> int:
            nonlocal right_cursor_l
            tw_l = int(math.ceil(d.textlength(label, font=self._font_btn) / S))
            bw_l = max(56, tw_l + btn_pad_x * 2)
            x2_l = right_cursor_l
            x1_l = x2_l - bw_l
            y1_l = fy_l - btn_h_l // 2
            y2_l = fy_l + btn_h_l // 2
            self._btn_rects[name] = (x1_l, y1_l, x2_l, y2_l)
            hovered = self._hover_btn == name
            if primary:
                bg = pal["ok_hover"] if hovered else pal["ok_bg"]
                fg = pal["ok_fg"]
                outline = None
            else:
                bg = pal["hover_bg"] if hovered else pal["bg"]
                fg = pal["text"]
                outline = pal["border"]
            d.rounded_rectangle(
                [x1_l * S, y1_l * S, x2_l * S, y2_l * S],
                radius=(btn_h_l // 2) * S,
                fill=bg,
                outline=outline,
                width=S if outline else 0,
            )
            d.text(((x1_l + bw_l / 2) * S, fy), label, font=self._font_btn, fill=fg, anchor="mm")
            right_cursor_l = x1_l - btn_gap
            return x1_l

        # Draw secondary button first (rightmost), then primary button to its left
        _draw_pill_btn("notice_history", "历史记录", primary=False)
        if is_retry:
            _draw_pill_btn("notice_retry", "重新转写", primary=True)
        elif self._notice_text:
            copied_active = now < self._notice_copied_until
            _draw_pill_btn("notice_copy", "已复制 ✓" if copied_active else "复制", primary=True)

        # Left reassurance hint (clamped safely before buttons)
        hint_left_l = self.MARGIN + 16
        hint_max_w = max(40, (right_cursor_l - hint_left_l - 6)) * S
        if is_retry:
            hint_raw = "右键托盘也可随时重试"
        elif now < self._notice_copied_until:
            hint_raw = "已复制到剪贴板 · 直接 Ctrl+V"
        else:
            hint_raw = self._notice_subtitle or "已存入剪贴板与历史 · 直接 Ctrl+V"
        hint_str = self._fit_text_left(d, hint_raw, hint_max_w, font=self._font_sub)
        hint_col = (16, 185, 129, 255) if (not is_retry and now < self._notice_copied_until) else pal["muted"]
        d.text((hint_left_l * S, fy), hint_str, font=self._font_sub, fill=hint_col, anchor="lm")

        # Subtle countdown progress hairline at bottom of card
        if self._notice_duration > 0 and self._notice_remaining > 0:
            ratio = max(0.0, min(1.0, self._notice_remaining / self._notice_duration))
            bar_x1 = M + 18 * S
            bar_x2 = bar_x1 + int((pw - 36) * S * ratio)
            bar_y = M + (ph - 2) * S
            if bar_x2 > bar_x1:
                d.line([bar_x1, bar_y, bar_x2, bar_y], fill=accent, width=max(2, int(1.6 * S)))

        return img.resize((ww, wh), Image.Resampling.LANCZOS)

    def _render_frame(self) -> Image.Image:
        S = self.SCALE
        M = self.MARGIN * S
        is_multi, pw, ph, wrapped_lines = self._effective_layout()
        ww, wh = pw + self.MARGIN * 2, ph + self.MARGIN * 2
        if self._last_dims != (pw, ph, ww, wh):
            self._last_dims = (pw, ph, ww, wh)
            self._sync_window_geometry()
        theme = self.settings.get("theme", "A")
        pal = THEME_PALETTES.get(theme, THEME_PALETTES["A"])
        now = time.monotonic()

        if self._mode in ("notice", "retry"):
            return self._render_notice_frame(pw, ph, ww, wh, wrapped_lines, pal, now)

        header_h = int(self.settings.get("height", 38))
        cy = M + (header_h * S) // 2

        img = self._get_bg(pw, ph, is_multi).copy()
        d = ImageDraw.Draw(img)
        self._btn_rects = {}

        # 1. Left cancel X button
        cx_l = self.MARGIN + 20
        cy_l = self.MARGIN + header_h // 2
        self._btn_rects["cancel"] = (cx_l - 13, cy_l - 13, cx_l + 13, cy_l + 13)
        cx_x = cx_l * S
        if self._hover_btn == "cancel":
            d.ellipse(
                [cx_x - 11 * S, cy - 11 * S, cx_x + 11 * S, cy + 11 * S],
                fill=pal["hover_bg"],
            )
        x_col = pal["text"] if self._hover_btn == "cancel" else pal["muted"]
        arm = 3.8 * S
        d.line([cx_x - arm, cy - arm, cx_x + arm, cy + arm], fill=x_col, width=max(2, int(1.6 * S)))
        d.line([cx_x + arm, cy - arm, cx_x - arm, cy + arm], fill=x_col, width=max(2, int(1.6 * S)))

        # 2. Waveform dots/bars (smooth eased organic motion)
        wave_start_l = 39
        if pal["red_dot"]:
            dx = (self.MARGIN + wave_start_l) * S
            dr = 3.4 * S
            d.ellipse([dx - dr, cy - dr, dx + dr, cy + dr], fill=(239, 68, 68, 255))
            wave_start_l += 10

        num_bars = 6 if theme == "C" else 8
        bar_gap = 4.2 * S
        bar_w = 2.0 * S
        if self._mode == "recording":
            # Gentle noise floor + exponential smoothing for fluid animation
            target = self._level if self._level > 0.04 else 0.05
            self._smooth_level = self._smooth_level * 0.45 + target * 0.55
            self._wave_history.pop(0)
            self._wave_history.append(self._smooth_level)
            for i in range(num_bars):
                lv = self._wave_history[-num_bars + i]
                bx = (self.MARGIN + wave_start_l) * S + i * bar_gap
                bh = max(2.2 * S, min(13.0 * S, 2.2 * S + lv * 14.5 * S))
                d.rounded_rectangle(
                    [bx - bar_w / 2, cy - bh / 2, bx + bar_w / 2, cy + bh / 2],
                    radius=bar_w / 2,
                    fill=pal["wave"],
                )
        elif self._mode == "preview":
            phase = now * 3.5
            for i in range(num_bars):
                lv = 0.25 + 0.55 * (0.5 + 0.5 * math.sin(phase + i * 0.7))
                bx = (self.MARGIN + wave_start_l) * S + i * bar_gap
                bh = max(2.2 * S, lv * 13.0 * S)
                d.rounded_rectangle(
                    [bx - bar_w / 2, cy - bh / 2, bx + bar_w / 2, cy + bh / 2],
                    radius=bar_w / 2,
                    fill=pal["wave"],
                )
        else:
            phase = now * 6.5
            for i in range(num_bars):
                bx = (self.MARGIN + wave_start_l) * S + i * bar_gap
                bh = (2.4 + 3.0 * (0.5 + 0.5 * math.sin(phase - i * 0.55))) * S
                d.rounded_rectangle(
                    [bx - bar_w / 2, cy - bh / 2, bx + bar_w / 2, cy + bh / 2],
                    radius=bar_w / 2,
                    fill=(245, 158, 11, 255),
                )

        # 3. Right controls: Expand chevron + Timer + Confirm Check circle
        ok_r_l = min(12, max(9, header_h // 2 - 6))
        ok_x_l = self.MARGIN + pw - ok_r_l - 8
        self._btn_rects["confirm"] = (
            ok_x_l - ok_r_l - 2,
            cy_l - ok_r_l - 2,
            ok_x_l + ok_r_l + 2,
            cy_l + ok_r_l + 2,
        )
        ok_x = ok_x_l * S
        ok_r = ok_r_l * S
        if self._mode in ("recording", "preview"):
            ok_bg = pal["ok_hover"] if self._hover_btn == "confirm" else pal["ok_bg"]
        else:
            ok_bg = (161, 161, 170, 255)
        d.ellipse([ok_x - ok_r, cy - ok_r, ok_x + ok_r, cy + ok_r], fill=ok_bg)
        ck = ok_r_l / 12.0
        d.line(
            [
                (ok_x - 4.0 * ck * S, cy + 0.2 * ck * S),
                (ok_x - 1.0 * ck * S, cy + 3.2 * ck * S),
                (ok_x + 4.4 * ck * S, cy - 2.9 * ck * S),
            ],
            fill=pal["ok_fg"],
            width=max(2, int(1.8 * S)),
            joint="curve",
        )

        # Timer
        proc_elapsed = (
            max(0.0, now - self._processing_start_time)
            if self._mode == "processing" and self._processing_start_time > 0
            else 0.0
        )
        if self._mode == "processing" and proc_elapsed >= 3.0:
            timer_str = f"{int(proc_elapsed)}s"
        else:
            elapsed = max(0, int(now - self._start_time))
            mins, secs = divmod(elapsed, 60)
            timer_str = f"{mins}:{secs:02d}"
        timer_right_l = ok_x_l - ok_r_l - 8
        d.text(
            (timer_right_l * S, cy),
            timer_str,
            font=self._font_timer,
            fill=(217, 119, 6, 255) if (self._mode == "processing" and proc_elapsed >= 3.0) else pal["muted"],
            anchor="rm",
        )

        # Expand / Collapse chevron
        exp_x_l = timer_right_l - 42
        self._btn_rects["expand"] = (exp_x_l - 12, cy_l - 12, exp_x_l + 12, cy_l + 12)
        exp_x = exp_x_l * S
        if self._hover_btn == "expand":
            d.ellipse(
                [exp_x - 10 * S, cy - 10 * S, exp_x + 10 * S, cy + 10 * S],
                fill=pal["hover_bg"],
            )
        ch_col = pal["text"] if self._hover_btn == "expand" else pal["muted"]
        if not is_multi:
            d.line(
                [(exp_x - 4.0 * S, cy - 1.6 * S), (exp_x, cy + 2.4 * S), (exp_x + 4.0 * S, cy - 1.6 * S)],
                fill=ch_col,
                width=max(2, int(1.6 * S)),
                joint="curve",
            )
        else:
            d.line(
                [(exp_x - 4.0 * S, cy + 2.0 * S), (exp_x, cy - 2.0 * S), (exp_x + 4.0 * S, cy + 2.0 * S)],
                fill=ch_col,
                width=max(2, int(1.6 * S)),
                joint="curve",
            )

        # 4. Text area (using CJK-complete _font_text / _font_sub — ZERO tofu boxes)
        text_left_l = wave_start_l + int(num_bars * 4.2) + 8
        long_proc = self._mode == "processing" and (proc_elapsed >= 3.0 or bool(self._processing_status))
        if not is_multi:
            text_max_w = max(40, (exp_x_l - 14 - text_left_l)) * S
            if self._mode in ("recording", "preview"):
                if self._live_text:
                    shown = self._fit_text_right(d, self._live_text, text_max_w)
                    t_col = pal["text"]
                else:
                    shown = "正在聆听..."
                    t_col = pal["muted"]
            else:
                if long_proc:
                    base_status = (self._processing_status or "正在整理长语音").rstrip("…. ")
                    status_line = f"{base_status} · 切窗不丢字"
                    shown = self._fit_text_left(d, status_line, text_max_w)
                    t_col = (217, 119, 6, 255)
                elif self._live_text:
                    shown = self._fit_text_right(d, self._live_text, text_max_w)
                    t_col = pal["muted"]
                else:
                    shown = "正在整理上屏..."
                    t_col = (217, 119, 6, 255)
            d.text(
                ((self.MARGIN + text_left_l) * S, cy),
                shown,
                font=self._font_text,
                fill=t_col,
                anchor="lm",
            )
        else:
            hdr_max_w = max(60, (exp_x_l - 14 - text_left_l)) * S
            if self._mode in ("recording", "preview"):
                hdr_label = "实时转写全文"
                hdr_col = pal["muted"]
            elif long_proc:
                base_status = (self._processing_status or "正在整理长语音").rstrip("…. ")
                hdr_label = self._fit_text_left(
                    d, f"{base_status} · 切窗口也不丢字", hdr_max_w, font=self._font_sub
                )
                hdr_col = (217, 119, 6, 255)
            else:
                hdr_label = "正在整理上屏..."
                hdr_col = pal["muted"]
            d.text(
                ((self.MARGIN + text_left_l) * S, cy),
                hdr_label,
                font=self._font_sub,
                fill=hdr_col,
                anchor="lm",
            )
            div_y = M + header_h * S
            d.line([M + 14 * S, div_y, M + (pw - 14) * S, div_y], fill=pal["divider"], width=S)

            body_x = M + 16 * S
            body_w = (pw - 32) * S
            body_top = div_y + 10 * S
            body_bottom = M + (ph - 12) * S
            fs = int(self.settings.get("font_size", 12))
            line_h = int((fs + 8) * S)
            max_lines = max(1, (body_bottom - body_top) // line_h)

            if self._live_text:
                lines = wrapped_lines if wrapped_lines else self._wrap_text_lines(d, self._live_text, body_w)
                if len(lines) > max_lines:
                    lines = lines[-max_lines:]
                    lines[0] = "…" + lines[0][1:] if len(lines[0]) > 1 else lines[0]
                for idx, ln in enumerate(lines):
                    d.text(
                        (body_x, body_top + idx * line_h),
                        ln,
                        font=self._font_text,
                        fill=pal["text"],
                        anchor="lt",
                    )
            else:
                d.text(
                    (body_x, body_top),
                    "正在聆听，说话后这里将实时显示完整文字…",
                    font=self._font_text,
                    fill=pal["muted"],
                    anchor="lt",
                )

        return img.resize((ww, wh), Image.Resampling.LANCZOS)

    def _blit_rgba(self, pil_img: Image.Image) -> None:
        if not self._hwnd:
            return
        w, h = pil_img.size
        arr = np.array(pil_img, dtype=np.uint8)
        alpha = arr[:, :, 3:4].astype(np.uint16)
        rgb_premul = ((arr[:, :, :3].astype(np.uint16) * alpha + 127) // 255).astype(np.uint8)
        bgra = np.empty((h, w, 4), dtype=np.uint8)
        bgra[:, :, 0] = rgb_premul[:, :, 2]
        bgra[:, :, 1] = rgb_premul[:, :, 1]
        bgra[:, :, 2] = rgb_premul[:, :, 0]
        bgra[:, :, 3] = arr[:, :, 3]

        hdc_screen = user32.GetDC(None)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        bits_ptr = ctypes.c_void_p()
        hbitmap = gdi32.CreateDIBSection(
            hdc_mem, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0
        )
        old_obj = gdi32.SelectObject(hdc_mem, hbitmap)
        ctypes.memmove(bits_ptr, bgra.ctypes.data, bgra.nbytes)

        pt_dst = POINT(self._pos_x, self._pos_y)
        pt_src = POINT(0, 0)
        sz = SIZE(w, h)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)

        user32.UpdateLayeredWindow(
            self._hwnd,
            hdc_screen,
            ctypes.byref(pt_dst),
            ctypes.byref(sz),
            hdc_mem,
            ctypes.byref(pt_src),
            0,
            ctypes.byref(blend),
            ULW_ALPHA,
        )

        gdi32.SelectObject(hdc_mem, old_obj)
        gdi32.DeleteObject(hbitmap)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)

    def _render_and_blit(self) -> None:
        try:
            frame = self._render_frame()
            self._blit_rgba(frame)
        except Exception:
            pass

    def _tick(self) -> None:
        if self._visible:
            if self._mode in ("notice", "retry"):
                now = time.monotonic()
                dt = max(0.0, now - self._notice_last_tick) if self._notice_last_tick else 0.04
                self._notice_last_tick = now
                if not self._pointer_inside and not self._dragging:
                    self._notice_remaining -= dt
                if self._notice_remaining <= 0:
                    self._mode = "hidden"
                    self._visible = False
                    self._pointer_inside = False
                    self._hide_window()
                    self.root.after(40, self._tick)
                    return
            self._render_and_blit()
        self.root.after(40, self._tick)
