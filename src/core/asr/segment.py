"""A minimal transcript segment, shared across engines.

faster-whisper yields its own Segment objects (which already carry `.text`,
`.start`, `.end`); GigaAM yields these. Consumers only touch those three
fields, so the two are interchangeable.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Segment:
    text: str
    start: float
    end: float
