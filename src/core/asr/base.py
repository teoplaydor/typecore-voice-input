"""The contract every ASR engine implements.

The shared `Transcriber` manager (core/transcriber.py) owns exactly one engine
at a time and delegates to it. All methods must be safe to call from any
thread; engines serialize their own inference with `_infer_lock`.
"""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from typing import Any, Iterable

import numpy as np

from core.logger import get_logger

log = get_logger(__name__)


class ASREngine(ABC):
    backend: str = "base"

    def __init__(self) -> None:
        # faster-whisper / onnxruntime aren't documented as safe for concurrent
        # inference on one model — serialize transcribe() calls.
        self._infer_lock = threading.Lock()
        self._load_lock = threading.Lock()
        self._ready = threading.Event()
        self._load_error: str | None = None
        self.device: str = "?"
        self.compute_type: str = "?"

    @property
    def is_ready(self) -> bool:
        return self._ready.is_set()

    @property
    def load_error(self) -> str | None:
        return self._load_error

    @abstractmethod
    def load(self) -> None:
        """Load the model (blocking). Idempotent; sets is_ready on success."""

    @abstractmethod
    def transcribe(self, audio: np.ndarray) -> str:
        """High-quality transcription of a finished utterance."""

    def transcribe_partial(self, audio: np.ndarray) -> str:
        """Fast, lower-quality transcription for live preview. Default: full."""
        return self.transcribe(audio)

    @abstractmethod
    def stream_segments(self, audio: np.ndarray, **kwargs: Any) -> Iterable[Any]:
        """Yield Segment-like objects (with .text/.start/.end) as decoded."""

    def describe(self) -> str:
        from core.device_info import describe as _describe

        return _describe(self.device, self.compute_type)

    def unload(self) -> None:
        """Release the model and free memory. Best-effort."""
        self._ready.clear()
