@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo venv not found. Run build.bat once first to set it up.
    exit /b 1
)
call .venv\Scripts\activate.bat

if not exist "models\gigaam-v3-onnx" (
    echo GigaAM v3 model not found. Running prepare_models.py...
    python scripts\prepare_models.py --only gigaam-v3 || goto :fail
)

echo Setting up license-clean audio (LGPL ffmpeg + PyAV stub)...
if not exist "bin\ffmpeg.exe" python scripts\fetch_ffmpeg.py || goto :fail
python -m pip install --no-build-isolation scripts\av_stub >nul 2>&1
if not exist "THIRD-PARTY-NOTICES.txt" python scripts\gen_notices.py || goto :fail

echo.
echo === Building MINIMAL portable bundle (GigaAM v3 only, no GPU stack) ===
if exist "release-min\TypeCore" rmdir /s /q "release-min\TypeCore"
if exist "build-min" rmdir /s /q "build-min"

pyinstaller --noconfirm --distpath release-min --workpath build-min build_min.spec || goto :fail

echo Writing unlimited-recording config...
python scripts\write_min_config.py || goto :fail

echo.
echo === Build complete ===
echo Portable folder: release-min\TypeCore\
echo Launch: release-min\TypeCore\TypeCore.exe
goto :eof

:fail
echo.
echo *** Build failed. See messages above. ***
exit /b 1
