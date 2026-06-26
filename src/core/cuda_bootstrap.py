"""Add bundled NVIDIA DLLs to the Windows DLL search path.

CTranslate2's CUDA backend looks for cublas/cudnn in the system DLL search path.
The nvidia-* pip wheels install the DLLs into site-packages/nvidia/*/bin/ but
do not register them with the loader. This module discovers those folders and
adds them so CTranslate2 can find them.

Safe to call multiple times. No-op if nvidia DLLs aren't installed (CPU mode).
"""
from __future__ import annotations

import os
import site
import sys
from pathlib import Path

from core.logger import get_logger
from core.paths import is_frozen, resource_dir


log = get_logger(__name__)


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    # PyInstaller bundle: nvidia DLLs are placed alongside the exe / in _MEIPASS
    if is_frozen():
        roots.append(resource_dir())
        roots.append(Path(sys.executable).parent)
    # Source/venv: site-packages/nvidia/<lib>/bin
    for sp in site.getsitepackages():
        roots.append(Path(sp) / "nvidia")
    user_sp = site.getusersitepackages()
    if user_sp:
        roots.append(Path(user_sp) / "nvidia")
    return roots


def add_cuda_dlls_to_path() -> int:
    """Register nvidia DLL bin folders with Windows. Returns # of folders added."""
    if sys.platform != "win32":
        return 0
    added = 0
    seen: set[str] = set()
    for root in _candidate_roots():
        if not root.exists():
            continue
        for bin_dir in root.rglob("bin"):
            if not bin_dir.is_dir():
                continue
            key = str(bin_dir).lower()
            if key in seen:
                continue
            try:
                os.add_dll_directory(str(bin_dir))
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
                seen.add(key)
                added += 1
                log.debug("Added DLL dir: %s", bin_dir)
            except Exception as e:
                log.warning("Failed to add DLL dir %s: %s", bin_dir, e)
    log.info("Registered %d CUDA DLL directory/-ies", added)
    return added
