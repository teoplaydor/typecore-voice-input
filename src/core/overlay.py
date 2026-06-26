"""Always-on-top floating caption window for voice input.

A small, translucent, rounded "coffee" card. No labels, no device text — just:
  - a slim recognition line whose caramel shimmer flows while listening and
    brightens with your voice (an indeterminate sweep while transcribing);
  - your words, drawn on a canvas so they fade in softly one after another and
    the lines glide upward smoothly instead of jumping;
  - the whole card breathes (gentle alpha pulse).

Everything is drawn on one Tk Canvas on a dedicated thread; the voice module
pushes commands through a thread-safe queue. WS_EX_NOACTIVATE keeps it from ever
stealing keyboard focus from the app you're typing into.

Public API (call from any thread) is unchanged:
    overlay.show("recording"); overlay.set_level(0.6); overlay.set_partial("…")
    overlay.set_state("transcribing"); overlay.flash_and_hide("…"); overlay.hide()
"""
from __future__ import annotations

import ctypes
import math
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Any

from core.logger import get_logger


log = get_logger(__name__)


# --- geometry ---------------------------------------------------------------
_W, _H = 470, 118
_PAD_X = 22
_PAD_TOP = 16
_RADIUS = 20
_LINE_Y = _H - 22
_LINE_H = 5
_TEXT_TOP = _PAD_TOP
_TEXT_BOTTOM = _LINE_Y - 12
_LINE_SEGMENTS = 56

# --- coffee palette ---------------------------------------------------------
_KEY = "#ff00ff"            # transparent color-key (rounded corners)
_CARD = "#160f0a"          # dark espresso card (keeps text crisp over busy bg)
_CARD_EDGE = "#2c211a"     # subtle inner edge
_TXT_BG = _CARD            # words fade up from the card color
_TXT_FRESH = "#f8ead4"     # foam — freshly revealed
_TXT_SETTLED = "#d8c4a6"   # latte — settled
_LINE_TRACK = "#31261d"    # line base
_LINE_GLOW = "#cd9f6f"     # caramel
_LINE_BRIGHT = "#f6e0bb"   # latte foam
_TONE_DONE = "#e6bc7c"     # warm gold
_TONE_ERROR = "#d2724b"    # burnt orange

_BASE_ALPHA = 0.80          # more translucent "glass"
_BREATHE_AMP = 0.045
_FADE_IN_SEC = 0.16
_SETTLE_SEC = 0.5
_LINE_HEIGHT_PX = 21
_MARGIN_R = 12              # gap from the right screen edge
_MARGIN_B = 52             # gap from the bottom (clears the taskbar, sits by the tray)


def _set_no_activate(hwnd: int) -> None:
    if sys.platform != "win32":
        return
    try:
        GWL_EXSTYLE = -20
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception as e:
        log.debug("Set WS_EX_NOACTIVATE failed: %s", e)


def _lerp(c1: str, c2: str, t: float) -> str:
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
    r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
    return f"#{round(r1+(r2-r1)*t):02x}{round(g1+(g2-g1)*t):02x}{round(b1+(b2-b1)*t):02x}"


def _round_rect(cv: tk.Canvas, x1, y1, x2, y2, r, **kw):  # noqa: ANN001
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return cv.create_polygon(pts, smooth=True, **kw)


class Overlay:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop_flag = threading.Event()

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="overlay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_flag.set()
        self._enqueue("destroy", None)

    def get_bbox(self) -> tuple[int, int, int, int] | None:
        return getattr(self, "_bbox", None)

    # ---- thread-safe API ---------------------------------------------------

    def show(self, state: str, message: str = "", device: str = "") -> None:
        self._enqueue("show", state)

    def set_state(self, state: str, message: str = "") -> None:
        self._enqueue("state", state)

    def set_level(self, level: float) -> None:
        self._enqueue("level", float(level))

    def set_partial(self, text: str) -> None:
        self._enqueue("partial", text)

    def set_device(self, device: str) -> None:
        pass  # device info lives in the tray now, not on the overlay

    def hide(self) -> None:
        self._enqueue("hide", None)

    def flash_and_hide(self, message: str, kind: str = "inserting", delay_ms: int = 900) -> None:
        self._enqueue("flash_hide", (kind, delay_ms))

    def _enqueue(self, op: str, payload: Any) -> None:
        if not self.enabled:
            return
        try:
            self._queue.put_nowait((op, payload))
        except Exception:
            pass

    # ---- Tk thread ---------------------------------------------------------

    def _run(self) -> None:
        try:
            self._build_ui()
            self._root.after(40, self._drain)
            self._root.after(16, self._anim)
            self._root.mainloop()
        except Exception as e:
            log.exception("Overlay crashed: %s", e)
        finally:
            self._teardown()

    def _build_ui(self) -> None:
        self._root = tk.Tk()
        self._root.withdraw()
        self._root.overrideredirect(True)
        self._root.attributes("-topmost", True)
        self._alpha = _BASE_ALPHA
        try:
            self._root.attributes("-alpha", self._alpha)
        except Exception:
            pass
        self._rounded = False
        try:
            self._root.attributes("-transparentcolor", _KEY)
            self._rounded = True
        except Exception:
            pass
        bg = _KEY if self._rounded else _CARD
        self._root.configure(bg=bg)

        self._cv = tk.Canvas(self._root, width=_W, height=_H, bg=bg,
                             highlightthickness=0, bd=0)
        self._cv.pack()

        # Card background (rounded if the color-key is available, else plain).
        if self._rounded:
            _round_rect(self._cv, 1, 1, _W - 1, _H - 1, _RADIUS, fill=_CARD, outline=_CARD_EDGE)
        else:
            self._cv.create_rectangle(0, 0, _W, _H, fill=_CARD, outline="")

        # Recognition line segments.
        self._font = tkfont.Font(family="Segoe UI", size=11)
        self._seg_ids: list[int] = []
        seg_w = (_W - 2 * _PAD_X) / _LINE_SEGMENTS
        for i in range(_LINE_SEGMENTS):
            x = _PAD_X + i * seg_w
            sid = self._cv.create_rectangle(
                x, _LINE_Y, x + seg_w + 1, _LINE_Y + _LINE_H, fill=_LINE_TRACK, width=0
            )
            self._seg_ids.append(sid)

        # Animation state
        self._state = "idle"
        self._target = ""
        self._shown: list[tuple[str, float]] = []  # (word, reveal_time)
        self._scroll = 0.0
        self._scroll_target = 0.0
        self._level = 0.0
        self._level_smooth = 0.0
        self._shimmer = 0.0
        self._breathe = 0.0
        self._tone = _LINE_GLOW
        self._text_dirty = True
        self._hide_after: str | None = None
        self._last_alpha_set = 0.0

        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        x = sw - _W - _MARGIN_R           # bottom-right, by the tray
        y = sh - _H - _MARGIN_B
        self._root.geometry(f"{_W}x{_H}+{x}+{y}")
        self._bbox = (x, y, x + _W, y + _H)
        self._root.update_idletasks()
        try:
            _set_no_activate(self._root.winfo_id())
        except Exception:
            pass

    def _teardown(self) -> None:
        import gc
        for attr in ("_cv", "_font", "_root"):
            try:
                setattr(self, attr, None)
            except Exception:
                pass
        self._seg_ids = []
        gc.collect()

    # ---- command queue -----------------------------------------------------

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
            self._root.after(40, self._drain)
        except Exception:
            pass

    def _cancel_hide(self) -> None:
        if self._hide_after is not None:
            try:
                self._root.after_cancel(self._hide_after)
            except Exception:
                pass
            self._hide_after = None

    def _handle(self, op: str, payload: Any) -> None:
        if op == "show":
            self._cancel_hide()
            self._set_state(payload)
            self._reset_text()
            self._level = self._level_smooth = 0.0
            self._root.deiconify()
        elif op == "state":
            self._cancel_hide()
            self._set_state(payload)
        elif op == "level":
            self._level = max(0.0, min(1.0, payload))
        elif op == "partial":
            self._target = payload or ""
            self._text_dirty = True
        elif op == "hide":
            self._cancel_hide()
            self._do_hide()
        elif op == "flash_hide":
            kind, delay_ms = payload
            self._set_state(kind)
            self._cancel_hide()
            self._hide_after = self._root.after(delay_ms, self._do_hide)
        elif op == "destroy":
            try:
                self._root.destroy()
            except Exception:
                pass

    def _set_state(self, state: str) -> None:
        self._state = state
        self._tone = {
            "inserting": _TONE_DONE,
            "error": _TONE_ERROR,
        }.get(state, _LINE_GLOW)

    def _do_hide(self) -> None:
        self._hide_after = None
        try:
            self._root.withdraw()
        except Exception:
            pass

    def _reset_text(self) -> None:
        self._target = ""
        self._shown = []
        self._scroll = self._scroll_target = 0.0
        self._text_dirty = True

    # ---- animation ---------------------------------------------------------

    def _anim(self) -> None:
        if self._stop_flag.is_set():
            return
        try:
            self._tick()
        except Exception as e:
            log.debug("overlay tick failed: %s", e)
        try:
            self._root.after(16, self._anim)
        except Exception:
            pass

    def _tick(self) -> None:
        now = time.monotonic()
        # gentle breathing alpha (throttled — alpha writes are comparatively pricey)
        self._breathe += 0.012
        if now - self._last_alpha_set > 0.07:
            a = _BASE_ALPHA + _BREATHE_AMP * math.sin(self._breathe)
            try:
                self._root.attributes("-alpha", a)
            except Exception:
                pass
            self._last_alpha_set = now

        self._tick_line(now)
        self._tick_text(now)

    def _tick_line(self, now: float) -> None:
        """Center-out VU meter driven by the mic level (grows left+right from
        the middle). While transcribing it's an indeterminate centre breath."""
        recording = self._state == "recording"
        busy = self._state == "transcribing"
        if busy:
            target = 0.30 + 0.28 * (0.5 + 0.5 * math.sin(now * 4.5))
        elif recording:
            target = self._level
        else:
            target = 0.0
        # asymmetric smoothing: snap up to the voice, ease down
        k = 0.55 if target > self._level_smooth else 0.20
        self._level_smooth += (target - self._level_smooth) * k
        lvl = max(0.0, min(1.0, self._level_smooth))
        tone = self._tone if (recording or busy) else _LINE_TRACK

        half = _LINE_SEGMENTS / 2.0
        for i, sid in enumerate(self._seg_ids):
            d = abs((i + 0.5) - half) / half            # 0 centre … 1 edge
            if lvl > 0.03 and d <= lvl:
                inten = 1.0 - (d / lvl) * 0.85          # bright centre → dim tip
                color = _lerp(tone, _LINE_BRIGHT, inten * 0.6)
            elif recording and d * half < 1.6:
                color = _lerp(_LINE_TRACK, tone, 0.4)   # faint "listening" pip
            else:
                color = _LINE_TRACK
            self._cv.itemconfig(sid, fill=color)

    def _tick_text(self, now: float) -> None:
        target_words = self._target.split()
        shown_words = [w for w, _t in self._shown]

        # `dirty` captures "must redraw this frame" — including the incoming
        # set_partial/reset flag. Consuming _text_dirty without folding it into
        # the redraw decision was the bug that left stale text on a new input.
        dirty = self._text_dirty
        self._text_dirty = False

        # common prefix with the (possibly rewritten) target
        cp = 0
        m = min(len(shown_words), len(target_words))
        while cp < m and shown_words[cp] == target_words[cp]:
            cp += 1
        if len(self._shown) > cp:
            self._shown = self._shown[:cp]
            dirty = True
        if len(self._shown) < len(target_words):
            backlog = len(target_words) - len(self._shown)
            step = 3 if backlog > 24 else 2 if backlog > 8 else 1
            for _ in range(step):
                if len(self._shown) >= len(target_words):
                    break
                self._shown.append((target_words[len(self._shown)], now))
            dirty = True

        if dirty:
            self._layout = self._wrap(self._shown)
        layout = getattr(self, "_layout", [])
        n_lines = (layout[-1][3] + 1) if layout else 0
        max_lines = max(1, int((_TEXT_BOTTOM - _TEXT_TOP) // _LINE_HEIGHT_PX))
        raw_target = max(0.0, (n_lines - max_lines)) * _LINE_HEIGHT_PX
        # Scroll only ever advances downward within a session (reset on show),
        # so a partial that briefly shrinks can't yank the view back up.
        if raw_target > self._scroll_target:
            self._scroll_target = raw_target

        moving = abs(self._scroll_target - self._scroll) > 0.3
        if moving:
            self._scroll += (self._scroll_target - self._scroll) * 0.16
        else:
            self._scroll = self._scroll_target

        fading = any((now - t) < (_FADE_IN_SEC + _SETTLE_SEC) for _w, t in self._shown)
        if dirty or moving or fading:
            self._draw_text(layout, now)

    def _wrap(self, words: list[tuple[str, float]]):
        max_w = _W - 2 * _PAD_X
        measure = self._font.measure
        out = []  # (word, t, x, line_index)
        x = 0.0
        line = 0
        space = measure(" ")
        for w, t in words:
            ww = measure(w)
            if x > 0 and x + ww > max_w:
                line += 1
                x = 0.0
            out.append((w, t, x, line))
            x += ww + space
        return out

    def _draw_text(self, layout, now: float) -> None:
        self._cv.delete("txt")
        max_lines = max(1, int((_TEXT_BOTTOM - _TEXT_TOP) // _LINE_HEIGHT_PX))
        baseline0 = _TEXT_BOTTOM - (max_lines - 1) * _LINE_HEIGHT_PX
        for w, t, x, line in layout:
            y = baseline0 + line * _LINE_HEIGHT_PX - self._scroll
            if y < _TEXT_TOP - _LINE_HEIGHT_PX or y > _TEXT_BOTTOM + _LINE_HEIGHT_PX:
                continue
            age = now - t
            if age < _FADE_IN_SEC:
                color = _lerp(_TXT_BG, _TXT_FRESH, age / _FADE_IN_SEC)
            elif age < _FADE_IN_SEC + _SETTLE_SEC:
                color = _lerp(_TXT_FRESH, _TXT_SETTLED, (age - _FADE_IN_SEC) / _SETTLE_SEC)
            else:
                color = _TXT_SETTLED
            self._cv.create_text(_PAD_X + x, y, text=w, anchor="w",
                                 font=self._font, fill=color, tags="txt")
