"""Pluggable ASR engines.

Each engine implements the same small interface (`ASREngine`) so the shared
`Transcriber` manager can hot-swap between them at runtime:

  - FasterWhisperEngine — CTranslate2 / faster-whisper (Whisper-family models).
  - GigaAMEngine        — onnxruntime / onnx-asr (Sber GigaAM, Russian SOTA).
"""
from core.asr.base import ASREngine
from core.asr.segment import Segment

__all__ = ["ASREngine", "Segment", "build_engine"]


def build_engine(spec, model_dir: str, whisper_defaults: dict) -> ASREngine:
    """Construct the engine for a model spec, given a resolved local model dir."""
    if spec.backend == "gigaam":
        from core.asr.gigaam_engine import GigaAMEngine

        return GigaAMEngine(
            model_dir=model_dir,
            onnx_name=spec.onnx_name or "gigaam-v3-e2e-rnnt",
            quantization=spec.quantization,
        )

    from core.asr.faster_whisper_engine import FasterWhisperEngine

    return FasterWhisperEngine(
        model_dir=model_dir,
        language=whisper_defaults.get("language", "ru"),
        device=whisper_defaults.get("device", "auto"),
        compute_type=spec.compute_type or whisper_defaults.get("compute_type", "auto"),
        beam_size=int(whisper_defaults.get("beam_size", 5)),
        vad_filter=bool(whisper_defaults.get("vad_filter", True)),
        initial_prompt=whisper_defaults.get("initial_prompt", "") or "",
    )
