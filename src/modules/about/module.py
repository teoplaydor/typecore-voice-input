"""About / Licenses tray submenu.

Surfaces the version and opens the bundled THIRD-PARTY-NOTICES.txt and EULA.txt
(required for redistributing the third-party MIT/Apache/LGPL components).
"""
from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from core.base_module import BaseModule, MenuItem
from core.logger import get_logger
from core.paths import app_dir, resource_dir
from core.version import __version__

if TYPE_CHECKING:
    from core.app import App


log = get_logger(__name__)


class AboutModule(BaseModule):
    name = "about"
    description = "About / third-party licenses"

    def get_menu_items(self) -> list[MenuItem]:
        return [MenuItem("О программе  ▸", submenu=[
            MenuItem(f"TypeCore {__version__}", action=None),
            MenuItem("Лицензии сторонних компонентов",
                     lambda: self._open("THIRD-PARTY-NOTICES.txt")),
            MenuItem("Лицензионное соглашение (EULA)",
                     lambda: self._open("EULA.txt")),
        ])]

    def _open(self, name: str) -> None:
        for base in (app_dir(), resource_dir()):
            p = base / name
            if p.exists():
                try:
                    if sys.platform == "win32":
                        os.startfile(str(p))  # noqa: S606
                    else:
                        import subprocess
                        subprocess.Popen(["xdg-open", str(p)])
                except Exception as e:
                    log.exception("open %s failed: %s", name, e)
                    self.app.notify("TypeCore", f"Не удалось открыть {name}")
                return
        self.app.notify("TypeCore", f"Файл {name} не найден")


def get_module() -> type[BaseModule]:
    return AboutModule
