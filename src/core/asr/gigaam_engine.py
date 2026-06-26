"""GigaAM (Sber) engine via onnx-asr / onnxruntime.

GigaAM is a Conformer model (not Whisper), so it can't run under CTranslate2.
We load it through the `onnx_asr` package, which needs only numpy + onnxruntime
(no torch/NeMo) and works on Windows CPU offline from a local model directory.

The e2e variants (default) emit punctuated, capitalized Russian directly, which
is ideal for dictation. GigaAM's Conformer attention is quadratic in length, so
we chunk audio longer than ~22 s before recognizing.
"""
from __future__ import annotations

import os
from typing import Any, Iterable

import numpy as np

from core.asr.base import ASREngine, log
from core.asr.segment import Segment
from core.audio_utils import find_quiet_cut


class GigaAMEngine(ASREngine):
    backend = "gigaam"

    # Keep chunks comfortably under GigaAM's recommended ~30 s ceiling.
    MAX_CHUNK_SEC = 24.0
    # When splitting long audio, hunt for the quietest moment in the last few
    # seconds before the hard limit so we cut at a pause, not mid-word.
    CUT_SEARCH_SEC = 4.0
    SAMPLE_RATE = 16000

    def __init__(
        self,
        model_dir: str,
        onnx_name: str = "gigaam-v3-e2e-rnnt",
        quantization: str | None = "int8",
    ) -> None:
        super().__init__()
        self.model_dir = model_dir
        self.onnx_name = onnx_name
        self.quantization = quantization or None
        self._model = None
        self.device = "cpu"
        self.compute_type = f"onnx-{quantization or 'fp32'}"

    def load(self) -> None:
        with self._load_lock:
            if self._model is not None:
                return
            try:
                import onnx_asr  # heavy import (pulls onnxruntime)
            except Exception as e:
                self._load_error = f"onnx-asr import failed: {e}"
                log.exception(self._load_error)
                return

            # Let onnxruntime use the box; GigaAM is light and CPU-friendly.
            threads = min(16, (os.cpu_count() or 8))
            log.info(
                "Loading GigaAM %s from %s (quant=%s, %d threads)",
                self.onnx_name, self.model_dir, self.quantization, threads,
            )
            try:
                import onnxruntime as rt

                so = rt.SessionOptions()
                so.intra_op_num_threads = threads
                self._model = onnx_asr.load_model(
                    self.onnx_name,
                    path=self.model_dir,
                    quantization=self.quantization,
                    sess_options=so,
                )
                self._warmup()
                self._ready.set()
                log.info("GigaAM model loaded and warmed up")
            except Exception as e:
                self._load_error = f"GigaAM load failed: {e}"
                log.exception(self._load_error)

    def _warmup(self) -> None:
        try:
            self._recognize(np.zeros(self.SAMPLE_RATE, dtype=np.float32))
        except Exception as e:
            log.warning("GigaAM warmup failed (non-fatal): %s", e)

    def _recognize(self, audio: np.ndarray) -> str:
        audio = np.ascontiguousarray(audio, dtype=np.float32)
        text = self._model.recognize(audio, sample_rate=self.SAMPLE_RATE)
        return (text or "").strip()

    def _chunks(self, audio: np.ndarray):
        """Yield (chunk, start_sec, end_sec), cutting long audio at pauses."""
        sr = self.SAMPLE_RATE
        max_n = int(self.MAX_CHUNK_SEC * sr)
        search_n = int(self.CUT_SEARCH_SEC * sr)
        n = audio.shape[0]
        s = 0
        while n - s > max_n:
            cut = find_quiet_cut(audio, s + max_n - search_n, s + max_n)
            if cut <= s:  # degenerate; fall back to the hard boundary
                cut = s + max_n
            yield audio[s:cut], s / sr, cut / sr
            s = cut
        if n > s:
            yield audio[s:], s / sr, n / sr

    def transcribe(self, audio: np.ndarray) -> str:
        if not self.is_ready or audio.size == 0:
            return ""
        with self._infer_lock:
            try:
                max_n = int(self.MAX_CHUNK_SEC * self.SAMPLE_RATE)
                if audio.shape[0] <= max_n:
                    text = self._recognize(audio)
                else:
                    text = " ".join(
                        t for t, _s, _e in ((self._recognize(c), s, e) for c, s, e in self._chunks(audio)) if t
                    ).strip()
                preview = text if len(text) < 120 else text[:117] + "..."
                log.info("GigaAM transcribed %d chars: %r", len(text), preview)
                return text
            except Exception as e:
                log.exception("GigaAM transcription failed: %s", e)
                return ""

    def transcribe_partial(self, audio: np.ndarray) -> str:
        if not self.is_ready or audio.size == 0:
            return ""
        # GigaAM is fast; recognize only the most recent window for low latency.
        max_n = int(self.MAX_CHUNK_SEC * self.SAMPLE_RATE)
        tail = audio[-max_n:] if audio.shape[0] > max_n else audio
        with self._infer_lock:
            try:
                return self._recognize(tail)
            except Exception as e:
                log.debug("GigaAM partial failed: %s", e)
                return ""

    def stream_segments(self, audio: np.ndarray, **_: Any) -> Iterable[Segment]:
        if not self.is_ready or audio.size == 0:
            return
        with self._infer_lock:
            for chunk, start, end in self._chunks(audio):
                try:
                    text = self._recognize(chunk)
                except Exception as e:
                    log.exception("GigaAM chunk failed: %s", e)
                    continue
                if text:
                    yield Segment(text=text, start=start, end=end)

    def unload(self) -> None:
        super().unload()
        self._model = None
