"""File-transcription module.

Owns a single worker thread that drains a queue of files. For each file:
  1. Show the progress window.
  2. Stream-decode in chunks (any duration supported, RAM stays bounded).
  3. Write `<name>.txt` next to the source.
  4. Notify the user when done; optionally reveal the output in Explorer.

Tray menu provides:
  - Toggle for Windows context menu registration (HKCU, no admin).
  - "Распознать файл…" — manual file picker as a fallback to the shell verb.
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from core.base_module import BaseModule, MenuItem
from core.logger import get_logger
from core.paths import is_frozen

from . import context_menu as ctx
from .processor import CancelledError, Progress, transcribe_file
from .progress_window import ProgressWindow

if TYPE_CHECKING:
    from core.app import App


log = get_logger(__name__)


class FileTranscribeModule(BaseModule):
    name = "file_transcribe"
    description = "Right-click an audio/video file → transcribe to .txt"

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        cfg = self.config
        self._extensions: list[str] = [
            e.lower() if e.startswith(".") else f".{e.lower()}"
            for e in cfg.get("extensions", [])
        ]
        self._chunk_sec = float(cfg.get("chunk_duration_sec", 600))
        self._include_timestamps = bool(cfg.get("include_timestamps", False))
        self._ctx_label = cfg.get("context_menu_label", ctx._DEFAULT_LABEL)

        self._queue: queue.Queue[Path] = queue.Queue()
        self._queue_list: list[Path] = []     # mirror for UI (queue is opaque)
        self._queue_lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._worker_stop = threading.Event()
        self._current_cancel = threading.Event()
        self._current_file: Path | None = None
        self._completed = 0
        self._total_seen = 0
        self._last_output: Path | None = None
        self._status_text = "ready"

        self._progress = ProgressWindow(on_cancel=self._on_cancel_click)

    # ---- lifecycle --------------------------------------------------------

    def start(self) -> None:
        self._progress.start()
        self._worker = threading.Thread(
            target=self._worker_loop, name="file-transcribe-worker", daemon=True
        )
        self._worker.start()

        if self._is_context_menu_enabled():
            self._do_register()  # refresh path on every startup

    def stop(self) -> None:
        self._worker_stop.set()
        self._current_cancel.set()
        try:
            self._queue.put_nowait(None)  # poison pill
        except Exception:
            pass
        self._progress.stop()

    def get_status(self) -> str:
        if self._current_file is not None:
            return f"file: {self._current_file.name}"
        if self._completed and not self._queue_list:
            return f"file: {self._completed} обработано"
        return f"file: {self._status_text}"

    # ---- tray menu --------------------------------------------------------

    def get_menu_items(self) -> list[MenuItem]:
        items = [
            MenuItem("Распознать файл…", self._open_picker),
        ]
        if ctx.is_supported():
            items.append(MenuItem(
                "Контекстное меню Windows",
                self._toggle_context_menu,
                checked=self._is_context_menu_enabled,
            ))
        items.append(MenuItem(
            "Метки времени в .txt",
            self._toggle_timestamps,
            checked=lambda: self._include_timestamps,
        ))
        if self._last_output is not None:
            items.append(MenuItem(
                f"Открыть последний .txt: {self._last_output.name}",
                self._reveal_last,
            ))
        return items

    def _is_context_menu_enabled(self) -> bool:
        return bool(self.app.config.get(self.name, "context_menu_enabled", default=False))

    def _toggle_context_menu(self) -> None:
        new_val = not self._is_context_menu_enabled()
        self.app.config.set(self.name, "context_menu_enabled", value=new_val)
        if new_val:
            n = self._do_register()
            self.app.notify("TypeCore", f"Контекстное меню: добавлено для {n} расширений")
        else:
            n = ctx.unregister(self._extensions)
            self.app.notify("TypeCore", f"Контекстное меню: убрано для {n} расширений")
        self.app.tray.refresh_menu()

    def _toggle_timestamps(self) -> None:
        self._include_timestamps = not self._include_timestamps
        self.app.config.set(self.name, "include_timestamps", value=self._include_timestamps)
        self.app.tray.refresh_menu()

    def _do_register(self) -> int:
        exe = self._exe_path_for_registry()
        return ctx.register(self._extensions, exe, label=self._ctx_label)

    def _exe_path_for_registry(self) -> Path:
        # When frozen, point Windows at the .exe; when running from source,
        # at the active python interpreter + a `-m` shim is messy, so use the
        # interpreter alone (developer convenience; not the shipped path).
        if is_frozen():
            return Path(sys.executable).resolve()
        return Path(sys.executable).resolve()

    def _open_picker(self) -> None:
        threading.Thread(
            target=self._picker_thread, name="file-picker", daemon=True
        ).start()

    def _picker_thread(self) -> None:
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            types = [("Audio/Video", " ".join("*" + e for e in self._extensions)),
                     ("Все файлы", "*.*")]
            paths = filedialog.askopenfilenames(title="Файлы для распознавания", filetypes=types)
            root.destroy()
        except Exception as e:
            log.exception("File picker failed: %s", e)
            return
        if not paths:
            return
        self.enqueue_files([Path(p) for p in paths])

    def _reveal_last(self) -> None:
        if self._last_output is None or sys.platform != "win32":
            return
        try:
            subprocess.Popen(["explorer", "/select,", str(self._last_output)])
        except Exception as e:
            log.exception("Reveal in Explorer failed: %s", e)

    # ---- queue API --------------------------------------------------------

    def enqueue_files(self, files: list[Path]) -> int:
        added = 0
        for f in files:
            f = Path(f).resolve()
            if not f.is_file():
                log.warning("Skip non-file: %s", f)
                continue
            with self._queue_lock:
                self._queue_list.append(f)
                self._total_seen += 1
            self._queue.put(f)
            added += 1
            log.info("Queued for transcription: %s", f)
        if added:
            self.app.notify(
                "TypeCore",
                f"В очередь добавлено: {added} файл(а/ов)",
            )
            self._progress.show()
        return added

    def _on_cancel_click(self) -> None:
        # Cancel current + drop queue
        log.info("User pressed Cancel")
        self._current_cancel.set()
        with self._queue_lock:
            self._queue_list = []
        # Drain the queue
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass
        self._progress.hide()

    # ---- worker -----------------------------------------------------------

    def _worker_loop(self) -> None:
        while not self._worker_stop.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                continue
            self._process_one(item)

    def _process_one(self, path: Path) -> None:
        self._current_cancel = threading.Event()
        self._progress.set_on_cancel(self._on_cancel_click)
        self._current_file = path
        with self._queue_lock:
            try:
                self._queue_list.remove(path)
            except ValueError:
                pass
            cur_idx = self._completed + 1
            total = self._total_seen
        self._progress.show()
        self._progress.update_state(
            file_name=str(path),
            queue_position=(cur_idx, total),
            ratio=0.0,
            processed_sec=0.0,
            total_sec=None,
            eta_sec=None,
            snippet="",
        )

        # Wait briefly for the model to load if it hasn't yet
        if not self.app.transcriber.is_ready:
            self._progress.update_state(snippet="Загрузка модели…")
            for _ in range(120):  # up to 60s
                if self.app.transcriber.is_ready:
                    break
                if self._current_cancel.is_set():
                    break
                time.sleep(0.5)
            if not self.app.transcriber.is_ready:
                self._progress.update_state(
                    snippet="Модель не загружена — отмена",
                    failed=True,
                )
                self._current_file = None
                return

        self._status_text = f"работаю: {path.name}"
        self.app.set_tray_state("busy")

        last_emit = 0.0

        def on_progress(p: Progress) -> None:
            nonlocal last_emit
            now = time.monotonic()
            if now - last_emit < 0.15 and p.total_sec and p.processed_sec < p.total_sec:
                return  # throttle UI updates
            last_emit = now
            ratio = (p.processed_sec / p.total_sec) if p.total_sec else None
            elapsed = now - p.started_at
            eta = None
            if p.total_sec and p.processed_sec > 1.0:
                rate = p.processed_sec / max(elapsed, 0.1)
                remaining_audio = max(0.0, p.total_sec - p.processed_sec)
                eta = remaining_audio / max(rate, 0.01)
            self._progress.update_state(
                file_name=str(p.file_path),
                queue_position=(cur_idx, total),
                ratio=ratio,
                processed_sec=p.processed_sec,
                total_sec=p.total_sec,
                eta_sec=eta,
                snippet=p.snippet,
            )

        out_path: Path | None = None
        failed = False
        try:
            out_path = transcribe_file(
                path,
                transcriber=self.app.transcriber,
                chunk_duration_sec=self._chunk_sec,
                include_timestamps=self._include_timestamps,
                progress_cb=on_progress,
                cancel_event=self._current_cancel,
            )
            self._completed += 1
            self._last_output = out_path
            self._status_text = f"готово: {out_path.name}"
            log.info("Transcribed → %s", out_path)
            self._progress.update_state(
                file_name=str(path),
                ratio=1.0,
                processed_sec=None,
                total_sec=None,
                snippet=f"Сохранено: {out_path}",
                finished=True,
            )
            self.app.notify("TypeCore", f"Готово: {out_path.name}")
            self.app.tray.refresh_menu()  # rebuild to show "Open last .txt"
        except CancelledError:
            self._status_text = "отменено"
            self._progress.update_state(snippet="Отменено пользователем", failed=True)
        except Exception as e:
            failed = True
            self._status_text = f"ошибка: {e}"
            log.exception("Transcription failed: %s", e)
            self._progress.update_state(snippet=f"Ошибка: {e}", failed=True)
            self.app.notify("TypeCore", f"Ошибка обработки: {path.name}")
        finally:
            self._current_file = None
            self.app.set_tray_state("idle")
            # Auto-hide after a moment if queue is empty and we succeeded
            if not failed and self._queue.empty():
                threading.Timer(2.5, self._progress.hide).start()


def get_module() -> type[BaseModule]:
    return FileTranscribeModule
