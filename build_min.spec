# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the MINIMAL TypeCore build (GigaAM v3 only, no GPU stack).

Same app, but stripped for size/portability:
  - Only the gigaam-v3-onnx model is bundled (no Whisper models).
  - The ~1.9 GB of NVIDIA CUDA DLLs (cuBLAS/cuDNN/NVRTC) are NOT bundled —
    GigaAM runs on CPU via onnxruntime, so nothing needs them.
  - ctranslate2 (CPU-only, ~60 MB) stays: faster-whisper's bundled Silero VAD
    (used for end-of-utterance detection) imports it. No CUDA is loaded.

Keeps the overlay, auto-Enter, and right-click file transcription.
Build:  pyinstaller --noconfirm --distpath release-min --workpath build-min build_min.spec
Output: release-min/TypeCore/
"""
from pathlib import Path
from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)


project_root = Path(SPECPATH)
src_root = project_root / "src"
assets_dir = project_root / "assets"
models_dir = project_root / "models"
icon_path = assets_dir / "icon.ico"


# --- Native libraries (CPU only; no NVIDIA DLLs) ---------------------------

binaries = []
try:
    binaries += collect_dynamic_libs("ctranslate2")  # CPU-only; needed for VAD import
except Exception:
    pass
try:
    binaries += collect_dynamic_libs("onnxruntime")
except Exception:
    pass


# --- Data: assets, ONLY the GigaAM v3 model, runtime resources -------------

datas = []
if assets_dir.exists():
    datas.append((str(assets_dir), "assets"))

gigaam_v3 = models_dir / "gigaam-v3-onnx"
if gigaam_v3.exists():
    datas.append((str(gigaam_v3), "models/gigaam-v3-onnx"))

# LGPL ffmpeg.exe for file decoding (replaces GPL PyAV/FFmpeg).
_ffmpeg = project_root / "bin" / "ffmpeg.exe"
if _ffmpeg.exists():
    datas.append((str(_ffmpeg), "bin"))
for _doc in ("THIRD-PARTY-NOTICES.txt", "EULA.txt"):
    _p = project_root / _doc
    if _p.exists():
        datas.append((str(_p), "."))

datas += collect_data_files("faster_whisper")  # bundles the Silero VAD assets
try:
    datas += collect_data_files("onnxruntime")
except Exception:
    pass
try:
    datas += collect_data_files("onnx_asr")
except Exception:
    pass
for _pkg in ("onnx-asr", "onnxruntime"):
    try:
        datas += copy_metadata(_pkg)
    except Exception:
        pass

# NOTE: deliberately NO nvidia/*/bin DLL bundling here — that's the GPU stack.


hiddenimports = [
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "pystray._win32",
    "sounddevice",
    "tkinter",
    "tkinter.filedialog",
    "onnxruntime",
    "winreg",
    "multiprocessing.connection",
]
# PyAV ("av") intentionally NOT bundled (it pulls GPL FFmpeg). A stub `av`
# satisfies faster-whisper's import; media decodes via LGPL bin/ffmpeg.exe.
try:
    hiddenimports += collect_submodules("onnxruntime")
except Exception:
    pass
try:
    hiddenimports += collect_submodules("onnx_asr")
except Exception:
    pass
import sys as _sys
_sys.path.insert(0, str(src_root))
try:
    hiddenimports += collect_submodules("modules")
finally:
    _sys.path.pop(0)


a = Analysis(
    [str(src_root / "main.py")],
    pathex=[str(src_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "matplotlib", "scipy", "pandas", "IPython", "notebook",
        "torch", "transformers", "safetensors", "regex",  # build-only deps
    ],
    # LGPL-3.0 relink compliance: ship pynput/pystray as loose, replaceable
    # source modules (not buried in the PYZ archive).
    module_collection_mode={"pynput": "py", "pystray": "py"},
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TypeCore",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon_path) if icon_path.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="TypeCore",
)
