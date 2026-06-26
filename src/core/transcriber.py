"""Shared transcription manager.

Owned by `App` (one instance per process). Holds exactly one active ASR engine
and delegates the transcription interface to it. Adds runtime model switching:
`switch_model()` builds + loads the new engine in the background and hot-swaps
it in only once it's ready, so the current model keeps working meanwhile.

The public interface (`load`, `is_ready`, `load_error`, `device`,
`compute_type`, `transcribe`, `transcribe_partial`, `stream_segments`) is
unchanged from the old single-engine class, so modules need no changes.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np

from core.asr import ASREngine, build_engine
from core.logger import get_logger
from core.models import DEFAULT_MODEL_ID, ModelSpec, all_models, get_model

log = get_logger(__name__)

# Called as (ok, spec, error_message_or_None) when a switch finishes.
SwitchCallback = Callable[[bool, ModelSpec, "str | None"], None]


class Transcriber:
    def __init__(self, config, app_dir: Path, resource_dir: Path) -> None:
        self._config = config
        self._app_dir = Path(app_dir)
        self._resource_dir = Path(resource_dir)
        self._lock = threading.RLock()
        self._switching = False

        active = config.get("transcriber", "active_model", default=DEFAULT_MODEL_ID)
        spec = get_model(active) or get_model(DEFAULT_MODEL_ID)
        # Fall back to the first model whose files are actually present.
        if spec is None or not self._is_present(spec):
            spec = next((m for m in all_models() if self._is_present(m)), spec or all_models()[0])
        self._active_id: str = spec.id
        self._engine: ASREngine = self._build_engine(spec)

    # ---- model resolution --------------------------------------------------

    def _resolve_dir(self, model_dir: str) -> Path:
        p = Path(model_dir)
        if p.is_absolute():
            return p
        external = self._app_dir / "models" / model_dir
        bundled = self._resource_dir / "models" / model_dir
        return external if external.exists() else bundled

    def _is_present(self, spec: ModelSpec) -> bool:
        d = self._resolve_dir(spec.model_dir)
        if not d.is_dir():
            return False
        if spec.backend == "gigaam":
            return any(d.glob("*.onnx"))
        return (d / "model.bin").exists()

    def is_present(self, model_id: str) -> bool:
        spec = get_model(model_id)
        return bool(spec and self._is_present(spec))

    def _build_engine(self, spec: ModelSpec) -> ASREngine:
        whisper_defaults = self._config.section("transcriber")
        model_dir = str(self._resolve_dir(spec.model_dir))
        return build_engine(spec, model_dir, whisper_defaults)

    # ---- delegation to the active engine -----------------------------------

    def _eng(self) -> ASREngine:
        with self._lock:
            return self._engine

    def load(self) -> None:
        self._eng().load()

    @property
    def is_ready(self) -> bool:
        return self._eng().is_ready

    @property
    def load_error(self) -> str | None:
        return self._eng().load_error

    @property
    def device(self) -> str:
        return self._eng().device

    @property
    def compute_type(self) -> str:
        return self._eng().compute_type

    def describe(self) -> str:
        return self._eng().describe()

    def transcribe(self, audio: np.ndarray) -> str:
        return self._eng().transcribe(audio)

    def transcribe_partial(self, audio: np.ndarray) -> str:
        return self._eng().transcribe_partial(audio)

    def stream_segments(self, audio: np.ndarray, **kwargs: Any) -> Iterable[Any]:
        return self._eng().stream_segments(audio, **kwargs)

    # ---- model selection ---------------------------------------------------

    @property
    def active_model_id(self) -> str:
        return self._active_id

    @property
    def active_spec(self) -> ModelSpec | None:
        return get_model(self._active_id)

    @property
    def is_switching(self) -> bool:
        return self._switching

    def available_models(self) -> list[ModelSpec]:
        return all_models()

    def switch_model(self, model_id: str, on_done: SwitchCallback | None = None) -> bool:
        """Swap to another model. Loads in the background; returns False if the
        request is a no-op or already in flight."""
        spec = get_model(model_id)
        if spec is None:
            log.warning("switch_model: unknown model %r", model_id)
            return False
        with self._lock:
            if self._switching:
                log.info("switch_model: already switching, ignoring %r", model_id)
                return False
            if model_id == self._active_id and self._engine.is_ready:
                return False
            self._switching = True

        def work() -> None:
            ok = False
            err: str | None = None
            try:
                if not self._is_present(spec):
                    err = "модель не найдена в models/"
                else:
                    new_engine = self._build_engine(spec)
                    new_engine.load()
                    if new_engine.is_ready:
                        with self._lock:
                            old = self._engine
                            self._engine = new_engine
                            self._active_id = model_id
                        ok = True
                        try:
                            self._config.set("transcriber", "active_model", value=model_id)
                        except Exception:
                            log.exception("Failed to persist active_model")
                        try:
                            old.unload()
                        except Exception:
                            pass
                        log.info("Switched model -> %s (%s)", model_id, new_engine.describe())
                    else:
                        err = new_engine.load_error or "load failed"
            except Exception as e:
                err = str(e)
                log.exception("switch_model failed: %s", e)
            finally:
                with self._lock:
                    self._switching = False
                if on_done is not None:
                    try:
                        on_done(ok, spec, err)
                    except Exception:
                        log.exception("switch_model on_done callback raised")

        threading.Thread(target=work, name="model-switch", daemon=True).start()
        return True
