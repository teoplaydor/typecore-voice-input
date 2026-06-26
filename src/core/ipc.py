"""Named-pipe IPC so a second invocation of TypeCore.exe can hand a file to
the already-running tray instance instead of spinning up a second model.

Uses multiprocessing.connection over a Windows named pipe (or AF_UNIX socket
on POSIX). Authkey ties the pipe to the current process user.

Public API:
  - IpcServer.start(handler)     — run in the tray process
  - IpcServer.stop()
  - send_to_running_instance(msg, timeout=1.0) -> dict | None
        Returns the reply dict, or None if no running instance answered in time.
"""
from __future__ import annotations

import getpass
import os
import sys
import threading
from multiprocessing.connection import Client, Listener
from typing import Any, Callable

from core.logger import get_logger


log = get_logger(__name__)


_AUTHKEY = b"typecore-ipc-v1"


def pipe_address() -> str:
    """Per-user pipe name so cross-user TypeCore installs don't collide."""
    try:
        user = getpass.getuser()
    except Exception:
        user = str(os.getuid()) if hasattr(os, "getuid") else "anon"
    safe = "".join(c if c.isalnum() else "_" for c in user)[:32]
    if sys.platform == "win32":
        return rf"\\.\pipe\typecore-{safe}"
    return f"/tmp/typecore-{safe}.sock"


def _family() -> str:
    return "AF_PIPE" if sys.platform == "win32" else "AF_UNIX"


class IpcServer:
    def __init__(self) -> None:
        self._listener: Listener | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._handler: Callable[[dict], dict] | None = None

    def start(self, handler: Callable[[dict], dict]) -> bool:
        self._handler = handler
        addr = pipe_address()
        try:
            self._listener = Listener(addr, family=_family(), authkey=_AUTHKEY)
        except Exception as e:
            log.warning("IPC listener could not start at %s (%s)", addr, e)
            self._listener = None
            return False
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._accept_loop, name="ipc-server", daemon=True
        )
        self._thread.start()
        log.info("IPC server listening on %s", addr)
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._listener is not None:
            try:
                # Wake up the blocking accept() by dialing ourselves.
                addr = pipe_address()
                with _quiet():
                    c = Client(addr, family=_family(), authkey=_AUTHKEY)
                    c.send({"action": "_shutdown"})
                    c.close()
            except Exception:
                pass
            try:
                self._listener.close()
            except Exception:
                pass
            self._listener = None

    def _accept_loop(self) -> None:
        assert self._listener is not None
        while not self._stop.is_set():
            try:
                conn = self._listener.accept()
            except OSError:
                break
            except Exception as e:
                log.debug("IPC accept failed: %s", e)
                continue
            try:
                msg = conn.recv()
                if isinstance(msg, dict) and msg.get("action") == "_shutdown":
                    conn.close()
                    break
                reply = self._handler(msg) if self._handler else {"ok": False}
                conn.send(reply)
            except Exception as e:
                log.debug("IPC conn handler failed: %s", e)
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        log.info("IPC server stopped")


class _quiet:
    """Suppress stray log noise inside a tight block."""
    def __enter__(self): return self
    def __exit__(self, *a): return False


def send_to_running_instance(message: dict, timeout: float = 1.5) -> dict[str, Any] | None:
    """Try to deliver a message to a running TypeCore. Returns reply or None."""
    addr = pipe_address()
    try:
        conn = Client(addr, family=_family(), authkey=_AUTHKEY)
    except Exception as e:
        log.debug("IPC client connect failed (%s)", e)
        return None
    try:
        conn.send(message)
        if conn.poll(timeout):
            return conn.recv()
        return {"ok": True, "note": "sent, no reply within timeout"}
    except Exception as e:
        log.debug("IPC client send/recv failed (%s)", e)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass
