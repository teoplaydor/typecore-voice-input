"""Floating progress window for file transcription.

Wider than the voice overlay so the file name and ETA fit. Tkinter on a
dedicated thread, queue-driven. Cancel button signals a threading.Event back
to the worker.
"""
from __future__ import annotations

import ctypes
import queue
import sys
import threading
import tkinter as tk
from typing import Any, Callable

from core.logger import get_logger


log = get_logger(__name__)


_WIDTH = 560
_HEIGHT = 170
_BG = "#0e1015"
_BG_ACCENT = "#1a1d24"
_BG_BAR = "#2a2d34"
_FG = "#e8eaed"
_FG_DIM = "#8a8f9a"
_ACCENT = "#4a90e0"
_ACCENT_OK = "#5fb874"
_ACCENT_ERR = "#e0524a"
_ACCENT_BTN = "#3a3d44"


def _set_no_activate(hwnd: int) -> None:
    if sys.platform != "win32":
        return
    try:
        GWL_EXSTYLE = -20
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        u = ctypes.WinDLL("user32", use_last_error=True)
        ex = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception as e:
        log.debug("WS_EX_NOACTIVATE on progress failed: %s", e)


def _fmt_hms(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec - h * 3600 - m * 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"


class ProgressWindow:
    def __init__(self, on_cancel: Callable[[], None] | None = None) -> None:
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop_flag = threading.Event()
        self._on_cancel = on_cancel

    def set_on_cancel(self, cb: Callable[[], None]) -> None:
        self._on_cancel = cb

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="file-progress", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_flag.set()
        self._enqueue("destroy", None)

    def show(self) -> None:
        self._enqueue("show", None)

    def hide(self) -> None:
        self._enqueue("hide", None)

    def update_state(
        self,
        *,
        file_name: str | None = None,
        queue_position: tuple[int, int] | None = None,
        ratio: float | None = None,
        processed_sec: float | None = None,
        total_sec: float | None = None,
        eta_sec: float | None = None,
        snippet: str | None = None,
        finished: bool = False,
        failed: bool = False,
    ) -> None:
        self._enqueue("update", {
            "file_name": file_name,
            "queue_position": queue_position,
            "ratio": ratio,
            "processed_sec": processed_sec,
            "total_sec": total_sec,
            "eta_sec": eta_sec,
            "snippet": snippet,
            "finished": finished,
            "failed": failed,
        })

    def _enqueue(self, op: str, payload: Any) -> None:
        try:
            self._queue.put_nowait((op, payload))
        except Exception:
            pass

    # ---- Tk thread ---------------------------------------------------------

    def _run(self) -> None:
        try:
            self._build_ui()
            self._root.after(50, self._drain)
            self._root.mainloop()
        except Exception as e:
            log.exception("Progress window crashed: %s", e)

    def _build_ui(self) -> None:
        self._root = tk.Tk()
        self._root.withdraw()
        self._root.overrideredirect(True)
        self._root.attributes("-topmost", True)
        try:
            self._root.attributes("-alpha", 0.96)
        except Exception:
            pass
        self._root.configure(bg=_BG)

        outer = tk.Frame(self._root, bg=_BG, padx=16, pady=12)
        outer.pack(fill="both", expand=True)

        # Header row: title + queue badge + cancel
        top = tk.Frame(outer, bg=_BG)
        top.pack(fill="x")
        self._title = tk.Label(
            top, text="Распознавание файла", bg=_BG, fg=_FG,
            font=("Segoe UI Semibold", 11), anchor="w",
        )
        self._title.pack(side="left")
        self._queue_lbl = tk.Label(
            top, text="", bg=_BG, fg=_FG_DIM, font=("Segoe UI", 9),
        )
        self._queue_lbl.pack(side="left", padx=(10, 0))
        self._cancel_btn = tk.Label(
            top, text="✕  Отмена", bg=_ACCENT_BTN, fg=_FG,
            font=("Segoe UI", 9), padx=8, pady=2, cursor="hand2",
        )
        self._cancel_btn.pack(side="right")
        self._cancel_btn.bind("<Button-1>", lambda _e: self._on_cancel_click())

        # File name
        self._file_lbl = tk.Label(
            outer, text="", bg=_BG, fg=_FG_DIM,
            font=("Segoe UI", 9), anchor="w", justify="left",
            wraplength=_WIDTH - 32,
        )
        self._file_lbl.pack(fill="x", pady=(6, 4))

        # Progress bar
        bar_h = 10
        bar_holder = tk.Frame(outer, bg=_BG_BAR, height=bar_h)
        bar_holder.pack(fill="x", pady=(2, 4))
        bar_holder.pack_propagate(False)
        self._bar_holder = bar_holder
        self._bar_fill = tk.Frame(bar_holder, bg=_ACCENT, width=0, height=bar_h)
        self._bar_fill.place(x=0, y=0, relheight=1.0)

        # Time / ETA line
        self._time_lbl = tk.Label(
            outer, text="", bg=_BG, fg=_FG,
            font=("Segoe UI", 10), anchor="w",
        )
        self._time_lbl.pack(fill="x")

        # Snippet preview
        self._snippet_lbl = tk.Label(
            outer, text="", bg=_BG, fg=_FG_DIM,
            font=("Segoe UI", 9), anchor="w", justify="left",
            wraplength=_WIDTH - 32,
        )
        self._snippet_lbl.pack(fill="x", pady=(6, 0))

        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        x = sw - _WIDTH - 24
        y = sh - _HEIGHT - 80
        self._root.geometry(f"{_WIDTH}x{_HEIGHT}+{x}+{y}")

        self._root.update_idletasks()
        try:
            _set_no_activate(self._root.winfo_id())
        except Exception:
            pass

    def _on_cancel_click(self) -> None:
        if self._on_cancel is not None:
            try:
                self._on_cancel()
            except Exception:
                log.exception("on_cancel callback failed")

    def _drain(self) -> None:
        if self._stop_flag.is_set():
            try:
                self._root.destroy()
            except Exception:
                pass
            return
        try:
            while True:
                op, payload = self._queue.get_nowait()
                self._handle(op, payload)
        except queue.Empty:
            pass
        try:
            self._root.after(50, self._drain)
        except Exception:
            pass

    def _handle(self, op: str, payload: Any) -> None:
        if op == "show":
            self._root.deiconify()
        elif op == "hide":
            try:
                self._root.withdraw()
            except Exception:
                pass
        elif op == "destroy":
            try:
                self._root.destroy()
            except Exception:
                pass
        elif op == "update":
            self._apply_update(payload)

    def _apply_update(self, p: dict) -> None:
        if p.get("file_name") is not None:
            self._file_lbl.configure(text=str(p["file_name"]))
        qp = p.get("queue_position")
        if qp is not None:
            cur, total = qp
            if total > 1:
                self._queue_lbl.configure(text=f"· файл {cur} из {total}")
            else:
                self._queue_lbl.configure(text="")
        ratio = p.get("ratio")
        if ratio is not None:
            try:
                total_w = self._bar_holder.winfo_width()
                if total_w <= 1:
                    total_w = _WIDTH - 32
                w = max(1, int(total_w * max(0.0, min(1.0, ratio))))
                self._bar_fill.configure(width=w)
            except Exception:
                pass

        processed = p.get("processed_sec")
        total = p.get("total_sec")
        eta = p.get("eta_sec")
        if processed is not None or total is not None or eta is not None:
            bits = []
            if processed is not None and total:
                pct = (processed / total) * 100 if total else 0
                bits.append(f"{_fmt_hms(processed)} / {_fmt_hms(total)}  ({pct:.0f}%)")
            elif processed is not None:
                bits.append(_fmt_hms(processed))
            if eta is not None and eta > 0:
                bits.append(f"осталось ~{_fmt_hms(eta)}")
            self._time_lbl.configure(text="   ".join(bits) or "")

        snippet = p.get("snippet")
        if snippet is not None:
            self._snippet_lbl.configure(text=snippet)

        if p.get("finished"):
            self._bar_fill.configure(bg=_ACCENT_OK)
            self._title.configure(text="Готово")
            self._cancel_btn.configure(text="Закрыть")
        elif p.get("failed"):
            self._bar_fill.configure(bg=_ACCENT_ERR)
            self._title.configure(text="Ошибка")
            self._cancel_btn.configure(text="Закрыть")
        else:
            self._bar_fill.configure(bg=_ACCENT)
            self._title.configure(text="Распознавание файла")
            self._cancel_btn.configure(text="✕  Отмена")
