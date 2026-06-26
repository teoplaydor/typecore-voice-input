"""Prepare every ASR model that TypeCore ships with.

Produces, under ``models/``:

  whisper-large-v3-int8/      baseline OpenAI large-v3 (INT8_FLOAT16)  — via prepare_model.py
  whisper-large-v3-turbo-ru/  dvislobokov turbo-ru (CT2, float16)      — FAST tier
  whisper-large-v3-ru-int8/   antony66/bzikst large-v3-ru (CT2, int8)  — accurate Whisper (clean RU)
  whisper-podlodka-turbo/     bond005 podlodka-turbo (CT2, int8_f16)   — accurate Whisper (independent bench)
  gigaam-v3-onnx/             GigaAM v3 e2e-rnnt (ONNX, int8)           — DEFAULT, best Russian
  gigaam-v2-onnx/             GigaAM v2 rnnt (ONNX, int8)              — Russian fallback

Idempotent: each model is skipped if it already looks present.

Run from project root:
    .venv\\Scripts\\python.exe scripts\\prepare_models.py
    .venv\\Scripts\\python.exe scripts\\prepare_models.py --only gigaam-v3,podlodka
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = PROJECT_ROOT / "models"


# --- Whisper CT2 models that are already pre-converted on the Hub ------------

WHISPER_CT2 = {
    "whisper-turbo-ru": {
        "repo": "dvislobokov/faster-whisper-large-v3-turbo-russian",
        "dir": "whisper-large-v3-turbo-ru",
    },
    # NOTE: antony66/bzikst "whisper-large-v3-russian" was dropped — its upstream
    # has no license (all rights reserved), so it is not redistributable.
}

# --- Whisper models we convert to CT2 ourselves ------------------------------

WHISPER_CONVERT = {
    "podlodka": {
        "repo": "bond005/whisper-podlodka-turbo",
        "dir": "whisper-podlodka-turbo",
        "quantization": "int8_float16",
    },
}

# --- GigaAM ONNX models (onnx-asr) -------------------------------------------

GIGAAM = {
    "gigaam-v3": {"onnx_name": "gigaam-v3-e2e-rnnt", "dir": "gigaam-v3-onnx"},
    "gigaam-v2": {"onnx_name": "gigaam-v2-rnnt", "dir": "gigaam-v2-onnx"},
}


def _has_whisper(d: Path) -> bool:
    return (d / "model.bin").exists()


def _has_onnx(d: Path) -> bool:
    return d.exists() and any(d.glob("*.onnx"))


def fetch_whisper_ct2(key: str) -> str:
    spec = WHISPER_CT2[key]
    out = MODELS_DIR / spec["dir"]
    if _has_whisper(out):
        return f"skip {key} (already at {out.name})"
    print(f"[{key}] downloading {spec['repo']} -> {out}")
    from huggingface_hub import snapshot_download

    snapshot_download(spec["repo"], local_dir=str(out))
    return f"OK {key} -> {out.name}" if _has_whisper(out) else f"FAIL {key} (no model.bin)"


def fetch_gigaam(key: str) -> str:
    spec = GIGAAM[key]
    out = MODELS_DIR / spec["dir"]
    if _has_onnx(out):
        return f"skip {key} (already at {out.name})"
    print(f"[{key}] downloading {spec['onnx_name']} -> {out}")
    import numpy as np
    import onnx_asr

    quant = "int8"
    try:
        model = onnx_asr.load_model(spec["onnx_name"], path=str(out), quantization=quant)
    except Exception as e:
        print(f"[{key}] int8 unavailable ({e}); retrying without quantization")
        if out.exists():
            shutil.rmtree(out, ignore_errors=True)
        quant = "none"
        model = onnx_asr.load_model(spec["onnx_name"], path=str(out))
    # Validate end-to-end on 1s of silence.
    text = model.recognize(np.zeros(16000, dtype=np.float32), sample_rate=16000)
    size_mb = sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) / 1_048_576
    return f"OK {key} -> {out.name} ({size_mb:.0f} MB, quant={quant}, smoke-test ok, text={text!r})"


def ensure_convert_deps() -> None:
    missing = []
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
    print(f"Installing build-time deps for conversion: {', '.join(missing)} (one-off)...")
    if "torch" in missing:
        subprocess.check_call([
            sys.executable, "-m", "pip", "install", "torch",
            "--index-url", "https://download.pytorch.org/whl/cpu",
        ])
        missing.remove("torch")
    if missing:
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])


def convert_whisper(key: str) -> str:
    spec = WHISPER_CONVERT[key]
    out = MODELS_DIR / spec["dir"]
    if _has_whisper(out):
        return f"skip {key} (already at {out.name})"
    ensure_convert_deps()
    from huggingface_hub import HfApi
    from ctranslate2.converters import TransformersConverter

    wanted = ["tokenizer.json", "preprocessor_config.json", "generation_config.json"]
    try:
        repo_files = set(HfApi().list_repo_files(spec["repo"]))
        copy_files = [f for f in wanted if f in repo_files]
    except Exception:
        copy_files = ["preprocessor_config.json"]

    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"[{key}] converting {spec['repo']} -> {out} ({spec['quantization']}, copy={copy_files})")
    TransformersConverter(spec["repo"], copy_files=copy_files).convert(
        str(out), quantization=spec["quantization"], force=True
    )
    return f"OK {key} -> {out.name}" if _has_whisper(out) else f"FAIL {key} (no model.bin)"


ALL_TASKS: dict[str, tuple] = {}
for _k in WHISPER_CT2:
    ALL_TASKS[_k] = (fetch_whisper_ct2, _k)
for _k in GIGAAM:
    ALL_TASKS[_k] = (fetch_gigaam, _k)
for _k in WHISPER_CONVERT:
    ALL_TASKS[_k] = (convert_whisper, _k)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="comma-separated subset of: " + ", ".join(ALL_TASKS))
    args = parser.parse_args()

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    keys = list(ALL_TASKS)
    if args.only:
        keys = [k.strip() for k in args.only.split(",") if k.strip() in ALL_TASKS]

    # Light/quick tasks first (downloads), heavy conversion (torch) last.
    order = {fetch_whisper_ct2: 0, fetch_gigaam: 1, convert_whisper: 2}
    keys.sort(key=lambda k: order[ALL_TASKS[k][0]])

    results: list[str] = []
    for k in keys:
        fn, arg = ALL_TASKS[k]
        try:
            results.append(fn(arg))
        except Exception as e:
            results.append(f"FAIL {k}: {e}")
        print("  -> " + results[-1])

    print("\n=== prepare_models summary ===")
    for r in results:
        print(" " + r)
    failed = [r for r in results if r.startswith("FAIL")]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
