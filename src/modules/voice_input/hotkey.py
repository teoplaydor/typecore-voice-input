"""Global activation gestures.

Two ways to start recording:
  1. Ctrl+Alt + double-left-click (the original gesture).
  2. Press-and-hold the left mouse button for ~1 s while stationary (long-press),
     optionally only when a text caret is present (i.e. you're in an input
     field). Releasing or moving the mouse before the threshold cancels it.

Both are detected from pynput's global keyboard/mouse hooks.
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from typing import Callable

from pynput import keyboard, mouse

from core.logger import get_logger


log = get_logger(__name__)


_CTRL_KEYS = {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r}
_ALT_KEYS = {keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr}


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


def has_text_caret() -> bool:
    """True if the focused control has a text caret (≈ an editable field).

    Reliable for native Win32 edits; some Chromium/Electron apps draw their own
    caret and won't report one here.
    """
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return False
        tid = u.GetWindowThreadProcessId(hwnd, None)
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
        if u.GetGUIThreadInfo(tid, ctypes.byref(gti)):
            return bool(gti.hwndCaret)
    except Exception:
        return False
    return False


class HotkeyManager:
    def __init__(
        self,
        on_trigger: Callable[[], None],
        on_hold: Callable[[], None] | None = None,
        double_click_ms: int = 400,
        hold_ms: int = 1000,
        hold_enabled: bool = True,
        hold_require_textfield: bool = True,
        hold_move_tolerance_px: int = 8,
    ) -> None:
        self._on_trigger = on_trigger
        self._on_hold = on_hold
        self._double_click_ms = double_click_ms
        self._hold_ms = hold_ms
        self._hold_enabled = hold_enabled
        self._hold_require_textfield = hold_require_textfield
        self._move_tol = hold_move_tolerance_px

        self._ctrl_held = False
        self._alt_held = False
        self._last_click_t = 0.0

        self._lmb_down = False
        self._press_pos = (0, 0)
        self._hold_timer: threading.Timer | None = None
        self._lock = threading.Lock()

        self._kb: keyboard.Listener | None = None
        self._mouse: mouse.Listener | None = None

    def set_hold_enabled(self, enabled: bool) -> None:
        self._hold_enabled = enabled
        if not enabled:
            self._cancel_hold()

    def set_hold_require_textfield(self, require: bool) -> None:
        self._hold_require_textfield = require

    def start(self) -> None:
        self._kb = keyboard.Listener(on_press=self._on_press, on_release=self._on_release)
        self._mouse = mouse.Listener(on_click=self._on_click, on_move=self._on_move)
        self._kb.start()
        self._mouse.start()
        log.info("Hotkey listener started: Ctrl+Alt+double-click + hold-LMB")

    def stop(self) -> None:
        self._cancel_hold()
        if self._mouse is not None:
            self._mouse.stop()
        if self._kb is not None:
            self._kb.stop()

    def _on_press(self, key: object) -> None:
        if key in _CTRL_KEYS:
            self._ctrl_held = True
        elif key in _ALT_KEYS:
            self._alt_held = True

    def _on_release(self, key: object) -> None:
        if key in _CTRL_KEYS:
            self._ctrl_held = False
        elif key in _ALT_KEYS:
            self._alt_held = False

    # ---- long-press (hold) -------------------------------------------------

    def _cancel_hold(self) -> None:
        with self._lock:
            if self._hold_timer is not None:
                self._hold_timer.cancel()
                self._hold_timer = None

    def _maybe_start_hold(self, x: int, y: int) -> None:
        if not (self._hold_enabled and self._on_hold is not None):
            return
        # A long-press is a no-modifier gesture; Ctrl/Alt are for double-click.
        if self._ctrl_held or self._alt_held:
            return
        self._cancel_hold()
        with self._lock:
            self._press_pos = (x, y)
            self._hold_timer = threading.Timer(self._hold_ms / 1000.0, self._hold_fire)
            self._hold_timer.daemon = True
            self._hold_timer.start()

    def _hold_fire(self) -> None:
        # Fires only if still held (release cancels) and not moved (move cancels).
        if not self._lmb_down or self._ctrl_held or self._alt_held:
            return
        if self._hold_require_textfield and not has_text_caret():
            log.debug("Hold ignored — no text caret (not an input field)")
            return
        log.info("Hold-LMB activation (%.0f ms)", self._hold_ms)
        try:
            self._on_hold()
        except Exception as e:
            log.exception("Hold callback raised: %s", e)

    def _on_move(self, x: int, y: int) -> None:
        if not self._lmb_down:
            return
        px, py = self._press_pos
        if abs(x - px) > self._move_tol or abs(y - py) > self._move_tol:
            self._cancel_hold()  # dragging (e.g. selecting text) — not a long-press

    def _on_click(self, x: int, y: int, button: object, pressed: bool) -> None:
        if button != mouse.Button.left:
            return
        if pressed:
            self._lmb_down = True
            self._maybe_start_hold(x, y)
            # Ctrl+Alt double-click detection (original gesture).
            if self._ctrl_held and self._alt_held:
                now = time.monotonic()
                if self._last_click_t and (now - self._last_click_t) * 1000 <= self._double_click_ms:
                    self._last_click_t = 0.0
                    log.info("Hotkey fired at (%d, %d)", x, y)
                    try:
                        self._on_trigger()
                    except Exception as e:
                        log.exception("Hotkey callback raised: %s", e)
                else:
                    self._last_click_t = now
            else:
                self._last_click_t = 0.0
        else:
            self._lmb_down = False
            self._cancel_hold()
