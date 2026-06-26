"""Headless self-test: load every bundled model and report.

Invoked via ``TypeCore.exe --selftest``. Runs without the tray, hotkeys, IPC or
the single-instance guard, so it can validate a frozen build (especially the
onnxruntime/GigaAM packaging) even while another TypeCore instance is running.

Exit code 0 if every present model loads, 1 otherwise.
"""
from __future__ import annotations

import gc
import sys

import numpy as np

from core.config import Config
from core.cuda_bootstrap import add_cuda_dlls_to_path
from core.logger import get_logger, setup_logging
from core.models import all_models
from core.paths import app_dir, resource_dir
from core.transcriber import Transcriber

log = get_logger(__name__)


def run_selftest() -> int:
    setup_logging()
    add_cuda_dlls_to_path()
    try:
        if sys.stdout is not None:
            sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    lines: list[str] = []

    def emit(msg: str) -> None:
        # Windowed (console=False) builds have sys.stdout = None — never rely on
        # print(). Route everything to the log file + an on-disk result file.
        lines.append(msg)
        log.info("selftest: %s", msg)
        if sys.stdout is not None:
            try:
                print(msg)
            except Exception:
                pass

    cfg = Config()
    mgr = Transcriber(config=cfg, app_dir=app_dir(), resource_dir=resource_dir())
    whisper_defaults = cfg.section("transcriber")
    from core.asr import build_engine

    silence = np.zeros(16000, dtype=np.float32)
    all_ok = True
    emit("TypeCore selftest — loading every model:")

    for spec in all_models():
        if not mgr.is_present(spec.id):
            emit(f"  [skip] {spec.id}: files missing")
            continue
        model_dir = str(mgr._resolve_dir(spec.model_dir))  # noqa: SLF001 — internal helper, fine here
        try:
            eng = build_engine(spec, model_dir, whisper_defaults)
            eng.load()
            if eng.is_ready:
                _ = eng.transcribe(silence)
                emit(f"  [ OK ] {spec.id}: {eng.describe()}")
            else:
                all_ok = False
                emit(f"  [FAIL] {spec.id}: {eng.load_error}")
            eng.unload()
            del eng
            gc.collect()
        except Exception as e:
            all_ok = False
            log.exception("selftest %s crashed", spec.id)
            emit(f"  [FAIL] {spec.id}: {e}")

    emit("RESULT: " + ("OK" if all_ok else "FAIL"))

    try:
        (app_dir() / "selftest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        log.exception("failed to write selftest.txt")

    return 0 if all_ok else 1
