"""Discovers and instantiates modules from src/modules/<name>/module.py.

Each module package must expose `get_module()` returning a BaseModule subclass.
"""
from __future__ import annotations

import importlib
import pkgutil
from typing import TYPE_CHECKING

from core.base_module import BaseModule
from core.logger import get_logger

if TYPE_CHECKING:
    from core.app import App


log = get_logger(__name__)


def discover_and_load(app: "App") -> list[BaseModule]:
    import modules as modules_pkg

    instances: list[BaseModule] = []
    for info in pkgutil.iter_modules(modules_pkg.__path__):
        if not info.ispkg:
            continue
        full_name = f"modules.{info.name}.module"
        try:
            mod = importlib.import_module(full_name)
        except Exception as e:
            log.exception("Failed to import module package %s: %s", info.name, e)
            continue

        factory = getattr(mod, "get_module", None)
        if factory is None:
            log.warning("Module %s has no get_module() factory, skipping", info.name)
            continue

        try:
            cls = factory()
            instance = cls(app)
        except Exception as e:
            log.exception("Failed to instantiate module %s: %s", info.name, e)
            continue

        enabled = app.config.get(instance.name, "enabled", default=True)
        if not enabled:
            log.info("Module %s disabled in config, skipping", instance.name)
            continue

        instances.append(instance)
        log.info("Loaded module: %s", instance.name)

    return instances
