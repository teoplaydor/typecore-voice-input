"""Contract that every TypeCore module implements."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from core.app import App


@dataclass
class MenuItem:
    """One entry in the tray menu.

    label    — visible text
    action   — callable invoked on click (no args); None for a submenu parent
    checked  — optional callable returning bool; when present, pystray renders
               the item as a checkbox and queries this each time the menu opens
    submenu  — optional list of child MenuItems; when present, this entry opens
               a nested menu instead of triggering `action`
    radio    — render the checked state as a radio button (for mutually-exclusive
               choices like model selection)
    """
    label: str
    action: Callable[[], None] | None = None
    checked: Callable[[], bool] | None = None
    submenu: "list[MenuItem] | None" = None
    radio: bool = False


class BaseModule:
    """Base class for pluggable modules.

    Subclasses override `name` and the lifecycle methods. The tray can render
    additional entries by overriding `get_menu_items`.
    """

    name: str = "unnamed"
    description: str = ""

    def __init__(self, app: "App") -> None:
        self.app = app

    @property
    def config(self) -> dict[str, Any]:
        return self.app.config.section(self.name)

    def start(self) -> None:
        """Called once after construction. Do background work setup here."""

    def stop(self) -> None:
        """Called once on shutdown. Release resources, join threads."""

    def get_menu_items(self) -> list[MenuItem]:
        """Optional extra entries for the tray menu."""
        return []

    def get_status(self) -> str:
        """Short single-line status string for tray tooltip."""
        return ""
