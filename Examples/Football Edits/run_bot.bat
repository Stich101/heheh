@echo off
setlocal
cd /d "%~dp0\telegram_edit_bot"
echo.
echo Starting Telegram Ranking Edit Bot...

rem Kerakli kutubxonalar (masalan Pillow) yo'q bo'lsa, avtomatik o'rnatiladi.
python -c "import PIL, telethon, groq, dotenv, yt_dlp, imageio_ffmpeg" >nul 2>&1
if ERRORLEVEL 1 (
    echo Kerakli kutubxonalar o'rnatilmoqda...
    python -m pip install -r requirements.txt
)

python main.py
if ERRORLEVEL 1 (
    echo.
    echo Bot exited with an error. Press any key to close.
    pause >nul
) else (
    echo.
    echo Bot finished successfully. Press any key to close.
    pause >nul
)
endlocal
