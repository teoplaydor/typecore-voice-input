@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating venv with Python 3.12...
    C:\Python312\python.exe -m venv .venv || goto :fail
    call .venv\Scripts\activate.bat
    pip install -r requirements.txt || goto :fail
    pip install pyinstaller || goto :fail
    pip install nvidia-cublas-cu12 nvidia-cudnn-cu12 || echo (cuBLAS/cuDNN wheels skipped — CPU-only build^)
) else (
    call .venv\Scripts\activate.bat
)

if not exist "models\whisper-large-v3-int8\model.bin" (
    echo Baseline model not found. Running prepare_model.py...
    python scripts\prepare_model.py || goto :fail
)

echo Preparing model set (GigaAM v3/v2, Russian Whisper fine-tunes)...
python scripts\prepare_models.py || goto :fail

echo Setting up license-clean audio (LGPL ffmpeg + PyAV stub)...
if not exist "bin\ffmpeg.exe" python scripts\fetch_ffmpeg.py || goto :fail
python -m pip uninstall -y av >nul 2>&1
python -m pip install --no-build-isolation scripts\av_stub || goto :fail
echo Generating THIRD-PARTY-NOTICES.txt...
python scripts\gen_notices.py || goto :fail

echo.
echo === Building portable bundle ===
if exist "release\TypeCore" rmdir /s /q "release\TypeCore"
if exist "build" rmdir /s /q "build"

pyinstaller --noconfirm --distpath release build.spec || goto :fail

echo.
echo === Build complete ===
echo Portable folder: release\TypeCore\
echo Launch: release\TypeCore\TypeCore.exe
goto :eof

:fail
echo.
echo *** Build failed. See messages above. ***
exit /b 1
