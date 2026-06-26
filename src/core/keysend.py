"""Send a configurable key / chord via Win32 SendInput.

Used to fire a "recording signal" key (e.g. Discord push-to-talk / mute toggle)
once when recording starts and once when it ends. Sends virtual-key codes, so
it is independent of the active keyboard layout.

Key spec format: "+"-separated, modifiers first, main key last, e.g.
    "f13"  |  "ctrl+shift+m"  |  "alt+f4"  |  "scroll_lock"
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from core.logger import get_logger

log = get_logger(__name__)


# --- VK table ---------------------------------------------------------------

_MODIFIERS = {
    "ctrl": 0x11, "control": 0x11,
    "shift": 0x10,
    "alt": 0x12, "menu": 0x12,
    "win": 0x5B, "super": 0x5B, "cmd": 0x5B,
}

_KEYS: dict[str, int] = {
    "space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
    "esc": 0x1B, "escape": 0x1B, "backspace": 0x08,
    "pause": 0x13, "scroll_lock": 0x91, "scrolllock": 0x91,
    "caps_lock": 0x14, "num_lock": 0x90,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "apps": 0x5D, "menu_key": 0x5D,
}
# F1..F24 -> 0x70..0x87
for _i in range(1, 25):
    _KEYS[f"f{_i}"] = 0x70 + (_i - 1)
# a..z -> 0x41.. ; 0..9 -> 0x30..
for _c in range(ord("a"), ord("z") + 1):
    _KEYS[chr(_c)] = _c - 32
for _d in range(0, 10):
    _KEYS[str(_d)] = 0x30 + _d


# --- SendInput plumbing -----------------------------------------------------

_PUL = ctypes.POINTER(ctypes.c_ulong)


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _PUL),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002

try:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
    _user32.SendInput.restype = wintypes.UINT
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = ctypes.c_short
except Exception:  # non-Windows / no user32
    _user32 = None


_ALL_MODIFIER_VKS = (0x10, 0x11, 0x12, 0x5B, 0x5C)  # Shift, Ctrl, Alt, LWin, RWin


def _release_held_modifiers() -> None:
    """Key-up any physically held modifier.

    The record-signal chord typically fires while the user still holds the
    Ctrl+Alt activation hotkey — without this, "ctrl+shift+m" would reach the
    target app as Ctrl+Alt+Shift+M and not match its binding.
    """
    if _user32 is None:
        return
    released = []
    for vk in _ALL_MODIFIER_VKS:
        if _user32.GetAsyncKeyState(vk) & 0x8000:
            _send_vk(vk, key_up=True)
            released.append(hex(vk))
    if released:
        log.debug("keysend: released held modifiers %s", released)
        time.sleep(0.02)


def _send_vk(vk: int, key_up: bool = False) -> None:
    if _user32 is None:
        return
    extra = ctypes.c_ulong(0)
    ki = _KEYBDINPUT(wVk=vk, wScan=0,
                     dwFlags=(_KEYEVENTF_KEYUP if key_up else 0),
                     time=0, dwExtraInfo=ctypes.pointer(extra))
    inp = _INPUT(type=_INPUT_KEYBOARD)
    inp.ki = ki
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


# --- public API -------------------------------------------------------------

def parse_spec(spec: str) -> tuple[list[int], int] | None:
    """Return (modifier_vks, main_vk) or None if the spec is invalid."""
    if not spec:
        return None
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        return None
    *mods, main = parts
    mod_vks = []
    for m in mods:
        if m not in _MODIFIERS:
            return None
        mod_vks.append(_MODIFIERS[m])
    main_vk = _KEYS.get(main) or _MODIFIERS.get(main)
    if main_vk is None:
        return None
    return mod_vks, main_vk


def is_valid(spec: str) -> bool:
    return parse_spec(spec) is not None


def pretty(spec: str) -> str:
    """Human-readable label, e.g. 'ctrl+shift+m' -> 'Ctrl+Shift+M'."""
    return "+".join(p.strip().capitalize() for p in spec.split("+") if p.strip())


def send_chord(spec: str, release_held: bool = True) -> bool:
    """Press the chord (modifiers down, key down/up, modifiers up). Returns ok.

    With release_held (default), physically held modifiers are released first so
    the chord arrives clean even mid-hotkey.
    """
    parsed = parse_spec(spec)
    if parsed is None:
        log.warning("keysend: invalid spec %r", spec)
        return False
    mod_vks, main_vk = parsed
    try:
        if release_held:
            _release_held_modifiers()
        for vk in mod_vks:
            _send_vk(vk, key_up=False)
            time.sleep(0.005)
        _send_vk(main_vk, key_up=False)
        time.sleep(0.01)
        _send_vk(main_vk, key_up=True)
        time.sleep(0.005)
        for vk in reversed(mod_vks):
            _send_vk(vk, key_up=True)
        log.info("keysend: sent %s", spec)
        return True
    except Exception as e:
        log.exception("keysend failed for %r: %s", spec, e)
        return False
