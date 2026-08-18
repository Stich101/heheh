"""
Barcha sozlamalar shu yerdan, .env fayldan o'qiladi.
Hech qanday kalit/token to'g'ridan-to'g'ri kodga yozilmaydi.
Shuningdek, loyiha ishlashi uchun kerak bo'ladigan barcha papkalar avtomatik yaratiladi.
"""
import os
import shutil
import sys

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
if os.path.exists(ENV_PATH):
    load_dotenv(ENV_PATH)


def _ask_input(prompt: str, default: str | None = None) -> str:
    try:
        answer = input(prompt).strip()
    except EOFError:
        answer = ""
    if answer:
        return answer
    if default is not None:
        return default
    raise RuntimeError("⚠️ Input kerak, lekin hech nima kiritilmadi.")


def _require(name: str, prompt: str | None = None) -> str:
    val = os.environ.get(name)
    if val:
        return val
    if prompt is not None:
        return _ask_input(f"{prompt} ")
    raise RuntimeError(
        f"❌ '{name}' topilmadi. {ENV_PATH} ichini tekshiring "
        "yoki u faylni yarating, yoki zarur qiymatni atrof-muhitga qo'shing."
    )


# --- Telegram API Sozlamalari ---
API_ID = int(_require("TELEGRAM_API_ID", prompt="TELEGRAM_API_ID ni kiriting:"))
API_HASH = _require("TELEGRAM_API_HASH", prompt="TELEGRAM_API_HASH ni kiriting:")
TARGET_GROUP = _require("TELEGRAM_TARGET_GROUP", prompt="Kuzatiladigan Telegram guruh yoki kanal yo'lini kiriting:")

# --- AI va API Kalitlar ---
GROQ_API_KEY = _require("GROQ_API_KEY", prompt="GROQ_API_KEY ni kiriting:")
AUDD_API_TOKEN = _require("AUDD_API_TOKEN", prompt="AUDD_API_TOKEN ni kiriting:")

# --- Asosiy Yo'llar (Paths) ---
# Loyiha ishlashi uchun kerakli barcha papkalar ro'yxati
REQUIRED_FOLDERS = [
    "Downloads",
    "Finished",
    "Assets",
    "emoji",
    "fonts",
    "template",
    "temp",
    "logs",
    "logos"
]

# Dastur ishga tushganda papkalarni tekshirish va yaratish
for folder in REQUIRED_FOLDERS:
    folder_path = os.path.join(BASE_DIR, folder)
    os.makedirs(folder_path, exist_ok=True)

# Bot ichida ko'p ishlatiladigan maxsus papkalar
DOWNLOAD_FOLDER = os.path.join(BASE_DIR, "Downloads")
OUTPUT_FOLDER = os.path.join(BASE_DIR, "Finished")
TEMP_FOLDER = os.path.join(BASE_DIR, "temp")
LOGS_FOLDER = os.path.join(BASE_DIR, "logs")
# PNG logolar papkasi: temp uchun ishlatiladigan logo PNG fayllarni shu yerga tashlang.
LOGOS_FOLDER = os.path.join(BASE_DIR, "logos")

# Assets papkasi: intro/outro audiolar shu yerda turadi.
ASSETS_FOLDER = os.path.join(BASE_DIR, "Assets")


def _find_asset(*names: str) -> str | None:
    """Assets papkasidan faylni topadi (bo'shliq/pastki chiziq farqiga qaramaydi)."""
    if not os.path.isdir(ASSETS_FOLDER):
        return None
    files = os.listdir(ASSETS_FOLDER)
    existing = {f.lower().replace(" ", "_"): f for f in files}
    for name in names:
        key = name.lower().replace(" ", "_")
        if key in existing:
            return os.path.join(ASSETS_FOLDER, existing[key])
    # Fayl nomi ozgina boshqacha bo'lsa ham topilsin (masalan "subscribe.mp3").
    for name in names:
        stem = os.path.splitext(name)[0].lower().replace(" ", "_").split("_")[0]
        for key, original in existing.items():
            if stem and key.startswith(stem):
                return os.path.join(ASSETS_FOLDER, original)
    return None


# Video boshida yangraydigan audiolar va oxirida yangraydigan audio.
INTRO_TITLE_AUDIO = _find_asset("ranking the best football edits.mp3")
INTRO_DING_AUDIO = _find_asset("ding-sound-effect_2.mp3", "ding.mp3")
OUTRO_AUDIO = _find_asset("subscribe for more.mp3")

# Shotcut o'rnatilgan papka va melt yo'li
# (MLT shablon fayli keremas — bot .mlt ni o'zi noldan quradi)
MELT_NAME = "melt.exe" if sys.platform.startswith("win") else "melt"
_melt_on_path = shutil.which(MELT_NAME) or shutil.which("melt")

SHOTCUT_FOLDER = os.environ.get("SHOTCUT_FOLDER")
if not SHOTCUT_FOLDER:
    if _melt_on_path:
        SHOTCUT_FOLDER = os.path.dirname(_melt_on_path)
    else:
        SHOTCUT_FOLDER = _ask_input(
            "SHOTCUT_FOLDER ni kiriting (Enter bosilsa default: C:\\Program Files\\Shotcut): ",
            default=r"C:\Program Files\Shotcut",
        )
MELT_EXE = os.path.join(SHOTCUT_FOLDER, MELT_NAME)

# Emoji rasmlari papkasi (.env da bo'lmasa, asosiy papkadagi 'emoji' ishlatiladi)
EMOJI_FOLDER = os.environ.get("EMOJI_FOLDER", os.path.join(BASE_DIR, "emoji"))

# Har bir "top" partiyasi uchun nechta klip yig'ish kerakligi
CLIPS_PER_BATCH = 3
