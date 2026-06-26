"""Stub for PyAV — used by TypeCore instead of the real (GPL-FFmpeg) PyAV.

TypeCore decodes all media through a bundled LGPL ffmpeg.exe (see
core.audio_decode), never through PyAV. faster-whisper does ``import av`` at
module load, but TypeCore always feeds it numpy arrays, so PyAV's decode path is
never exercised. This stub satisfies that import without bundling GPL FFmpeg
(no libx264/libx265), keeping the shipped product license-clean.
"""

__version__ = "15.0.0"


def __getattr__(name):  # PEP 562 — fires only if someone actually uses PyAV
    raise RuntimeError(
        "PyAV is stubbed out in TypeCore (no GPL FFmpeg bundled). Media is "
        f"decoded via core.audio_decode (ffmpeg.exe). Attempted to access av.{name}."
    )
