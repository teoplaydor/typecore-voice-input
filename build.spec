# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for TypeCore (onedir, portable).

Builds dist/TypeCore/ — a folder containing TypeCore.exe and all dependencies.
The folder is fully portable; the user copies it anywhere and runs the exe.
"""
import site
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


# --- Native libraries -------------------------------------------------------

binaries = []
try:
    binaries += collect_dynamic_libs("ctranslate2")
except Exception:
    pass
# onnxruntime native libs (CPU provider) for the GigaAM backend.
try:
    binaries += collect_dynamic_libs("onnxruntime")
except Exception:
    pass


# --- Data: assets, model, faster-whisper resources -------------------------

datas = []
if assets_dir.exists():
    datas.append((str(assets_dir), "assets"))
if models_dir.exists():
    datas.append((str(models_dir), "models"))
# LGPL ffmpeg.exe for file decoding (replaces GPL PyAV/FFmpeg).
_ffmpeg = project_root / "bin" / "ffmpeg.exe"
if _ffmpeg.exists():
    datas.append((str(_ffmpeg), "bin"))
# License / EULA documents (required to ship the third-party components).
for _doc in ("THIRD-PARTY-NOTICES.txt", "EULA.txt"):
    _p = project_root / _doc
    if _p.exists():
        datas.append((str(_p), "."))
datas += collect_data_files("faster_whisper")
try:
    datas += collect_data_files("onnxruntime")
except Exception:
    pass
try:
    datas += collect_data_files("onnx_asr")
except Exception:
    pass
# onnx_asr reads its own dist metadata at import time (importlib.metadata.version);
# bundle the .dist-info so the frozen build can find it.
for _pkg in ("onnx-asr", "onnxruntime"):
    try:
        datas += copy_metadata(_pkg)
    except Exception:
        pass


# --- NVIDIA CUDA runtime DLLs (cuBLAS, cuDNN, NVRTC) -----------------------
# Pip wheels install them in site-packages/nvidia/<lib>/bin/. Bundle the whole
# bin/ folder so cuda_bootstrap.add_cuda_dlls_to_path() can find them at runtime.

for sp in site.getsitepackages():
    nvidia_root = Path(sp) / "nvidia"
    if not nvidia_root.exists():
        continue
    for bin_dir in nvidia_root.rglob("bin"):
        if not bin_dir.is_dir():
            continue
        rel_target = bin_dir.relative_to(Path(sp))
        datas.append((str(bin_dir), str(rel_target)))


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
# NB: PyAV ("av") is intentionally NOT bundled — it pulls GPL FFmpeg. A tiny
# stub `av` (scripts/av_stub) satisfies faster-whisper's import; media is
# decoded via the bundled LGPL bin/ffmpeg.exe (core.audio_decode).
try:
    hiddenimports += collect_submodules("onnxruntime")
except Exception:
    pass
try:
    hiddenimports += collect_submodules("onnx_asr")
except Exception:
    pass
# Modules are discovered dynamically at runtime via pkgutil.iter_modules,
# so they must be explicitly pulled in here.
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
    # source modules (not buried in the PYZ archive) so a user can substitute a
    # modified, interface-compatible version.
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
