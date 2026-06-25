@echo off
setlocal

REM Build a single-file Windows EXE for MinerU PDF Preflight.
REM Run this file on Windows, inside the project directory.

cd /d "%~dp0"

echo Current directory: %CD%

echo Checking Python...
where py >nul 2>nul
if %errorlevel%==0 (
    set PY_CMD=py -3
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set PY_CMD=python
    ) else (
        echo.
        echo ERROR: Python was not found on this computer.
        echo You need Python installed locally, or use the GitHub Actions method in BUILD_WITHOUT_INSTALL.md.
        echo.
        pause
        exit /b 1
    )
)

if not exist app.py (
    echo.
    echo ERROR: app.py not found. Please run this BAT inside the project folder.
    echo.
    pause
    exit /b 1
)

if not exist .venv (
    echo Creating virtual environment...
    %PY_CMD% -m venv .venv
    if errorlevel 1 goto build_failed
)

call .venv\Scripts\activate.bat
if errorlevel 1 goto build_failed

echo Installing dependencies...
python -m pip install --upgrade pip
if errorlevel 1 goto build_failed
python -m pip install -r requirements.txt
if errorlevel 1 goto build_failed
python -m pip install pyinstaller
if errorlevel 1 goto build_failed

echo Building EXE...
python -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --windowed ^
  --name MinerU_PDF_Preflight ^
  app.py

if errorlevel 1 goto build_failed

echo.
echo Build complete: dist\MinerU_PDF_Preflight.exe
echo.
pause
exit /b 0

:build_failed
echo.
echo Build failed.
echo See the messages above for the exact error.
echo.
pause
exit /b 1
