"""Portable JSON config that lives next to the exe."""
from __future__ import annotations

import json
from copy import deepcopy
from threading import Lock
from typing import Any

from core.logger import get_logger
from core.paths import config_path


log = get_logger(__name__)


DEFAULT_CONFIG: dict[str, Any] = {
    "ui": {
        "overlay": True,
    },
    "transcriber": {
        "active_model": "gigaam-v3",     # id from core/models.py; switchable from the tray
        "language": "ru",                # faster-whisper models only
        "device": "auto",                # auto | cuda | cpu (faster-whisper)
        "compute_type": "auto",          # auto | int8 | int8_float16 | float16 | float32
        "beam_size": 5,
        "vad_filter": True,
        "initial_prompt": "",
    },
    "voice_input": {
        "enabled": True,
        "sample_rate": 16000,
        "silence_duration_sec": 3.5,      # базовая пауза для остановки
        "silence_complete_sec": 2.6,      # фраза закончена (".!?") — стоп быстрее
        "silence_continuation_sec": 7.0,  # оборвал на союзе/предлоге/запятой — ждём дольше
        "silence_incomplete_sec": 4.5,    # незаконченная фраза — средняя пауза
        "min_recording_sec": 0.5,
        "min_speech_sec": 3.0,
        "max_recording_sec": 0,           # 0 = без лимита (стоп только по паузе/хоткею)
        "incremental_finalize": True,     # фоновая финализация кусков при длинной записи
        "initial_silence_timeout_sec": 6.0,
        "live_preview": True,
        "partial_interval_sec": 2.2,
        "min_partial_audio_sec": 1.5,
        "auto_enter": True,
        "hold_activate": True,            # старт по удержанию ЛКМ (long-press)
        "hold_activate_ms": 1000,         # сколько держать (мс)
        "hold_require_textfield": True,   # только при наличии текстовой каретки
        "hold_move_tolerance_px": 8,      # сдвиг мыши, отменяющий удержание
    },
    "record_signal": {
        # NB: do NOT use the key "enabled" here — module_loader treats <module>.enabled
        # as the "load this module at all" gate. The feature on/off flag is "active".
        "active": False,
        # Key/chord pressed once when recording starts and once when it ends.
        # Handy for Discord (e.g. toggle-mute "ctrl+shift+m") so dictation isn't
        # broadcast to a voice channel. Spec: "f13" | "ctrl+shift+m" | ...
        "key": "ctrl+shift+m",
    },
    "file_transcribe": {
        "enabled": True,
        "extensions": [".mp3", ".wav", ".m4a", ".flac", ".ogg",
                       ".opus", ".aac", ".wma",
                       ".mp4", ".mkv", ".webm", ".mov", ".avi"],
        "chunk_duration_sec": 600,       # 10 min — keeps RAM bounded
        "include_timestamps": False,
        "context_menu_enabled": False,   # opt-in: user toggles from tray
        "context_menu_label": "Распознать речь (TypeCore)",
    },
}


class Config:
    def __init__(self) -> None:
        self._lock = Lock()
        self._data: dict[str, Any] = deepcopy(DEFAULT_CONFIG)
        self.load()

    def load(self) -> None:
        path = config_path()
        if not path.exists():
            self.save()
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            with self._lock:
                _deep_update(self._data, loaded)
            log.info("Loaded config from %s", path)
        except Exception as e:
            log.exception("Failed to load config, using defaults: %s", e)

    def save(self) -> None:
        path = config_path()
        try:
            with self._lock:
                snapshot = deepcopy(self._data)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2, ensure_ascii=False)
        except Exception as e:
            log.exception("Failed to save config: %s", e)

    def get(self, *keys: str, default: Any = None) -> Any:
        with self._lock:
            node: Any = self._data
            for k in keys:
                if not isinstance(node, dict) or k not in node:
                    return default
                node = node[k]
            return deepcopy(node)

    def section(self, name: str) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._data.get(name, {}))

    def set(self, *keys: str, value: Any) -> None:
        """Set a nested key and persist immediately. Last positional arg-style:

            cfg.set("voice_input", "auto_enter", value=True)
        """
        if not keys:
            raise ValueError("set() requires at least one key")
        with self._lock:
            node: Any = self._data
            for k in keys[:-1]:
                if k not in node or not isinstance(node[k], dict):
                    node[k] = {}
                node = node[k]
            node[keys[-1]] = value
        self.save()


def _deep_update(target: dict[str, Any], src: dict[str, Any]) -> None:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(target.get(k), dict):
            _deep_update(target[k], v)
        else:
            target[k] = v
