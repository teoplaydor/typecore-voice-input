"""Stream-decode an audio/video file via a bundled LGPL ffmpeg.exe and
transcribe it in chunks.

Why chunked: the transcriber loads decoded audio into RAM before processing.
For multi-hour files this blows up memory. We instead decode in streaming
fashion (ffmpeg → PCM pipe), accumulate N-minute chunks, and feed each chunk to
the model. Output is concatenated and written next to the source file.

Progress is reported via a callback after every segment so the UI can show
fine-grained progress even within a single 10-minute chunk.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from core import audio_decode
from core.logger import get_logger
from core.transcriber import Transcriber


log = get_logger(__name__)


TARGET_SR = 16000  # Whisper input rate


@dataclass
class Progress:
    file_path: Path
    total_sec: float | None     # None if duration unknown (rare)
    processed_sec: float        # how many seconds of audio we've fed to Whisper
    output_chars: int           # cumulative length of produced text
    snippet: str                # last bit of transcribed text (for live preview)
    started_at: float           # monotonic timestamp


ProgressCallback = Callable[[Progress], None]


class CancelledError(Exception):
    pass


def _probe_duration_sec(path: Path) -> float | None:
    return audio_decode.probe_duration_sec(path)


def _decode_chunks(
    path: Path,
    chunk_duration_sec: float,
    cancel_event: threading.Event | None,
):
    """Yield (audio_chunk_float32, chunk_start_sec) via the bundled ffmpeg."""
    yield from audio_decode.iter_pcm_chunks(path, chunk_duration_sec, cancel_event)


def _format_timestamp(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec - h * 3600 - m * 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def transcribe_file(
    file_path: Path,
    transcriber: Transcriber,
    chunk_duration_sec: float = 600.0,
    include_timestamps: bool = False,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Transcribe `file_path` and write `<stem>.txt` next to it. Returns the output path."""
    file_path = Path(file_path).resolve()
    if not file_path.is_file():
        raise FileNotFoundError(file_path)

    if not transcriber.is_ready:
        raise RuntimeError("Transcriber model is not loaded")

    out_path = file_path.with_suffix(file_path.suffix + ".txt") \
        if file_path.suffix.lower() == ".txt" else file_path.with_suffix(".txt")

    total_sec = _probe_duration_sec(file_path)
    log.info(
        "Transcribing %s (duration=%s, chunk=%.0fs, timestamps=%s)",
        file_path.name,
        f"{total_sec:.1f}s" if total_sec else "unknown",
        chunk_duration_sec, include_timestamps,
    )
    started = time.monotonic()
    processed_sec = 0.0
    output_chars = 0
    snippet = ""

    def emit_progress() -> None:
        if progress_cb is None:
            return
        try:
            progress_cb(Progress(
                file_path=file_path,
                total_sec=total_sec,
                processed_sec=processed_sec,
                output_chars=output_chars,
                snippet=snippet[-180:] if snippet else "",
                started_at=started,
            ))
        except Exception as e:
            log.debug("progress_cb raised: %s", e)

    emit_progress()

    with open(out_path, "w", encoding="utf-8") as out_f:
        try:
            for chunk_audio, chunk_start_sec in _decode_chunks(
                file_path, chunk_duration_sec, cancel_event
            ):
                if cancel_event is not None and cancel_event.is_set():
                    raise CancelledError()
                chunk_len_sec = chunk_audio.shape[0] / TARGET_SR
                log.info(
                    "Chunk: start=%.1fs len=%.1fs",
                    chunk_start_sec, chunk_len_sec,
                )

                for seg in transcriber.stream_segments(chunk_audio):
                    if cancel_event is not None and cancel_event.is_set():
                        raise CancelledError()
                    text = (seg.text or "").strip()
                    if not text:
                        continue
                    if include_timestamps:
                        abs_start = chunk_start_sec + (seg.start or 0.0)
                        abs_end = chunk_start_sec + (seg.end or 0.0)
                        line = f"[{_format_timestamp(abs_start)} --> {_format_timestamp(abs_end)}]  {text}"
                    else:
                        line = text
                    out_f.write(line + "\n")
                    out_f.flush()
                    output_chars += len(text) + 1
                    snippet = (snippet + " " + text)[-400:]
                    abs_processed = chunk_start_sec + (seg.end or chunk_len_sec)
                    if abs_processed > processed_sec:
                        processed_sec = abs_processed
                    emit_progress()

                processed_sec = chunk_start_sec + chunk_len_sec
                emit_progress()
        except CancelledError:
            log.info("Transcription cancelled at %.1fs", processed_sec)
            raise

    log.info(
        "Done %s → %s (%.1fs of audio, %d chars, wall=%.1fs)",
        file_path.name, out_path.name, processed_sec, output_chars,
        time.monotonic() - started,
    )
    return out_path
