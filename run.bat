@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating venv with Python 3.12...
    C:\Python312\python.exe -m venv .venv || goto :fail
    call .venv\Scripts\activate.bat
    pip install -r requirements.txt || goto :fail
) else (
    call .venv\Scripts\activate.bat
)

if not exist "models\whisper-large-v3-int8\model.bin" (
    echo Model not found. Running prepare_model.py...
    python scripts\prepare_model.py || goto :fail
)

python src\main.py
goto :eof

:fail
echo.
echo *** Setup failed. See messages above. ***
exit /b 1
