"""Application orchestrator: wires config, modules, tray, overlay, IPC, and
the shared Transcriber instance.
"""
from __future__ import annotations

import signal
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from core.config import Config
from core.cuda_bootstrap import add_cuda_dlls_to_path
from core.ipc import IpcServer
from core.logger import get_logger, setup_logging
from core.module_loader import discover_and_load
from core.overlay import Overlay
from core.paths import app_dir, resource_dir
from core.transcriber import Transcriber
from core.tray import Tray

if TYPE_CHECKING:
    from core.base_module import BaseModule


log = get_logger(__name__)


class App:
    def __init__(self) -> None:
        setup_logging()
        log.info("TypeCore starting up")
        add_cuda_dlls_to_path()
        self.config = Config()
        self.tray = Tray(self)
        overlay_enabled = bool(self.config.get("ui", "overlay", default=True))
        self.overlay = Overlay(enabled=overlay_enabled)
        self.transcriber = self._build_transcriber()
        self.ipc = IpcServer()
        self.modules: list["BaseModule"] = []
        self._initial_files: list[Path] = []
        self._ipc_handlers: dict[str, Callable[[dict], dict]] = {
            "ping": lambda _msg: {"ok": True, "pong": True},
            "transcribe_file": self._handle_ipc_transcribe_file,
        }
        self._shutdown_event = threading.Event()
        self._recording_listeners: list[Callable[[bool], None]] = []

    def _build_transcriber(self) -> Transcriber:
        return Transcriber(
            config=self.config,
            app_dir=app_dir(),
            resource_dir=resource_dir(),
        )

    def set_initial_files(self, files: list[Path]) -> None:
        """Files passed on the command line that should be processed at startup."""
        self._initial_files = list(files)

    def run(self) -> None:
        self.overlay.start()

        # Start the transcriber load in the background so modules can construct
        # without waiting for the model.
        threading.Thread(
            target=self.transcriber.load, name="transcriber-load", daemon=True
        ).start()

        self.modules = discover_and_load(self)
        for m in self.modules:
            try:
                m.start()
            except Exception as e:
                log.exception("Module %s failed to start: %s", m.name, e)

        # Hand off any files received via the CLI to the file_transcribe module
        if self._initial_files:
            self._dispatch_files(self._initial_files)

        extra = []
        for m in self.modules:
            try:
                extra.extend(m.get_menu_items())
            except Exception:
                log.exception("Module %s get_menu_items failed", m.name)
        self.tray.set_extra_items(extra)
        self.tray.set_status_provider(self._tray_status)

        self.ipc.start(self._handle_ipc)

        signal.signal(signal.SIGINT, lambda *_: self.shutdown())

        try:
            self.tray.run()
        finally:
            self.ipc.stop()
            self._shutdown_modules()

    def refresh_menu(self) -> None:
        """Rebuild tray menu from currently-loaded modules."""
        extra = []
        for m in self.modules:
            try:
                extra.extend(m.get_menu_items())
            except Exception:
                log.exception("Module %s get_menu_items failed", m.name)
        self.tray.set_extra_items(extra)
        self.tray.refresh_menu()

    def _dispatch_files(self, files: list[Path]) -> None:
        """Pass files to the file_transcribe module, if loaded."""
        for m in self.modules:
            if m.name == "file_transcribe" and hasattr(m, "enqueue_files"):
                try:
                    m.enqueue_files(files)
                    return
                except Exception as e:
                    log.exception("file_transcribe.enqueue_files failed: %s", e)
                    return
        log.warning("Received %d file(s) but file_transcribe module not loaded", len(files))

    # ---- IPC ---------------------------------------------------------------

    def _handle_ipc(self, msg: dict) -> dict:
        action = msg.get("action") if isinstance(msg, dict) else None
        handler = self._ipc_handlers.get(action or "")
        if handler is None:
            return {"ok": False, "error": f"unknown action: {action!r}"}
        try:
            return handler(msg)
        except Exception as e:
            log.exception("IPC handler %r failed: %s", action, e)
            return {"ok": False, "error": str(e)}

    def _handle_ipc_transcribe_file(self, msg: dict) -> dict:
        raw_paths = msg.get("paths") or ([msg["path"]] if msg.get("path") else [])
        files = [Path(p) for p in raw_paths if p]
        files = [p for p in files if p.is_file()]
        if not files:
            return {"ok": False, "error": "no valid files in message"}
        self._dispatch_files(files)
        return {"ok": True, "queued": len(files)}

    # ---- Tray / status -----------------------------------------------------

    def _tray_status(self) -> str:
        parts: list[str] = []
        for m in self.modules:
            s = ""
            try:
                s = m.get_status()
            except Exception:
                pass
            if s:
                parts.append(s)
        return " | ".join(parts) if parts else "TypeCore"

    def add_recording_listener(self, fn: Callable[[bool], None]) -> None:
        """Register fn(active: bool), called when voice recording starts/stops."""
        self._recording_listeners.append(fn)

    def notify_recording(self, active: bool) -> None:
        for fn in self._recording_listeners:
            try:
                fn(active)
            except Exception:
                log.exception("recording listener raised")

    def set_tray_state(self, state: str) -> None:
        self.tray.set_state(state)

    def notify(self, title: str, message: str) -> None:
        self.tray.notify(title, message)

    def shutdown(self) -> None:
        if self._shutdown_event.is_set():
            return
        self._shutdown_event.set()
        log.info("Shutting down")
        self.ipc.stop()
        self.overlay.stop()
        self.tray.stop()

    def _shutdown_modules(self) -> None:
        for m in self.modules:
            try:
                m.stop()
            except Exception:
                log.exception("Module %s failed to stop", m.name)
