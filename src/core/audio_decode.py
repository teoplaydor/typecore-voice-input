"""Decode arbitrary audio/video files to 16 kHz mono float32 via a bundled
LGPL ffmpeg.exe (subprocess) — no PyAV / GPL FFmpeg in the shipped product.

Streams the decoded PCM so multi-hour files stay within bounded RAM.
"""
from __future__ import annotations

import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Iterator

import numpy as np

from core.logger import get_logger
from core.paths import app_dir, resource_dir

log = get_logger(__name__)

TARGET_SR = 16000
_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _find(exe: str) -> str:
    name = exe + (".exe" if sys.platform == "win32" else "")
    for base in (resource_dir(), app_dir()):
        p = base / "bin" / name
        if p.exists():
            return str(p)
    return exe  # fall back to PATH


def ffmpeg_path() -> str:
    return _find("ffmpeg")


def ffprobe_path() -> str:
    return _find("ffprobe")


def _popen(cmd: list[str], **kw):
    return subprocess.Popen(cmd, creationflags=_CREATE_NO_WINDOW, **kw)


def probe_duration_sec(path: Path) -> float | None:
    """Media duration in seconds, via ffprobe; falls back to parsing ffmpeg."""
    try:
        out = subprocess.check_output(
            [ffprobe_path(), "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nokey=1:noprint_wrappers=1", str(path)],
            stderr=subprocess.STDOUT, creationflags=_CREATE_NO_WINDOW, text=True, timeout=30,
        ).strip()
        return float(out) if out and out != "N/A" else None
    except Exception as e:
        log.debug("ffprobe duration failed (%s); trying ffmpeg -i", e)
    try:
        proc = _popen([ffmpeg_path(), "-i", str(path)],
                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        _, err = proc.communicate(timeout=30)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", err or "")
        if m:
            h, mn, s = m.groups()
            return int(h) * 3600 + int(mn) * 60 + float(s)
    except Exception as e:
        log.debug("ffmpeg duration parse failed: %s", e)
    return None


def iter_pcm_chunks(
    path: Path,
    chunk_duration_sec: float,
    cancel_event: "threading.Event | None" = None,
) -> Iterator[tuple[np.ndarray, float]]:
    """Yield (float32_mono_chunk, chunk_start_sec) of ~chunk_duration_sec each."""
    cmd = [
        ffmpeg_path(), "-nostdin", "-loglevel", "error",
        "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(TARGET_SR), "-",
    ]
    proc = _popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  bufsize=1024 * 1024)
    bytes_per_chunk = max(1, int(chunk_duration_sec * TARGET_SR)) * 4  # f32 = 4 bytes
    buf = bytearray()
    chunk_start = 0.0
    try:
        assert proc.stdout is not None
        while True:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                return
            block = proc.stdout.read(1024 * 256)
            if not block:
                break
            buf.extend(block)
            while len(buf) >= bytes_per_chunk:
                piece = bytes(buf[:bytes_per_chunk])
                del buf[:bytes_per_chunk]
                audio = np.frombuffer(piece, dtype="<f4").astype(np.float32)
                yield audio, chunk_start
                chunk_start += audio.shape[0] / TARGET_SR
        if buf:
            tail = len(buf) - (len(buf) % 4)
            if tail > 0:
                audio = np.frombuffer(bytes(buf[:tail]), dtype="<f4").astype(np.float32)
                yield audio, chunk_start
    finally:
        try:
            err = proc.stderr.read() if proc.stderr else b""
            proc.wait(timeout=5)
            if proc.returncode not in (0, None) and (cancel_event is None or not cancel_event.is_set()):
                msg = (err or b"").decode("utf-8", "replace").strip()[-300:]
                if msg:
                    log.warning("ffmpeg exited %s: %s", proc.returncode, msg)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def decode_file(path: Path) -> np.ndarray:
    """Whole-file decode to a single 16 kHz mono float32 array."""
    parts = [a for a, _s in iter_pcm_chunks(path, 600.0)]
    if not parts:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(parts)
