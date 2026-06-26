"""Recording-signal module.

Presses a configurable key/chord once when voice recording STARTS and once when
it ENDS. The classic use case is Discord: bind this to Discord's mute toggle
(default Ctrl+Shift+M) so your dictation into TypeCore isn't broadcast to a
voice channel — muted while you speak to TypeCore, unmuted when you're done.

Configured from the tray submenu "Клавиша при записи ▸": Off, a few presets, or
"задать свою клавишу…" which captures the next key combo you press.
"""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from core import keysend
from core.base_module import BaseModule, MenuItem
from core.logger import get_logger

if TYPE_CHECKING:
    from core.app import App


log = get_logger(__name__)


_PRESETS: list[tuple[str, str]] = [
    ("ctrl+shift+m", "Ctrl+Shift+M · Discord: микрофон"),
    ("ctrl+shift+d", "Ctrl+Shift+D · Discord: звук"),
    ("f13", "F13"),
    ("f14", "F14"),
    ("f15", "F15"),
]
_PRESET_SPECS = {spec for spec, _ in _PRESETS}


class RecordSignalModule(BaseModule):
    name = "record_signal"
    description = "Press a key on record start/stop (e.g. Discord mute)"

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        self._capturing = False

    def start(self) -> None:
        self.app.add_recording_listener(self._on_recording)

    # ---- recording hook ---------------------------------------------------

    def _on_recording(self, _active: bool) -> None:
        # Fire the same chord on BOTH start and stop (press once, press again).
        if not self._active():
            return
        spec = self._key()
        if spec:
            keysend.send_chord(spec)

    # ---- config helpers ---------------------------------------------------

    def _active(self) -> bool:
        # "active" (not "enabled") — see config.py note about the module-load gate.
        return bool(self.app.config.get(self.name, "active", default=False))

    def _key(self) -> str:
        return str(self.app.config.get(self.name, "key", default="") or "")

    # ---- tray menu --------------------------------------------------------

    def get_menu_items(self) -> list[MenuItem]:
        active = self._active()
        key = self._key()
        children: list[MenuItem] = [
            MenuItem("Выкл", action=self._set_off,
                     checked=lambda: not self._active(), radio=True),
        ]
        for spec, label in _PRESETS:
            children.append(MenuItem(
                label,
                action=(lambda s=spec: self._set_key(s)),
                checked=(lambda s=spec: self._active() and self._key() == s),
                radio=True,
            ))
        if active and key and key not in _PRESET_SPECS:
            children.append(MenuItem(
                f"Своя: {keysend.pretty(key)}",
                action=None, checked=lambda: True, radio=True,
            ))
        children.append(MenuItem("Задать свою клавишу…", action=self._open_capture))
        return [MenuItem("Клавиша при записи  ▸", submenu=children)]

    # ---- actions ----------------------------------------------------------

    def _set_off(self) -> None:
        self.app.config.set(self.name, "active", value=False)
        self.app.tray.refresh_menu()
        self.app.notify("TypeCore", "Клавиша при записи: выкл")

    def _set_key(self, spec: str) -> None:
        self.app.config.set(self.name, "key", value=spec)
        self.app.config.set(self.name, "active", value=True)
        self.app.tray.refresh_menu()
        self.app.notify("TypeCore", f"Клавиша при записи: {keysend.pretty(spec)}")

    def _open_capture(self) -> None:
        if self._capturing:
            return
        self._capturing = True
        threading.Thread(target=self._capture_thread, name="key-capture", daemon=True).start()

    def _capture_thread(self) -> None:
        try:
            spec = _capture_key()
        except Exception as e:
            log.exception("key capture failed: %s", e)
            spec = None
        finally:
            self._capturing = False
        if spec and keysend.is_valid(spec):
            self._set_key(spec)
        elif spec is not None:
            self.app.notify("TypeCore", "Не удалось распознать клавишу")


# --- key capture dialog (tkinter, own thread) -------------------------------

_IGNORE_KEYSYMS = {
    "Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
    "Super_L", "Super_R", "Meta_L", "Meta_R", "Caps_Lock", "Num_Lock",
    "Win_L", "Win_R",
}
_KEYSYM_ALIASES = {
    "prior": "pageup", "next": "pagedown", "return": "enter",
    "scroll_lock": "scroll_lock",
}


def _normalize_keysym(keysym: str) -> str | None:
    k = keysym.lower()
    k = _KEYSYM_ALIASES.get(k, k)
    return k


def _capture_key() -> str | None:
    """Open a small focused window and capture one key/chord. Returns spec or None."""
    import tkinter as tk

    result: dict[str, str | None] = {"spec": None}
    root = tk.Tk()
    root.title("TypeCore")
    root.attributes("-topmost", True)
    root.configure(bg="#101216")
    w, h = 420, 120
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")
    tk.Label(root, text="Нажмите клавишу или комбинацию\nдля сигнала записи",
             bg="#101216", fg="#e8eaed", font=("Segoe UI", 12)).pack(pady=(20, 6))
    tk.Label(root, text="Esc — отмена", bg="#101216", fg="#8a8f9a",
             font=("Segoe UI", 9)).pack()

    def on_key(event: "tk.Event") -> None:  # noqa: F821
        keysym = event.keysym
        if keysym == "Escape":
            root.destroy()
            return
        if keysym in _IGNORE_KEYSYMS:
            return  # wait for the real key
        name = _normalize_keysym(keysym)
        if not name or not keysend.is_valid(name):
            root.bell()
            return
        mods = []
        st = event.state
        if st & 0x0004:
            mods.append("ctrl")
        if st & 0x0001:
            mods.append("shift")
        if st & 0x20000:
            mods.append("alt")
        spec = "+".join(mods + [name])
        result["spec"] = spec if keysend.is_valid(spec) else name
        root.destroy()

    root.bind("<KeyPress>", on_key)
    root.after(100, lambda: (root.lift(), root.focus_force()))
    # Auto-cancel after 15s so it never hangs.
    root.after(15000, root.destroy)
    root.mainloop()
    return result["spec"]


def get_module() -> type[BaseModule]:
    return RecordSignalModule
