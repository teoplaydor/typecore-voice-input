"""Inject text into the currently focused window via clipboard + Ctrl+V.

Uses Win32 SendInput with virtual-key codes (not character codes) so paste
works regardless of the user's active keyboard layout — on a Russian layout,
the 'v' character lives on a different physical key, so synthesising the
literal character via pynput would send Ctrl+М instead of Ctrl+V.

We also force-release Ctrl/Alt/Shift before sending the paste, in case the
user is still holding modifiers from the activation hotkey.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import pyperclip

from core.logger import get_logger


log = get_logger(__name__)


# --- Win32 SendInput plumbing ---------------------------------------------

_PUL = ctypes.POINTER(ctypes.c_ulong)


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _PUL),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _PUL),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_short),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_RETURN = 0x0D
VK_V = 0x56


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
_user32.SendInput.restype = wintypes.UINT
_user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
_user32.GetAsyncKeyState.restype = ctypes.c_short


def _send_vk(vk: int, key_up: bool = False) -> None:
    extra = ctypes.c_ulong(0)
    ki = _KEYBDINPUT(
        wVk=vk,
        wScan=0,
        dwFlags=(_KEYEVENTF_KEYUP if key_up else 0),
        time=0,
        dwExtraInfo=ctypes.pointer(extra),
    )
    inp = _INPUT(type=_INPUT_KEYBOARD)
    inp.ki = ki
    sent = _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
    if sent != 1:
        err = ctypes.get_last_error()
        log.warning("SendInput failed for vk=0x%X up=%s err=%d", vk, key_up, err)


def _is_held(vk: int) -> bool:
    # High bit of GetAsyncKeyState == key currently down
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


def _release_modifiers_if_held() -> list[int]:
    """Send key-up for any modifier still physically held; return the list."""
    released: list[int] = []
    for vk in (VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN):
        if _is_held(vk):
            _send_vk(vk, key_up=True)
            released.append(vk)
    if released:
        log.info("Released held modifiers: %s", [hex(v) for v in released])
        time.sleep(0.02)
    return released


def _send_ctrl_v() -> None:
    _send_vk(VK_CONTROL, key_up=False)
    time.sleep(0.005)
    _send_vk(VK_V, key_up=False)
    time.sleep(0.005)
    _send_vk(VK_V, key_up=True)
    time.sleep(0.005)
    _send_vk(VK_CONTROL, key_up=True)


class Injector:
    def __init__(self, restore_delay_sec: float = 0.25) -> None:
        self._restore_delay = restore_delay_sec

    def inject(self, text: str, press_enter: bool = False) -> bool:
        if not text:
            log.info("inject() called with empty text — skipping")
            return False

        preview = text if len(text) < 80 else text[:77] + "..."
        log.info("Injecting %d chars (auto_enter=%s): %r", len(text), press_enter, preview)

        prev_clip: str | None
        try:
            prev_clip = pyperclip.paste()
        except Exception:
            prev_clip = None

        try:
            pyperclip.copy(text)
        except Exception as e:
            log.exception("Clipboard set failed: %s", e)
            return False

        # Sanity: read back to confirm clipboard actually holds our text
        try:
            readback = pyperclip.paste()
            if readback != text:
                log.warning(
                    "Clipboard readback mismatch (wrote %d chars, read %d)",
                    len(text), len(readback or ""),
                )
        except Exception:
            pass

        _release_modifiers_if_held()
        time.sleep(0.05)  # let target app see the new clipboard

        try:
            _send_ctrl_v()
        except Exception as e:
            log.exception("SendInput Ctrl+V failed: %s", e)
            return False

        if press_enter:
            # Tiny delay so the target app commits the paste before Enter.
            time.sleep(0.06)
            try:
                _send_vk(VK_RETURN, key_up=False)
                time.sleep(0.005)
                _send_vk(VK_RETURN, key_up=True)
            except Exception as e:
                log.exception("SendInput Enter failed: %s", e)

        if prev_clip is not None:
            time.sleep(self._restore_delay)
            try:
                pyperclip.copy(prev_clip)
            except Exception:
                pass

        log.info("Paste sequence dispatched")
        return True
