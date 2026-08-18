"""
Kliplar holatini (state) xavfsiz saqlagich.
Har bir yangi clip shu ro'yxatga qo'shiladi va JSON faylga yozib boriladi.
"""
import json
import os
from config import BASE_DIR

STATE_FILE = os.path.join(BASE_DIR, "pending_clips.json")
TEMP_STATE_FILE = os.path.join(BASE_DIR, "pending_clips_tmp.json")


def load_pending() -> list:
    """Kutilayotgan kliplarni o'qish."""
    if not os.path.exists(STATE_FILE):
        return []
    
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError:
        # Agar JSON qandaydir sababga ko'ra buzilgan bo'lsa, xato bermay noldan boshlaydi
        print("⚠️ pending_clips.json fayli buzilgan. Yangidan boshlanmoqda.")
        return []


def save_pending(clips: list) -> None:
    """
    Ma'lumotlarni xavfsiz saqlash (Atomic write).
    Oldin vaqtinchalik faylga yozamiz, keyin asosiy faylni ustiga yozamiz.
    Bu yozish vaqtida dastur yopilib qolsa, ma'lumot buzilishini oldini oladi.
    """
    with open(TEMP_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(clips, f, ensure_ascii=False, indent=2)
    
    # Vaqtinchalik faylni asosiy faylga xavfsiz almashtiramiz
    os.replace(TEMP_STATE_FILE, STATE_FILE)


def add_clip(clip_info: dict) -> list:
    """
    Yangi klipni saqlash va hozirgi ro'yxatni qaytarish.
    """
    clips = load_pending()
    clips.append(clip_info)
    save_pending(clips)
    return clips


def clear_pending() -> None:
    """Ro'yxatni tozalash (Video tayyor bo'lgandan keyin chaqiriladi)."""
    save_pending([])