"""TypeCore entry point.

Two roles, dispatched by argv:

  TypeCore.exe                     — start the tray (single instance).
  TypeCore.exe <file> [<file>...]  — deliver files to the running tray; if no
                                     tray is running, start one and enqueue.
"""
from __future__ import annotations

import sys
from pathlib import Path


def _ensure_src_on_path() -> None:
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))


def _single_instance_or_exit() -> object:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    CreateMutexW = kernel32.CreateMutexW
    CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    CreateMutexW.restype = wintypes.HANDLE

    ERROR_ALREADY_EXISTS = 183
    handle = CreateMutexW(None, False, "Local\\TypeCore.SingleInstance.Mutex")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        sys.exit(0)
    return handle


def _collect_file_args() -> list[Path]:
    out: list[Path] = []
    for raw in sys.argv[1:]:
        if not raw or raw.startswith("--"):
            continue
        p = Path(raw)
        if p.is_file():
            out.append(p.resolve())
    return out


def main() -> None:
    _ensure_src_on_path()

    if "--selftest" in sys.argv:
        from core.selftest import run_selftest

        sys.exit(run_selftest())

    files = _collect_file_args()

    # Try to hand off to an already-running tray before fighting for the mutex.
    if files:
        from core.ipc import send_to_running_instance

        msg = {"action": "transcribe_file", "paths": [str(f) for f in files]}
        reply = send_to_running_instance(msg, timeout=2.0)
        if reply is not None and reply.get("ok"):
            sys.exit(0)
        # Otherwise: no running instance answered — fall through and become one.

    _mutex = _single_instance_or_exit()  # noqa: F841 — held for process lifetime

    from core.app import App

    app = App()
    if files:
        app.set_initial_files(files)
    app.run()


if __name__ == "__main__":
    main()
