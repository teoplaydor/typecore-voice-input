"""Quick standalone test: record 5 seconds from default mic and print transcript.

Used to verify the Whisper model + CUDA wiring without launching the tray.

Usage:
    .venv\\Scripts\\python.exe scripts\\test_transcribe.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


SECONDS = 5
SAMPLE_RATE = 16000


def main() -> int:
    from modules.voice_input.transcriber import Transcriber

    model_dir = PROJECT_ROOT / "models" / "whisper-large-v3-int8"
    if not (model_dir / "model.bin").exists():
        print(f"Model not found at {model_dir}. Run scripts/prepare_model.py first.")
        return 1

    print(f"Loading model from {model_dir}...")
    t0 = time.monotonic()
    tr = Transcriber(str(model_dir), language="ru", device="auto", compute_type="auto")
    tr.load()
    if not tr.is_ready:
        print(f"Load failed: {tr.load_error}")
        return 1
    print(f"Loaded on {tr.device}/{tr.compute_type} in {time.monotonic()-t0:.1f}s")

    print(f"\nRecording {SECONDS}s from default mic — speak now…")
    audio = sd.rec(
        int(SECONDS * SAMPLE_RATE),
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="float32",
    )
    sd.wait()
    audio = audio[:, 0]
    print(f"Captured {len(audio)/SAMPLE_RATE:.1f}s, peak={np.max(np.abs(audio)):.3f}")

    t0 = time.monotonic()
    text = tr.transcribe(audio)
    print(f"Transcribed in {time.monotonic()-t0:.2f}s")
    print(f"\n=== RESULT ===\n{text}\n==============")
    return 0


if __name__ == "__main__":
    sys.exit(main())
