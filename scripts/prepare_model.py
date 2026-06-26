"""Download Whisper Large-v3 and quantize it to CTranslate2 INT8 format.

Output: models/whisper-large-v3-int8/ — directly consumable by faster-whisper.

Run from project root:
    .venv\\Scripts\\python.exe scripts\\prepare_model.py

Build-time deps (transformers, torch CPU) are installed automatically on first run.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

# Force UTF-8 stdout so progress messages with Unicode survive the cp1251 console.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


REPO_ID = "openai/whisper-large-v3"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "models" / "whisper-large-v3-int8"
QUANTIZATION = "int8_float16"


def ensure_build_deps() -> None:
    missing: list[str] = []
    try:
        import transformers  # noqa: F401
    except ImportError:
        missing.append("transformers")
    try:
        import torch  # noqa: F401
    except ImportError:
        missing.append("torch")

    if not missing:
        return

    print(f"Installing build-time deps: {', '.join(missing)} (this is a one-off)...")
    if "torch" in missing:
        # CPU-only wheel — much smaller, sufficient for conversion
        subprocess.check_call([
            sys.executable, "-m", "pip", "install",
            "torch",
            "--index-url", "https://download.pytorch.org/whl/cpu",
        ])
        missing.remove("torch")
    if missing:
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])


def main() -> int:
    if (OUTPUT_DIR / "model.bin").exists():
        print(f"Model already prepared at {OUTPUT_DIR}")
        return 0

    ensure_build_deps()

    if OUTPUT_DIR.exists():
        shutil.rmtree(OUTPUT_DIR)
    OUTPUT_DIR.parent.mkdir(parents=True, exist_ok=True)

    print(f"Converting {REPO_ID} → {OUTPUT_DIR}")
    print(f"Quantization: {QUANTIZATION}")
    print("This downloads ~3 GB from HuggingFace and may take 5–15 minutes.")
    print("Final on-disk size: ~1.5 GB.")

    from ctranslate2.converters import TransformersConverter

    converter = TransformersConverter(
        REPO_ID,
        copy_files=["preprocessor_config.json", "tokenizer.json", "generation_config.json"],
    )
    converter.convert(str(OUTPUT_DIR), quantization=QUANTIZATION, force=True)

    size_mb = sum(p.stat().st_size for p in OUTPUT_DIR.rglob("*") if p.is_file()) / 1_048_576
    print(f"Done. Model is at {OUTPUT_DIR} ({size_mb:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
