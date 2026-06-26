"""Write the minimal-build's default typecore.json (no BOM).

The GigaAM-only "min" build ships with unlimited recording (no time cutoff) and
GigaAM v3 preselected. Run after building into release-min/.
"""
from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TARGET = PROJECT_ROOT / "release-min" / "TypeCore" / "typecore.json"

CONFIG = {
    "transcriber": {"active_model": "gigaam-v3"},
    "voice_input": {"max_recording_sec": 0},  # 0 = no time limit
}


def main() -> int:
    if not TARGET.parent.exists():
        print(f"Bundle folder not found: {TARGET.parent} (build first)")
        return 1
    # Plain UTF-8, NO BOM — json.load() chokes on a BOM.
    with open(TARGET, "w", encoding="utf-8") as f:
        json.dump(CONFIG, f, indent=2, ensure_ascii=False)
    print(f"Wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
