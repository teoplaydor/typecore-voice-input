"""faster-whisper (CTranslate2) engine with CUDA auto-detection + CPU fallback."""
from __future__ import annotations

import os
from typing import Any, Iterable

import numpy as np

from core.asr.base import ASREngine, log


SAMPLE_RATE = 16000
# Live-preview transcriptions only need the visible tail of the recording.
# Bounding them keeps preview latency flat on unlimited-length dictations and
# keeps the final transcription from queueing behind a monster partial.
PARTIAL_WINDOW_SEC = 18.0


def _detect_device(requested: str) -> str:
    if requested == "cuda":
        return "cuda"
    if requested == "cpu":
        return "cpu"
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda"
    except Exception as e:
        log.warning("CUDA probe failed (%s), falling back to CPU", e)
    return "cpu"


def _resolve_compute_type(requested: str, device: str) -> str:
    if requested != "auto":
        return requested
    return "int8_float16" if device == "cuda" else "int8"


class FasterWhisperEngine(ASREngine):
    backend = "faster_whisper"

    def __init__(
        self,
        model_dir: str,
        language: str = "ru",
        device: str = "auto",
        compute_type: str = "auto",
        beam_size: int = 5,
        vad_filter: bool = True,
        initial_prompt: str = "",
    ) -> None:
        super().__init__()
        self.model_dir = model_dir
        self.language = language
        self.requested_device = device
        self.requested_compute_type = compute_type
        self.beam_size = beam_size
        self.vad_filter = vad_filter
        self.initial_prompt = initial_prompt or None
        self._model = None

    def load(self) -> None:
        with self._load_lock:
            if self._model is not None:
                return
            try:
                from faster_whisper import WhisperModel  # heavy import
            except Exception as e:
                self._load_error = f"faster-whisper import failed: {e}"
                log.exception(self._load_error)
                return

            self.device = _detect_device(self.requested_device)
            self.compute_type = _resolve_compute_type(self.requested_compute_type, self.device)
            log.info(
                "Loading Whisper model from %s on %s (%s)",
                self.model_dir, self.device, self.compute_type,
            )
            try:
                kwargs = {}
                if self.device == "cpu":
                    # Default is 4 threads; a strong desktop CPU does much better.
                    kwargs["cpu_threads"] = min(16, os.cpu_count() or 4)
                self._model = WhisperModel(
                    self.model_dir,
                    device=self.device,
                    compute_type=self.compute_type,
                    **kwargs,
                )
                self._warmup()
                self._ready.set()
                log.info("Whisper model loaded and warmed up")
            except Exception as e:
                self._load_error = f"Model load failed: {e}"
                log.exception(self._load_error)

    def _warmup(self) -> None:
        try:
            silence = np.zeros(16000, dtype=np.float32)
            segments, _ = self._model.transcribe(
                silence, language=self.language, beam_size=1, vad_filter=False
            )
            for _ in segments:
                pass
        except Exception as e:
            log.warning("Warmup failed (non-fatal): %s", e)

    def transcribe(self, audio: np.ndarray) -> str:
        if not self.is_ready or audio.size == 0:
            return ""
        with self._infer_lock:
            try:
                segments, _info = self._model.transcribe(
                    audio,
                    language=self.language,
                    beam_size=self.beam_size,
                    vad_filter=self.vad_filter,
                    initial_prompt=self.initial_prompt,
                    condition_on_previous_text=False,
                )
                parts = [seg.text.strip() for seg in segments]
                text = " ".join(p for p in parts if p).strip()
                preview = text if len(text) < 120 else text[:117] + "..."
                log.info("Transcribed %d chars: %r", len(text), preview)
                return text
            except Exception as e:
                log.exception("Transcription failed: %s", e)
                return ""

    def transcribe_partial(self, audio: np.ndarray) -> str:
        if not self.is_ready or audio.size == 0:
            return ""
        max_n = int(PARTIAL_WINDOW_SEC * SAMPLE_RATE)
        if audio.shape[0] > max_n:
            audio = audio[-max_n:]
        with self._infer_lock:
            try:
                segments, _info = self._model.transcribe(
                    audio,
                    language=self.language,
                    beam_size=1,
                    best_of=1,
                    vad_filter=False,
                    initial_prompt=self.initial_prompt,
                    condition_on_previous_text=False,
                    without_timestamps=True,
                )
                parts = [seg.text.strip() for seg in segments]
                return " ".join(p for p in parts if p).strip()
            except Exception as e:
                log.debug("Partial transcription failed: %s", e)
                return ""

    def stream_segments(
        self,
        audio: np.ndarray,
        beam_size: int | None = None,
        vad_filter: bool | None = None,
        initial_prompt: str | None = None,
        **_: Any,
    ) -> Iterable[Any]:
        if not self.is_ready or audio.size == 0:
            return
        with self._infer_lock:
            segments, _info = self._model.transcribe(
                audio,
                language=self.language,
                beam_size=beam_size if beam_size is not None else self.beam_size,
                vad_filter=vad_filter if vad_filter is not None else self.vad_filter,
                initial_prompt=initial_prompt if initial_prompt is not None else self.initial_prompt,
                condition_on_previous_text=False,
            )
            for seg in segments:
                yield seg

    def unload(self) -> None:
        super().unload()
        self._model = None
