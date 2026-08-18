REM RankForge
REM Windows launcher. Run from the project root.
@echo off
setlocal

cd /d "%~dp0"

echo ============================================
echo  RankForge - Windows launcher
echo ============================================

if not exist ".venv" (
    echo [setup] Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [error] Failed to create virtual environment. Is Python 3.9+ installed?
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"

echo [setup] Installing requirements (first run only, then fast)...
python -m pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo [warn] pip install reported errors - continuing anyway.
)

if not exist ".env" (
    echo [error] Missing .env. Copy .env.example to .env and fill in credentials.
    pause
    exit /b 1
)

echo [start] Launching RankForge...
python -m rankforge.main

echo.
echo [done] RankForge exited with code %ERRORLEVEL%
pause
endlocal
