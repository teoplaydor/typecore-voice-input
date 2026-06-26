"""Voice input module: hotkey → record → transcribe → inject.

Coordinates the worker threads:
  - HotkeyManager (pynput): fires on Ctrl+Alt+double-LMB.
  - Recorder (sounddevice): captures audio, runs Silero VAD for end-of-utterance.
  - Streamer: every few seconds during recording, runs a fast partial
    transcription of the recent tail and shows it in the overlay.
  - Incremental finalizer (GigaAM only): while recording continues, commits
    finished ~20 s pieces (cut at pauses) to final-quality text in the
    background, so the wait after you stop speaking stays ~constant instead of
    growing with recording length.
  - Final worker: on stop, transcribes only the uncommitted remainder and
    injects the joined result.

The ASR model itself is owned by `app.transcriber` so other modules
(file_transcribe) can share the same loaded weights.
"""
from __future__ import annotations

import re
import threading
import time
from typing import TYPE_CHECKING

from core.audio_utils import find_quiet_cut
from core.base_module import BaseModule, MenuItem
from core.device_info import describe as describe_device
from core.logger import get_logger

from .hotkey import HotkeyManager
from .injector import Injector
from .recorder import Recorder

if TYPE_CHECKING:
    from core.app import App


log = get_logger(__name__)

# Incremental finalization: commit a piece once this much uncommitted audio has
# accumulated, cutting at the quietest moment inside the search span.
_INC_TRIGGER_SEC = 30.0
_INC_CUT_LO_SEC = 17.0
_INC_CUT_HI_SEC = 22.0
# Live partials only need the visible tail of the recording.
_PARTIAL_TAIL_SEC = 20.0

# Adaptive end-of-utterance: instead of one fixed silence timer, the required
# pause adapts to what was just said (read off the live partial). If you trail
# off on a conjunction/preposition/filler ("и…", "потому что…", "ну…") or a
# comma, you're clearly mid-thought, so we wait much longer; a finished sentence
# ("…сделал.") lets it stop promptly. GigaAM's partials are punctuated, which
# makes the sentence-final signal reliable.
_CONTINUATION_CUES = {
    # conjunctions
    "и", "а", "но", "или", "да", "что", "чтобы", "чтоб", "потому", "так", "как",
    "когда", "если", "хотя", "пока", "будто", "словно", "либо", "зато", "однако",
    "также", "тоже", "причём", "притом", "значит", "поэтому", "ведь", "раз", "ни",
    # prepositions
    "в", "во", "на", "с", "со", "к", "ко", "до", "от", "из", "у", "о", "об", "обо",
    "про", "за", "под", "над", "при", "без", "для", "между", "через", "около",
    "возле", "перед", "после", "ради", "вместо", "кроме", "среди", "вокруг",
    # fillers / discourse markers
    "ну", "вот", "это", "эээ", "ммм", "аа", "эм", "типа", "короче", "значится",
    "то", "же", "бы", "ли", "допустим", "например", "скажем", "итак", "мол",
    # determiners that lead into a noun
    "этот", "эта", "эти", "тот", "та", "те", "мой", "моя", "мои", "который",
}


def _decide_silence(text: str, base: float, complete: float,
                    cont: float, incomplete: float) -> float:
    t = (text or "").strip()
    if not t:
        return base
    words = re.findall(r"[\w-]+", t.lower())
    last_word = words[-1] if words else ""
    if last_word in _CONTINUATION_CUES:
        return cont
    last_char = t[-1]
    if last_char in ".!?…":
        return complete
    if last_char in ",:;—–-":
        return cont * 0.9
    return incomplete


class VoiceInputModule(BaseModule):
    name = "voice_input"
    description = "Voice-to-text on Ctrl+Alt+double-click"

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        cfg = self.config
        self.recorder = Recorder(
            sample_rate=int(cfg.get("sample_rate", 16000)),
            silence_duration_sec=float(cfg.get("silence_duration_sec", 3.5)),
            min_recording_sec=float(cfg.get("min_recording_sec", 0.5)),
            min_speech_sec=float(cfg.get("min_speech_sec", 3.0)),
            max_recording_sec=float(cfg.get("max_recording_sec", 120.0)),
            initial_silence_timeout_sec=float(cfg.get("initial_silence_timeout_sec", 6.0)),
            level_callback=self._on_level,
        )
        self.injector = Injector()
        self.hotkey = HotkeyManager(
            on_trigger=self._on_hotkey,
            on_hold=self._on_hold_activate,
            hold_ms=int(cfg.get("hold_activate_ms", 1000)),
            hold_enabled=bool(cfg.get("hold_activate", True)),
            hold_require_textfield=bool(cfg.get("hold_require_textfield", True)),
            hold_move_tolerance_px=int(cfg.get("hold_move_tolerance_px", 8)),
        )

        self._state_lock = threading.Lock()
        self._recording = False
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._streamer: threading.Thread | None = None
        self._status_text = "starting…"
        self._device_desc = ""
        self._live_preview = bool(cfg.get("live_preview", True))
        self._partial_interval_sec = float(cfg.get("partial_interval_sec", 2.2))
        self._min_partial_audio_sec = float(cfg.get("min_partial_audio_sec", 1.5))
        self._inc_enabled = bool(cfg.get("incremental_finalize", True))
        # Adaptive endpointing windows (see _decide_silence).
        self._sil_base = float(cfg.get("silence_duration_sec", 3.5))
        self._sil_complete = float(cfg.get("silence_complete_sec", 2.6))
        self._sil_continuation = float(cfg.get("silence_continuation_sec", 7.0))
        self._sil_incomplete = float(cfg.get("silence_incomplete_sec", 4.5))

        # Incremental finalization state (reset per recording).
        self._inc_lock = threading.Lock()
        self._inc_parts: list[str] = []
        self._inc_committed = 0  # samples already final-transcribed
        self._inc_thread: threading.Thread | None = None

    @property
    def transcriber(self):
        return self.app.transcriber

    def start(self) -> None:
        self.hotkey.start()
        self._status_text = "loading model…"
        threading.Thread(
            target=self._load_bg, name="voice-warm", daemon=True
        ).start()

    def _load_bg(self) -> None:
        self.recorder.warm_up()
        self.transcriber.load()  # idempotent — App also kicks this off
        if self.transcriber.is_ready:
            self._device_desc = describe_device(
                self.transcriber.device, self.transcriber.compute_type
            )
            self._status_text = "ready"
            log.info("Voice input ready on %s", self._device_desc)
        else:
            self._status_text = f"load failed: {self.transcriber.load_error}"

    def _device_line(self) -> str:
        """Live model + device string (reflects the currently active model)."""
        try:
            if self.transcriber.is_ready:
                desc = self.transcriber.describe()
                spec = self.transcriber.active_spec
                return f"{spec.label} · {desc}" if spec else desc
        except Exception:
            pass
        return self._device_desc

    def stop(self) -> None:
        self._stop_event.set()
        self.hotkey.stop()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=2.0)

    def get_status(self) -> str:
        rec = " · REC" if self._recording else ""
        return f"voice: {self._status_text}{rec}"

    def get_menu_items(self) -> list[MenuItem]:
        return [
            MenuItem("Активация (Ctrl+Alt+2×ЛКМ)", self._on_hotkey),
            MenuItem(
                "Активация удержанием ЛКМ (~1с)",
                self._toggle_hold,
                checked=lambda: bool(self.app.config.get(self.name, "hold_activate", default=True)),
            ),
            MenuItem(
                "   └ только в поле ввода",
                self._toggle_hold_textfield,
                checked=lambda: bool(self.app.config.get(self.name, "hold_require_textfield", default=True)),
            ),
            MenuItem(
                "Auto-Enter после вставки",
                self._toggle_auto_enter,
                checked=self._is_auto_enter,
            ),
            MenuItem(
                "Live-превью в overlay",
                self._toggle_live_preview,
                checked=lambda: self._live_preview,
            ),
        ]

    def _toggle_hold(self) -> None:
        new_val = not bool(self.app.config.get(self.name, "hold_activate", default=True))
        self.app.config.set(self.name, "hold_activate", value=new_val)
        self.hotkey.set_hold_enabled(new_val)
        self.app.tray.refresh_menu()
        self.app.notify("TypeCore", f"Удержание ЛКМ: {'вкл' if new_val else 'выкл'}")

    def _toggle_hold_textfield(self) -> None:
        new_val = not bool(self.app.config.get(self.name, "hold_require_textfield", default=True))
        self.app.config.set(self.name, "hold_require_textfield", value=new_val)
        self.hotkey.set_hold_require_textfield(new_val)
        self.app.tray.refresh_menu()

    def _is_auto_enter(self) -> bool:
        return bool(self.app.config.get(self.name, "auto_enter", default=True))

    def _toggle_auto_enter(self) -> None:
        new_val = not self._is_auto_enter()
        self.app.config.set(self.name, "auto_enter", value=new_val)
        log.info("Auto-Enter toggled → %s", new_val)
        self.app.tray.refresh_menu()
        self.app.notify(
            "TypeCore",
            f"Auto-Enter: {'включён' if new_val else 'выключен'}",
        )

    def _toggle_live_preview(self) -> None:
        self._live_preview = not self._live_preview
        self.app.config.set(self.name, "live_preview", value=self._live_preview)
        log.info("Live preview toggled → %s", self._live_preview)
        self.app.tray.refresh_menu()

    # ---- hotkey-driven flow -----------------------------------------------

    def _on_hotkey(self) -> None:
        with self._state_lock:
            if self._recording:
                log.info("Stop signal sent to recorder")
                self._stop_event.set()
                return
            if not self.transcriber.is_ready:
                self.app.notify("TypeCore", "Модель ещё загружается — подождите…")
                return
            self._stop_event.clear()
            self._recording = True
            self.recorder.silence_duration_sec = self._sil_base  # reset adaptive window
            self.app.notify_recording(True)
            self.app.set_tray_state("active")
            self.app.overlay.show("recording", device=self._device_line())
            self.app.overlay.set_partial("")
            with self._inc_lock:
                self._inc_parts = []
                self._inc_committed = 0
            self._worker = threading.Thread(
                target=self._record_and_inject, name="voice-worker", daemon=True
            )
            self._worker.start()
            # The streamer always runs: it drives adaptive endpointing (and the
            # live overlay preview when enabled).
            self._streamer = threading.Thread(
                target=self._stream_partials, name="voice-streamer", daemon=True
            )
            self._streamer.start()
            spec = self.transcriber.active_spec
            if self._inc_enabled and spec is not None and spec.backend == "gigaam":
                # GigaAM on CPU is the path where end-of-dictation latency grows
                # with length; GPU Whisper re-transcribes everything fast enough.
                self._inc_thread = threading.Thread(
                    target=self._incremental_finalizer, name="voice-finalizer", daemon=True
                )
                self._inc_thread.start()
            else:
                self._inc_thread = None

    def _on_hold_activate(self) -> None:
        """Long-press LMB starts recording (it never stops — that's VAD's job)."""
        with self._state_lock:
            if self._recording:
                return
            if not self.transcriber.is_ready:
                return
        self._on_hotkey()

    def _on_level(self, level: float) -> None:
        if self._recording:
            self.app.overlay.set_level(level)

    def _record_and_inject(self) -> None:
        try:
            audio = self.recorder.record(self._stop_event)
            with self._state_lock:
                self._recording = False
            if audio.size == 0:
                self.app.set_tray_state("idle")
                self.app.overlay.flash_and_hide("Тишина — отменено", kind="error", delay_ms=900)
                return

            self.app.set_tray_state("busy")
            self.app.overlay.set_state("transcribing", message="Распознаю…")
            self.app.overlay.set_level(0.0)

            t0 = time.monotonic()
            text = self._finalize_text(audio)
            dt = time.monotonic() - t0
            log.info("Final transcription took %.2fs", dt)

            if not text:
                self.app.overlay.flash_and_hide("Ничего не распознано", kind="error")
                return

            self.app.overlay.set_state("inserting", message="Вставляю…")
            self.app.overlay.set_partial(text)
            press_enter = self._is_auto_enter()
            ok = self.injector.inject(text, press_enter=press_enter)
            if not ok:
                self.app.notify("TypeCore", "Не удалось вставить текст")
                self.app.overlay.flash_and_hide("Не удалось вставить", kind="error")
                return
            self.app.overlay.flash_and_hide("Вставлено", kind="inserting", delay_ms=700)
        finally:
            with self._state_lock:
                self._recording = False
            self.app.notify_recording(False)
            self.app.set_tray_state("idle")

    def _finalize_text(self, audio) -> str:  # noqa: ANN001 — np.ndarray
        """Final transcript: committed background pieces + the remainder."""
        if self._inc_thread is not None:
            # The finalizer exits once _recording flips False; wait out any
            # in-flight piece so _inc_parts/_inc_committed are settled.
            self._inc_thread.join(timeout=20.0)
        with self._inc_lock:
            parts = list(self._inc_parts)
            committed = self._inc_committed
        if not parts or committed <= 0 or committed > audio.shape[0]:
            return self.transcriber.transcribe(audio)
        sr = self.recorder.sample_rate
        remainder = audio[committed:]
        log.info(
            "Incremental finalize: %d committed piece(s), remainder %.1fs",
            len(parts), remainder.shape[0] / sr,
        )
        if remainder.shape[0] >= int(0.3 * sr):
            tail = self.transcriber.transcribe(remainder)
            if tail:
                parts.append(tail)
        return " ".join(p for p in parts if p).strip()

    def _incremental_finalizer(self) -> None:
        sr = self.recorder.sample_rate
        trigger = int(_INC_TRIGGER_SEC * sr)
        while True:
            with self._state_lock:
                if not self._recording:
                    return
            with self._inc_lock:
                committed = self._inc_committed
            if self.recorder.total_samples() - committed < trigger:
                time.sleep(0.4)
                continue

            audio = self.recorder.snapshot_audio()
            lo = committed + int(_INC_CUT_LO_SEC * sr)
            hi = min(committed + int(_INC_CUT_HI_SEC * sr), audio.shape[0])
            cut = find_quiet_cut(audio, lo, hi)
            if cut <= committed:
                time.sleep(0.4)
                continue
            piece = audio[committed:cut]
            t0 = time.monotonic()
            text = self.transcriber.transcribe(piece)
            log.info(
                "Committed piece %.1f–%.1fs in %.2fs: %d chars",
                committed / sr, cut / sr, time.monotonic() - t0, len(text),
            )
            with self._inc_lock:
                if self._inc_committed == committed:  # not reset by a new recording
                    if text:
                        self._inc_parts.append(text)
                    self._inc_committed = cut

    def _stream_partials(self) -> None:
        last_text = ""
        deadline = time.monotonic() + self._partial_interval_sec
        sr = self.recorder.sample_rate
        while True:
            with self._state_lock:
                if not self._recording:
                    return
            if self._stop_event.is_set():
                return  # stopping — don't launch a partial the final would wait on
            now = time.monotonic()
            if now < deadline:
                time.sleep(min(0.15, deadline - now))
                continue
            deadline = now + self._partial_interval_sec

            audio = self.recorder.snapshot_tail(int(_PARTIAL_TAIL_SEC * sr))
            if audio.size < int(self._min_partial_audio_sec * sr):
                continue
            text = self.transcriber.transcribe_partial(audio)
            if not text:
                continue
            # Adaptive endpointing: widen/narrow the silence window based on how
            # the latest partial trails off (mid-thought vs finished sentence).
            self.recorder.silence_duration_sec = _decide_silence(
                text, self._sil_base, self._sil_complete,
                self._sil_continuation, self._sil_incomplete,
            )
            if self._live_preview and text != last_text:
                last_text = text
                self.app.overlay.set_partial(text)


def get_module() -> type[BaseModule]:
    return VoiceInputModule
