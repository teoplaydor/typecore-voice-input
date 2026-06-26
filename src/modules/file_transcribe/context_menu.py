"""Register/unregister the Windows context-menu entry for audio/video files.

Uses HKCU (no admin rights required, per-user installation). Each registered
extension gets a verb `TypeCore.Transcribe` under SystemFileAssociations.

Because TypeCore is portable, the command path embeds the *current* exe path
at registration time. Re-registering after a move is one tray click away —
and the module does this automatically on every startup when the toggle is on.
"""
from __future__ import annotations

import sys
from pathlib import Path

from core.logger import get_logger


log = get_logger(__name__)


_VERB = "TypeCore.Transcribe"
_DEFAULT_LABEL = "Распознать речь (TypeCore)"


def _winreg():
    if sys.platform != "win32":
        return None
    import winreg
    return winreg


def _verb_path(ext: str) -> str:
    ext = ext if ext.startswith(".") else f".{ext}"
    return rf"Software\Classes\SystemFileAssociations\{ext}\shell\{_VERB}"


def is_supported() -> bool:
    return sys.platform == "win32"


def register(extensions: list[str], exe_path: Path, label: str = _DEFAULT_LABEL) -> int:
    """Register the verb under each extension. Returns count of successes."""
    wr = _winreg()
    if wr is None:
        return 0
    exe_str = str(Path(exe_path).resolve())
    # %1 is the file path Windows passes from the shell.
    cmd = f'"{exe_str}" "%1"'
    icon = f'"{exe_str}",0'
    ok = 0
    for ext in extensions:
        try:
            key_path = _verb_path(ext)
            with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, key_path, 0, wr.KEY_SET_VALUE) as k:
                wr.SetValue(k, "", wr.REG_SZ, label)
                wr.SetValueEx(k, "Icon", 0, wr.REG_SZ, icon)
                # Optional: place at top of legacy menu
                wr.SetValueEx(k, "Position", 0, wr.REG_SZ, "Top")
            with wr.CreateKeyEx(
                wr.HKEY_CURRENT_USER, key_path + r"\command", 0, wr.KEY_SET_VALUE
            ) as k:
                wr.SetValue(k, "", wr.REG_SZ, cmd)
            ok += 1
        except Exception as e:
            log.exception("Register %s failed: %s", ext, e)
    log.info("Context menu: registered %d/%d extensions → %s", ok, len(extensions), exe_str)
    return ok


def unregister(extensions: list[str]) -> int:
    wr = _winreg()
    if wr is None:
        return 0
    ok = 0
    for ext in extensions:
        try:
            key_path = _verb_path(ext)
            try:
                wr.DeleteKey(wr.HKEY_CURRENT_USER, key_path + r"\command")
            except FileNotFoundError:
                pass
            try:
                wr.DeleteKey(wr.HKEY_CURRENT_USER, key_path)
            except FileNotFoundError:
                pass
            ok += 1
        except Exception as e:
            log.exception("Unregister %s failed: %s", ext, e)
    log.info("Context menu: unregistered %d/%d extensions", ok, len(extensions))
    return ok


def is_registered(ext: str, exe_path: Path | None = None) -> bool:
    """True iff the verb exists for ext (and optionally points to exe_path)."""
    wr = _winreg()
    if wr is None:
        return False
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, _verb_path(ext) + r"\command") as k:
            cmd, _ = wr.QueryValueEx(k, "")
    except FileNotFoundError:
        return False
    except Exception:
        return False
    if exe_path is None:
        return True
    return str(Path(exe_path).resolve()).lower() in (cmd or "").lower()
