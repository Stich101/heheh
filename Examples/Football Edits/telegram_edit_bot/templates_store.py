"""
Video shablonlari (temp) boshqaruvi.
- Har bir shablon: menyu nomi + ko'rinish turi (text yoki png) + theme rangi.
  * text: sarlavhada "Ranking the best" va "Edits" orasidagi so'z (theme rangida).
  * png: shu joyga logos papkasidagi PNG logo qo'yiladi.
- Theme rangi faqat sarlavhaning o'rtadagi so'ziga qo'llanadi; boshqa barcha
  yozuvlar (Edits, ranklar, Song, nevinranks) oq bo'ladi.
- Shablonlar templates.json faylida saqlanadi. Default: football (qizil).
- CMD oynada menyu chiqarib tanlash va yangi shablon qo'shish shu yerda.
"""
import json
import os
import re
import threading

import config
from config import BASE_DIR
import console

TEMPLATES_FILE = os.path.join(BASE_DIR, "templates.json")

# Ingliz tilidagi rang nomlari -> MLT rang kodi (#AARRGGBB)
COLOR_NAMES = {
    "yellow": "#fff4ed0b",
    "gold": "#ffffd700",
    "red": "#ffe3242b",
    "crimson": "#ffdc143c",
    "orange": "#ffff8c00",
    "blue": "#ff2b7bff",
    "navy": "#ff001f7f",
    "cyan": "#ff00e5ff",
    "teal": "#ff008080",
    "green": "#ff2ecc40",
    "lime": "#ff9cff2e",
    "purple": "#ff9b30ff",
    "violet": "#ffee82ee",
    "pink": "#ffff69b4",
    "magenta": "#ffff00ff",
    "white": "#ffffffff",
    "black": "#ff000000",
    "gray": "#ff9e9e9e",
    "grey": "#ff9e9e9e",
    "silver": "#ffd9d9d9",
    "brown": "#ff8b4513",
    "bronze": "#ffd8934a",
}

# Default temp: "Ranking the best FOOTBALL Edits" (football qizil rangda).
DEFAULT_TEMPLATE = {
    "name": "football",
    "mode": "text",
    "text": "Football",
    "theme": "red",
    "colour": COLOR_NAMES["red"],
}

_lock = threading.Lock()
_current: dict | None = None


def load_templates() -> list[dict]:
    """Shablonlarni o'qiydi. Ro'yxat bo'sh bo'lsa default football qo'shiladi."""
    templates: list[dict] = []
    if os.path.exists(TEMPLATES_FILE):
        try:
            with open(TEMPLATES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                templates = data
        except (json.JSONDecodeError, OSError):
            print("⚠️ templates.json o'qib bo'lmadi, default shablondan boshlanadi.")

    if not templates:
        templates = [dict(DEFAULT_TEMPLATE)]
        save_templates(templates)
    return templates


def save_templates(templates: list[dict]) -> None:
    with open(TEMPLATES_FILE, "w", encoding="utf-8") as f:
        json.dump(templates, f, ensure_ascii=False, indent=2)


def _resolve_colour(raw: str) -> str | None:
    value = (raw or "").strip().lower()
    if not value:
        return None
    if value in COLOR_NAMES:
        return COLOR_NAMES[value]
    hex_match = re.fullmatch(r"#?([0-9a-f]{6}|[0-9a-f]{8})", value)
    if hex_match:
        digits = hex_match.group(1)
        if len(digits) == 6:
            digits = "ff" + digits
        return f"#{digits}"
    return None


def _ask_colour() -> tuple[str, str]:
    while True:
        raw_colour = console.ask(
            "Add theme (rang inglizcha: red, blue, gray, purple... yoki hex #RRGGBB). "
            "Rang sarlavhadagi so'zga qo'llanadi: "
        )
        colour = _resolve_colour(raw_colour)
        if colour:
            return raw_colour.strip().lower(), colour
        available = ", ".join(sorted(set(COLOR_NAMES) - {"grey"}))
        print(f"⚠️ Rang tushunilmadi. Variantlar: {available}")


def _list_logo_pngs() -> list[str]:
    folder = config.LOGOS_FOLDER
    os.makedirs(folder, exist_ok=True)
    return sorted(
        f for f in os.listdir(folder) if f.lower().endswith(".png")
    )


def _ask_logo() -> str | None:
    pngs = _list_logo_pngs()
    if not pngs:
        print(f"⚠️ '{config.LOGOS_FOLDER}' papkasi bo'sh. PNG logolarni shu papkaga tashlab, qaytadan urinib ko'ring.")
        return None
    print("\nlogos papkasidagi PNG fayllar:")
    for i, name in enumerate(pngs, start=1):
        print(f"{i}. {name}")
    while True:
        answer = console.ask("PNG raqamini kiriting va Enter bosing: ")
        if answer.isdigit() and 1 <= int(answer) <= len(pngs):
            return pngs[int(answer) - 1]
        print(f"⚠️ 1 dan {len(pngs)} gacha raqam kiriting.")


def _add_new_template(templates: list[dict]) -> dict | None:
    while True:
        name = console.ask("\nTemp nomini nima qo'yay? (menyuda shu nom chiqadi): ")
        if name:
            break
        print("⚠️ Nom bo'sh bo'lmasin.")

    while True:
        print("\nKo'rinish turini tanlang:")
        print("1. Text")
        print("2. PNG (logos papkasidagi logo)")
        mode_answer = console.ask("Raqamni kiriting va Enter bosing: ")
        if mode_answer in ("1", "2"):
            break
        print("⚠️ 1 yoki 2 kiriting.")

    if mode_answer == "1":
        while True:
            text = console.ask("Type your edits (Ranking the best ___ Edits): ")
            if text:
                break
            print("⚠️ Matn bo'sh bo'lmasin.")
        theme, colour = _ask_colour()
        template = {"name": name, "mode": "text", "text": text, "theme": theme, "colour": colour}
    else:
        logo = _ask_logo()
        if not logo:
            return None
        theme, colour = _ask_colour()
        template = {"name": name, "mode": "png", "logo": logo, "theme": theme, "colour": colour}

    templates.append(template)
    save_templates(templates)
    print(f"✅ Yangi shablon qo'shildi: {name} ({template['mode']}, {template['theme']})")
    return template


def _template_label(t: dict) -> str:
    if t.get("mode") == "png":
        return f"{t['name']}  [png: {t.get('logo', '?')} | {t.get('theme', '')}]"
    return f"{t['name']}  [text: {t.get('text', t['name'])} | {t.get('theme', '')}]"


def choose_template() -> dict | None:
    """CMD oynada shablon menyusini chiqarib, tanlanganini joriy qiladi."""
    global _current
    with _lock:
        while True:
            templates = load_templates()
            print("\n" + "=" * 46)
            print("          TEMP (shablon) tanlang")
            print("=" * 46)
            for i, t in enumerate(templates, start=1):
                print(f"  {i}. {_template_label(t)}")
            add_option = len(templates) + 1
            print(f"  {add_option}. Add new temp")
            print("-" * 46)

            answer = console.ask("Raqamni kiriting va Enter bosing: ")
            if answer.isdigit():
                num = int(answer)
                if 1 <= num <= len(templates):
                    chosen = templates[num - 1]
                    if chosen.get("mode") == "png":
                        logo_path = os.path.join(config.LOGOS_FOLDER, chosen.get("logo", ""))
                        if not os.path.exists(logo_path):
                            print(f"⚠️ Logo topilmadi: {logo_path}. Faylni logos papkasiga qaytaring yoki boshqa temp tanlang.")
                            continue
                    _current = chosen
                    break
                if num == add_option:
                    created = _add_new_template(templates)
                    if created is None:
                        continue
                    _current = created
                    break
            print(f"⚠️ 1 dan {add_option} gacha raqam kiriting.")

        print(f"🎨 Joriy temp: {_template_label(_current)}")
        print("ℹ️ Shablonni istalgan payt o'zgartirish uchun cmd oynaga 'temp' deb yozing.\n")
        return _current


def get_current() -> dict:
    with _lock:
        if _current is None:
            return dict(DEFAULT_TEMPLATE)
        return dict(_current)
