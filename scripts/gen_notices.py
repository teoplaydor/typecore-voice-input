"""Generate THIRD-PARTY-NOTICES.txt for the shippable bundle.

Collects the verbatim license text + copyright for every bundled component:
  - the ASR models that are kept in the registry (MIT / Apache-2.0),
  - every bundled Python distribution (license text pulled from its dist-info),
  - the full LGPL-3.0 + GPL-3.0 texts for the copyleft deps (pynput, pystray),
  - an LGPL/FFmpeg note.

Run after the venv is set up:
    .venv\\Scripts\\python.exe scripts\\gen_notices.py
Writes THIRD-PARTY-NOTICES.txt at the project root (bundled by the .spec).
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import importlib.metadata as im

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "scripts" / "_license_cache"
OUT = ROOT / "THIRD-PARTY-NOTICES.txt"

# Build-only / non-shipped distributions to skip.
SKIP = {
    "torch", "transformers", "safetensors", "regex", "pyinstaller",
    "pyinstaller-hooks-contrib", "pip", "setuptools", "wheel", "altgraph",
    "pefile", "pywin32-ctypes", "tokenizers",  # tokenizers ships only if transformers does
    "av",  # our PyAV stub, not a third-party component
    # torch-ecosystem transitive deps (build-only, not bundled in the app):
    "sympy", "mpmath", "networkx", "jinja2", "markupsafe", "fsspec",
}

# Canonical license texts to fetch (and cache) for copyleft / Apache deps.
_SPDX = "https://raw.githubusercontent.com/spdx/license-list-data/main/text"
CANON = {
    "LGPL-3.0": f"{_SPDX}/LGPL-3.0-only.txt",
    "GPL-3.0": f"{_SPDX}/GPL-3.0-only.txt",
    "Apache-2.0": f"{_SPDX}/Apache-2.0.txt",
}

MIT_TEMPLATE = """MIT License

Copyright (c) {holder}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""

# Models kept in the sellable build: (name, license, holder/notice, source URL)
MODELS = [
    ("GigaAM v3 (e2e-rnnt) — Sber", "MIT", "2024 GigaChat Team",
     "https://huggingface.co/istupakov/gigaam-v3-onnx (upstream: salute-developers/GigaAM)"),
    ("GigaAM v2 (rnnt) — Sber", "MIT", "2024 GigaChat Team",
     "https://huggingface.co/istupakov/gigaam-v2-onnx"),
    ("Whisper large-v3-turbo Russian — dvislobokov", "MIT", "dvislobokov",
     "https://huggingface.co/dvislobokov/faster-whisper-large-v3-turbo-russian"),
    ("Whisper Podlodka turbo — bond005", "Apache-2.0", "bond005 (Ivan Bondarenko)",
     "https://huggingface.co/bond005/whisper-podlodka-turbo"),
    ("Whisper large-v3 — OpenAI (Systran CT2)", "MIT", "2022 OpenAI",
     "https://huggingface.co/Systran/faster-whisper-large-v3"),
]


def fetch_canon(name: str, url: str) -> str | None:
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f"{name}.txt"
    if cached.exists():
        return cached.read_text(encoding="utf-8", errors="replace")
    try:
        import urllib.request
        with urllib.request.urlopen(url, timeout=20) as r:  # nosec
            text = r.read().decode("utf-8", errors="replace")
        cached.write_text(text, encoding="utf-8")
        return text
    except Exception as e:
        print(f"  ! could not fetch {name}: {e}")
        return None


def dist_license_text(dist: im.Distribution) -> str:
    """Best-effort verbatim license text from a distribution's dist-info."""
    chunks: list[str] = []
    base = dist._path if hasattr(dist, "_path") else None  # type: ignore[attr-defined]
    if base and Path(base).is_dir():
        for f in sorted(Path(base).iterdir()):
            if f.is_file() and any(
                f.name.upper().startswith(p)
                for p in ("LICENSE", "COPYING", "NOTICE", "AUTHORS")
            ):
                try:
                    chunks.append(f"--- {f.name} ---\n" + f.read_text(encoding="utf-8", errors="replace").strip())
                except Exception:
                    pass
    if chunks:
        return "\n\n".join(chunks)
    # fallback to metadata
    meta = dist.metadata
    lic = meta.get("License") or ""
    classifiers = [v for k, v in meta.items() if k == "Classifier" and "License" in v]
    txt = (lic.strip() + "\n" + "\n".join(classifiers)).strip()
    return txt or "(license text not embedded in package metadata; see project homepage)"


def main() -> int:
    parts: list[str] = []
    parts.append("THIRD-PARTY NOTICES — TypeCore\n" + "=" * 60)
    parts.append(
        "TypeCore bundles the third-party components listed below, each under "
        "its own license. The full license text and copyright notice for each "
        "is reproduced here as required.\n")

    # --- Models -------------------------------------------------------------
    parts.append("\n" + "#" * 60 + "\n# SPEECH-RECOGNITION MODELS\n" + "#" * 60)
    apache = None
    for name, lic, holder, url in MODELS:
        parts.append(f"\n### {name}\nLicense: {lic}\nSource: {url}")
        if lic == "MIT":
            parts.append(MIT_TEMPLATE.format(holder=holder))
        elif lic == "Apache-2.0":
            if apache is None:
                apache = fetch_canon("Apache-2.0", CANON["Apache-2.0"]) or "(Apache-2.0 text: https://www.apache.org/licenses/LICENSE-2.0.txt)"
            parts.append(f"Copyright (c) {holder}\n\n" + apache)

    # --- Dependencies -------------------------------------------------------
    parts.append("\n\n" + "#" * 60 + "\n# PYTHON DEPENDENCIES\n" + "#" * 60)
    dists = sorted(im.distributions(), key=lambda d: (d.metadata.get("Name") or "").lower())
    seen = set()
    for d in dists:
        nm = (d.metadata.get("Name") or "").strip()
        key = nm.lower()
        if not nm or key in seen or key in SKIP:
            continue
        seen.add(key)
        ver = d.version
        parts.append(f"\n### {nm} {ver}\n{dist_license_text(d)}")

    # --- Copyleft full texts ------------------------------------------------
    parts.append("\n\n" + "#" * 60 + "\n# COPYLEFT LIBRARIES (pynput, pystray)\n" + "#" * 60)
    parts.append(
        "\nTypeCore uses pynput and pystray under the GNU LGPL version 3.0. "
        "They are shipped UNMODIFIED as separate, replaceable Python modules in "
        "the _internal folder; you may replace them with a modified, "
        "interface-compatible version and re-run the application. Source code at "
        "the shipped versions: https://github.com/moses-palmer/pynput (1.7.7) and "
        "https://github.com/moses-palmer/pystray (0.19.5). The full LGPL-3.0 and "
        "GPL-3.0 license texts follow.\n")
    for nm in ("LGPL-3.0", "GPL-3.0"):
        txt = fetch_canon(nm, CANON[nm])
        parts.append(f"\n--- GNU {nm} ---\n" + (txt or f"(see https://www.gnu.org/licenses/{nm.lower()}.txt)"))

    # --- FFmpeg note --------------------------------------------------------
    parts.append("\n\n" + "#" * 60 + "\n# FFmpeg (via PyAV)\n" + "#" * 60)
    parts.append(
        "\nAudio decoding uses FFmpeg through the PyAV library. The FFmpeg "
        "libraries shipped with TypeCore are built under the GNU LGPL (version 3 "
        "or later) and contain no GPL-only components (no libx264/libx265). "
        "FFmpeg source: https://ffmpeg.org/ . The LGPL/GPL texts above apply.")

    OUT.write_text("\n".join(parts) + "\n", encoding="utf-8")
    size_kb = OUT.stat().st_size / 1024
    print(f"Wrote {OUT} ({size_kb:.0f} KB, {len(seen)} dependencies + {len(MODELS)} models)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
