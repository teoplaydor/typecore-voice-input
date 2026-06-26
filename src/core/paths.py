"""Path helpers that work both from source and inside a PyInstaller bundle."""
from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def app_dir() -> Path:
    """Directory where the user-facing files live (config, logs, models).

    - When frozen: directory containing the .exe (portable behavior).
    - When run from source: the project root (parent of src/).
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resource_dir() -> Path:
    """Directory containing bundled read-only resources (icons, default model).

    PyInstaller extracts data files into sys._MEIPASS at runtime.
    """
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
    return Path(__file__).resolve().parents[2]


def config_path() -> Path:
    return app_dir() / "typecore.json"
