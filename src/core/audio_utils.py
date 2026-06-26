"""Small audio helpers shared by engines and modules."""
from __future__ import annotations

import numpy as np


def find_quiet_cut(audio: np.ndarray, lo: int, hi: int, win_samples: int = 3200) -> int:
    """Index of the quietest point in audio[lo:hi] — a word-safe cut position.

    Slides a `win_samples` RMS window over the range and returns the center of
    the quietest one. Falls back to `hi` when the range is degenerate. Used to
    split long recordings at pauses instead of mid-word.
    """
    n = int(audio.shape[0])
    lo = max(0, min(int(lo), n))
    hi = max(0, min(int(hi), n))
    if hi - lo <= win_samples:
        return hi
    seg = audio[lo:hi]
    energy = (seg * seg).astype(np.float64)
    cs = np.concatenate(([0.0], np.cumsum(energy)))
    sums = cs[win_samples:] - cs[:-win_samples]
    return lo + int(np.argmin(sums)) + win_samples // 2
