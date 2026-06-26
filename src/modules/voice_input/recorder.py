"""Microphone recorder with Silero-VAD-based end-of-utterance detection.

Records mono PCM at 16 kHz. While recording:
  - Computes per-block RMS for a live level meter (callback).
  - Periodically runs Silero VAD over a rolling window of recent audio to
    decide whether the user is still speaking. This handles thinking pauses
    and quiet voice far better than an RMS threshold.
  - Exposes the in-flight buffer via `snapshot_audio()` so a streaming
    transcriber thread can produce partial transcripts.

Stops when ALL of these hold:
  - At least one speech segment was ever detected.
  - The most recent speech ended at least `silence_duration_sec` ago.
  - Total recording length >= max(min_recording_sec, min_speech_sec).

Also stops on the external `stop_event`, on `max_recording_sec`, and aborts
(returning empty audio) if no voice arrives within `initial_silence_timeout_sec`.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

import numpy as np
import sounddevice as sd

from core.logger import get_logger


log = get_logger(__name__)


LevelCallback = Callable[[float], None]
SpeechCallback = Callable[[bool], None]


class _VAD:
    """Thin wrapper around faster_whisper's bundled Silero VAD."""

    def __init__(self, sample_rate: int = 16000, threshold: float = 0.5) -> None:
        self.sample_rate = sample_rate
        self.threshold = threshold
        self._loaded = False
        self._fn = None
        self._opts = None

    def load(self) -> bool:
        if self._loaded:
            return True
        try:
            from faster_whisper.vad import VadOptions, get_speech_timestamps
            self._fn = get_speech_timestamps
            self._opts = VadOptions(
                threshold=self.threshold,
                min_silence_duration_ms=200,
                min_speech_duration_ms=120,
                speech_pad_ms=80,
            )
            self._loaded = True
            log.info("Silero VAD loaded")
            return True
        except Exception as e:
            log.exception("Silero VAD load failed: %s", e)
            return False

    def last_speech_end_sec(self, audio: np.ndarray) -> Optional[float]:
        if not self._loaded or audio.size == 0:
            return None
        try:
            ts = self._fn(audio, vad_options=self._opts)
        except Exception as e:
            log.debug("VAD pass failed (will retry): %s", e)
            return None
        if not ts:
            return None
        return ts[-1]["end"] / self.sample_rate


class Recorder:
    def __init__(
        self,
        sample_rate: int = 16000,
        silence_duration_sec: float = 3.5,
        min_recording_sec: float = 0.5,
        min_speech_sec: float = 3.0,
        max_recording_sec: float = 120.0,
        initial_silence_timeout_sec: float = 6.0,
        block_duration_ms: int = 50,
        vad_check_interval_sec: float = 0.4,
        vad_window_sec: float = 8.0,
        level_callback: LevelCallback | None = None,
        speech_callback: SpeechCallback | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.silence_duration_sec = silence_duration_sec
        self.min_recording_sec = min_recording_sec
        self.min_speech_sec = min_speech_sec
        self.max_recording_sec = max_recording_sec
        self.initial_silence_timeout_sec = initial_silence_timeout_sec
        self.block_size = max(1, int(sample_rate * block_duration_ms / 1000))
        self.vad_check_interval_sec = vad_check_interval_sec
        self.vad_window_sec = vad_window_sec
        self.level_callback = level_callback
        self.speech_callback = speech_callback
        self._vad = _VAD(sample_rate=sample_rate)
        self._chunks: list[np.ndarray] = []
        self._chunks_lock = threading.Lock()
        self._total_samples = 0

    def warm_up(self) -> None:
        self._vad.load()

    def snapshot_audio(self) -> np.ndarray:
        """Thread-safe snapshot of the audio captured so far (float32 mono)."""
        with self._chunks_lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            return np.concatenate(self._chunks).astype(np.float32)

    def total_samples(self) -> int:
        """Samples captured so far — O(1), no copying."""
        with self._chunks_lock:
            return self._total_samples

    def snapshot_tail(self, max_samples: int) -> np.ndarray:
        """Last `max_samples` of audio, gathering only the needed tail chunks.

        Unlike snapshot_audio() this stays O(window) however long the recording
        grows — critical for VAD ticks and live partials on unlimited recordings.
        """
        with self._chunks_lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            picked: list[np.ndarray] = []
            got = 0
            for blk in reversed(self._chunks):
                picked.append(blk)
                got += blk.shape[0]
                if got >= max_samples:
                    break
            audio = np.concatenate(picked[::-1]).astype(np.float32)
        return audio[-max_samples:] if audio.shape[0] > max_samples else audio

    def record(self, stop_event: threading.Event) -> np.ndarray:
        if not self._vad.load():
            log.warning("VAD unavailable — falling back to time-only stop")

        with self._chunks_lock:
            self._chunks = []
            self._total_samples = 0

        def callback(indata, frames, _time_info, status):  # noqa: ANN001
            if status:
                log.debug("sounddevice status: %s", status)
            block = indata[:, 0].copy()
            with self._chunks_lock:
                self._chunks.append(block)
                self._total_samples += block.shape[0]
            if self.level_callback is not None:
                rms = float(np.sqrt(np.mean(block.astype(np.float32) ** 2)) + 1e-12)
                level = min(1.0, (rms ** 0.5) * 2.2)
                try:
                    self.level_callback(level)
                except Exception:
                    pass

        start_t = time.monotonic()
        last_speech_t: float | None = None
        last_vad_check_t = 0.0
        was_speaking = False

        try:
            with sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=self.block_size,
                callback=callback,
            ):
                while True:
                    if stop_event.is_set():
                        log.info("Recording stopped by user")
                        break

                    now = time.monotonic()
                    recorded_sec = now - start_t

                    if self.max_recording_sec > 0 and recorded_sec >= self.max_recording_sec:
                        log.info("Reached max duration %.1fs", recorded_sec)
                        break

                    if (
                        last_speech_t is None
                        and recorded_sec >= self.initial_silence_timeout_sec
                    ):
                        log.info(
                            "No voice within %.1fs — aborting",
                            self.initial_silence_timeout_sec,
                        )
                        with self._chunks_lock:
                            self._chunks.clear()
                            self._total_samples = 0
                        break

                    if now - last_vad_check_t >= self.vad_check_interval_sec:
                        last_vad_check_t = now
                        want = int(self.vad_window_sec * self.sample_rate)
                        window_audio = self.snapshot_tail(want)
                        with self._chunks_lock:
                            total_n = self._total_samples
                        window_start = max(
                            0.0, (total_n - window_audio.shape[0]) / self.sample_rate
                        )

                        end_offset = self._vad.last_speech_end_sec(window_audio)
                        if end_offset is not None:
                            new_speech_t = start_t + window_start + end_offset
                            if last_speech_t is None or new_speech_t > last_speech_t:
                                last_speech_t = new_speech_t
                            currently_speaking = (now - last_speech_t) < 0.6
                        else:
                            currently_speaking = False

                        if currently_speaking != was_speaking:
                            was_speaking = currently_speaking
                            if self.speech_callback is not None:
                                try:
                                    self.speech_callback(currently_speaking)
                                except Exception:
                                    pass

                    if (
                        last_speech_t is not None
                        and recorded_sec >= self.min_recording_sec
                        and recorded_sec >= self.min_speech_sec
                        and (time.monotonic() - last_speech_t) >= self.silence_duration_sec
                    ):
                        log.info(
                            "End-of-utterance: silence=%.2fs after %.2fs of audio",
                            time.monotonic() - last_speech_t, recorded_sec,
                        )
                        break

                    time.sleep(0.02)
        except Exception as e:
            log.exception("Recording failed: %s", e)
            return np.zeros(0, dtype=np.float32)

        with self._chunks_lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            audio = np.concatenate(self._chunks).astype(np.float32)
        log.info(
            "Captured %.2fs of audio (%d samples)",
            len(audio) / self.sample_rate, len(audio),
        )
        return audio
