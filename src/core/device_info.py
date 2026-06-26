"""Detect GPU model name for display in the overlay/tray.

Pure stdlib; never raises. Falls back to a generic label if no detection
method works on the current machine.
"""
from __future__ import annotations

import os
import subprocess
import sys

from core.logger import get_logger


log = get_logger(__name__)


_CACHE: dict[str, str] = {}


def _try_nvidia_smi() -> str | None:
    try:
        startupinfo = None
        creationflags = 0
        if sys.platform == "win32":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            creationflags = 0x08000000  # CREATE_NO_WINDOW
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            stderr=subprocess.DEVNULL,
            timeout=2.5,
            startupinfo=startupinfo,
            creationflags=creationflags,
            text=True,
        )
        name = out.strip().splitlines()[0].strip()
        return name or None
    except Exception:
        return None


def gpu_name() -> str | None:
    if "gpu" in _CACHE:
        return _CACHE["gpu"] or None
    name = _try_nvidia_smi()
    _CACHE["gpu"] = name or ""
    if name:
        log.info("Detected GPU: %s", name)
    return name


def cpu_label() -> str:
    cores = os.cpu_count() or 0
    return f"CPU · {cores} ядер" if cores else "CPU"


def describe(device: str, compute_type: str) -> str:
    if device == "cuda":
        name = gpu_name()
        if name:
            return f"GPU · {name} · {compute_type}"
        return f"GPU · CUDA · {compute_type}"
    if device == "cpu":
        return f"{cpu_label()} · {compute_type}"
    return f"{device} · {compute_type}"
