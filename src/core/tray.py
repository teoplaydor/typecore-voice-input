"""System tray icon driver around pystray with thread-safe icon swapping."""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Callable

import pystray
from PIL import Image, ImageDraw

from core.base_module import MenuItem
from core.logger import get_logger
from core.paths import resource_dir

if TYPE_CHECKING:
    from core.app import App


log = get_logger(__name__)


def _load_icon(color: str = "idle") -> Image.Image:
    """Load icon from assets/, falling back to a procedural circle.

    The fallback keeps the app working even if the asset file is missing.
    """
    asset = resource_dir() / "assets" / f"icon_{color}.png"
    if asset.exists():
        try:
            return Image.open(asset).convert("RGBA")
        except Exception:
            pass

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    fill = {
        "idle": (60, 130, 220, 255),
        "active": (220, 60, 60, 255),
        "busy": (220, 180, 60, 255),
    }.get(color, (128, 128, 128, 255))
    draw.ellipse((6, 6, size - 6, size - 6), fill=fill)
    draw.ellipse((22, 18, 42, 38), fill=(255, 255, 255, 220))
    draw.rectangle((26, 36, 38, 52), fill=(255, 255, 255, 220))
    return img


class Tray:
    """Owns the pystray.Icon instance and the menu rebuild loop."""

    def __init__(self, app: "App") -> None:
        self.app = app
        self._icon: pystray.Icon | None = None
        self._extra_items: list[MenuItem] = []
        self._status_fn: Callable[[], str] | None = None
        self._state: str = "idle"

    def set_extra_items(self, items: list[MenuItem]) -> None:
        self._extra_items = items

    def set_status_provider(self, fn: Callable[[], str]) -> None:
        self._status_fn = fn

    def set_state(self, state: str) -> None:
        """state in {idle, active, busy}. Updates icon color."""
        self._state = state
        if self._icon is not None:
            try:
                self._icon.icon = _load_icon(state)
            except Exception as e:
                log.exception("Failed to swap tray icon: %s", e)

    def notify(self, title: str, message: str) -> None:
        if self._icon is None:
            return
        try:
            self._icon.notify(message, title=title)
        except Exception:
            pass

    def refresh_menu(self) -> None:
        """Force pystray to repaint the menu (used after a checked-state change)."""
        if self._icon is None:
            return
        try:
            self._icon.update_menu()
        except Exception as e:
            log.debug("update_menu failed: %s", e)

    def _build_menu(self) -> pystray.Menu:
        items: list[pystray.MenuItem] = []
        if self._status_fn is not None:
            status = self._status_fn() or "TypeCore"
            items.append(pystray.MenuItem(status, None, enabled=False))
            items.append(pystray.Menu.SEPARATOR)
        for entry in self._extra_items:
            items.append(self._to_pystray_item(entry))
        items.append(pystray.Menu.SEPARATOR)
        items.append(pystray.MenuItem(
            "Quit",
            self._wrap_action("Quit", self.app.shutdown),
        ))
        return pystray.Menu(*items)

    def _to_pystray_item(self, entry) -> pystray.MenuItem:  # noqa: ANN001
        label, action, checked_fn, submenu, radio = self._unpack(entry)
        if submenu is not None:
            children = [self._to_pystray_item(c) for c in submenu]
            return pystray.MenuItem(label, pystray.Menu(*children))
        kwargs = {}
        if checked_fn is not None:
            kwargs["checked"] = self._wrap_checked(checked_fn)
            if radio:
                kwargs["radio"] = True
        if action is None:
            # Non-interactive entry (legend / unavailable item).
            kwargs["enabled"] = False
        return pystray.MenuItem(
            label,
            self._wrap_action(label, action) if action is not None else None,
            **kwargs,
        )

    @staticmethod
    def _wrap_action(label, fn):  # noqa: ANN001
        """Wrap a 0-arg user callback so pystray's (icon, item) call signature
        (and any future changes to it) cannot trigger a TypeError that swallows
        the click silently.
        """
        def _runner(*_args, **_kwargs):
            log.info("Tray click → %s", label)
            try:
                fn()
            except Exception as e:
                log.exception("Tray action %r raised: %s", label, e)
        return _runner

    @staticmethod
    def _wrap_checked(fn):  # noqa: ANN001
        def _checked(*_args, **_kwargs) -> bool:
            try:
                return bool(fn())
            except Exception:
                log.exception("checked callable raised")
                return False
        return _checked

    @staticmethod
    def _unpack(entry):  # noqa: ANN001
        # Accept both MenuItem objects and legacy (label, action) tuples.
        if isinstance(entry, MenuItem):
            return entry.label, entry.action, entry.checked, entry.submenu, entry.radio
        label, action = entry  # type: ignore[misc]
        return label, action, None, None, False

    def run(self) -> None:
        """Blocks on the current thread; call from main thread on Windows."""
        self._icon = pystray.Icon(
            "TypeCore",
            icon=_load_icon(self._state),
            title="TypeCore",
            menu=self._build_menu(),
        )
        log.info("Starting tray loop")
        self._icon.run()

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass


def run_tray_in_thread(tray: Tray) -> threading.Thread:
    t = threading.Thread(target=tray.run, name="tray", daemon=True)
    t.start()
    return t
