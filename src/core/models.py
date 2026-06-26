"""Registry of selectable ASR models, with conditional quality/speed metrics.

`quality`/`speed` are coarse 1-5 ratings (relative, "conditional" — not absolute
WER), used to render the tray menu. Russian accuracy ratings are grounded in
2025-2026 benchmarks: GigaAM (~8% WER) > Russian Whisper fine-tunes > vanilla
Whisper large-v3. Speed reflects realistic latency on this app's hardware
(RTX 4080 for Whisper/CUDA; CPU/onnxruntime for GigaAM).

`model_dir` is relative to the `models/` directory (resolved against the exe
folder first, then the bundle). Adding a model = appending a ModelSpec here and
making sure its files land in `models/` (see scripts/prepare_models.py).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    backend: str                 # "faster_whisper" | "gigaam"
    model_dir: str               # relative to models/
    quality: int                 # 1-5, Russian accuracy (relative)
    speed: int                   # 1-5, latency on this app's hardware (relative)
    size_label: str
    license: str
    note: str
    # faster_whisper-only:
    compute_type: str | None = None
    # gigaam-only:
    onnx_name: str | None = None
    quantization: str | None = None


MODELS: list[ModelSpec] = [
    ModelSpec(
        id="gigaam-v3",
        label="GigaAM v3 · RU SOTA",
        backend="gigaam",
        model_dir="gigaam-v3-onnx",
        onnx_name="gigaam-v3-e2e-rnnt",
        quantization="int8",
        quality=5,
        speed=4,
        size_label="~0.5 GB",
        license="MIT",
        note="Лучшее распознавание русского, с пунктуацией. CPU/onnx.",
    ),
    ModelSpec(
        id="gigaam-v2",
        label="GigaAM v2 · RU",
        backend="gigaam",
        model_dir="gigaam-v2-onnx",
        onnx_name="gigaam-v2-rnnt",
        quantization="int8",
        quality=5,
        speed=5,
        size_label="~0.25 GB",
        license="MIT",
        note="Очень быстрая, почти как v3. Без пунктуации. CPU/onnx.",
    ),
    ModelSpec(
        id="podlodka-turbo",
        label="Whisper Podlodka turbo · RU",
        backend="faster_whisper",
        model_dir="whisper-podlodka-turbo",
        compute_type="auto",
        quality=4,
        speed=4,
        size_label="~1.6 GB",
        license="Apache-2.0",
        note="Лучшая Whisper для RU по независимому бенчмарку, +пунктуация. GPU/CPU.",
    ),
    ModelSpec(
        id="whisper-turbo-ru",
        label="Whisper turbo RU · dvislobokov",
        backend="faster_whisper",
        model_dir="whisper-large-v3-turbo-ru",
        compute_type="auto",
        quality=3,
        speed=5,
        size_label="~1.6 GB",
        license="MIT",
        note="Самая быстрая Whisper, дообучена на русском. GPU/CPU.",
    ),
    ModelSpec(
        id="whisper-large-v3",
        label="Whisper large-v3 · база",
        backend="faster_whisper",
        model_dir="whisper-large-v3-int8",
        compute_type="auto",
        quality=3,
        speed=2,
        size_label="~1.5 GB",
        license="MIT",
        note="Базовый multilingual Whisper. GPU/CPU.",
    ),
]

DEFAULT_MODEL_ID = "gigaam-v3"

_BY_ID = {m.id: m for m in MODELS}


def all_models() -> list[ModelSpec]:
    return list(MODELS)


def get_model(model_id: str) -> ModelSpec | None:
    return _BY_ID.get(model_id)
