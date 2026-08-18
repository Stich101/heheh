"""
Emoji bilan ishlash.
Emojilar iOS emoji PNG pack'idan olinadi (default system emoji ishlatilmaydi).
melt.exe dynamictext orqali rangli emoji chiza olmagani uchun, emoji PNG
sifatida comment matni bilan bitta overlay rasmga birga chiziladi.
"""
import os
import re

import config
from PIL import Image, ImageDraw, ImageFont

# Agar iOS pack'da emoji topilmasa, zaxira sifatida system color emoji fonti.
EMOJI_FONT_CANDIDATES = [
    "/System/Library/Fonts/Apple Color Emoji.ttc",  # macOS
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",  # Linux
    "/usr/share/fonts/noto/NotoColorEmoji.ttf",
]

EMOJI_ALIAS_OVERRIDES: dict[str, str] = {
    ":fireemoji:": "🔥",
    ":fire:": "🔥",
    ":tuff:": "🔥",
    ":hundred:": "💯",
    ":100:": "💯",
    ":cold:": "🥶",
    ":nuke:": "💥",
    ":dope:": "🗿",
    ":think:": "🤔",
    ":cry:": "😭",
}

# Ruxsat etilgan emojilar (iOS pack ichida PNG'si bor emojilar).
ALLOWED_EMOJIS = "✅ 🤡 🥶 🤯 😂 🔥 💯 😭 🗿 🤫 💀 ☠️ 🤔 🥀 🥹"
ALLOWED_EMOJI_LIST = ALLOWED_EMOJIS.split()

EMOJI_SIZE = 128
EMOJI_PAD = 8

_EMOJI_RANGE_PATTERN = re.compile(
    "["
    "\U0001F000-\U0001FAFF"
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U00002600-\U000027BF"
    "\U0001F900-\U0001F9FF"
    "\U00002B00-\U00002BFF"
    "\U00002E50-\U00002E7F"
    "\U00002700-\U000027BF"
    "\u2600-\u27BF"
    "\U0000FE0F"
    "\u200D"
    "]"
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# iOS emoji PNG papkalari (birinchi topilgani ishlatiladi).
IOS_EMOJI_DIR_CANDIDATES = [
    os.environ.get("IOS_EMOJI_FOLDER", ""),
    os.path.join(config.EMOJI_FOLDER, "ios"),
    config.EMOJI_FOLDER,
    os.path.join(BASE_DIR, "emoji", "ios"),
    os.path.join(os.path.dirname(BASE_DIR), "EMOJI PACK IOS"),
]

_ios_index_cache: dict[str, str] | None = None


def _emoji_codepoints(emoji: str, keep_variation: bool) -> list[str]:
    codes = []
    for ch in emoji:
        if not keep_variation and ch in ("\ufe0f", "\u200d"):
            continue
        codes.append(f"{ord(ch):x}")
    return codes


def _build_ios_index() -> dict[str, str]:
    """iOS pack fayllarini codepoint kaliti bo'yicha indekslaydi.

    Fayl nomlari: 'fire_1f525.png', 'skull-and-crossbones_2620-fe0f.png'.
    Kalit sifatida '_' dan keyingi codepoint qismi ishlatiladi.
    """
    index: dict[str, str] = {}
    for folder in IOS_EMOJI_DIR_CANDIDATES:
        if not folder or not os.path.isdir(folder):
            continue
        for root, _dirs, files in os.walk(folder):
            for name in files:
                if not name.lower().endswith(".png"):
                    continue
                stem = os.path.splitext(name)[0]
                key = stem.rsplit("_", 1)[-1].lower()
                if not re.fullmatch(r"[0-9a-f]{2,6}(-[0-9a-f]{2,6})*", key):
                    continue
                index.setdefault(key, os.path.join(root, name))
    return index


def _ios_index() -> dict[str, str]:
    global _ios_index_cache
    if _ios_index_cache is None:
        _ios_index_cache = _build_ios_index()
    return _ios_index_cache


def find_ios_emoji_png(emoji: str) -> str | None:
    """Emoji uchun iOS pack ichidan PNG yo'lini qaytaradi (topilmasa None)."""
    if not emoji:
        return None
    index = _ios_index()
    for keep_variation in (True, False):
        codes = _emoji_codepoints(emoji, keep_variation)
        if not codes:
            continue
        for key in ("-".join(codes), "_".join(codes)):
            path = index.get(key.lower())
            if path and os.path.exists(path):
                return path
        # Faqat birinchi codepoint bo'yicha ham urinib ko'ramiz (☠️ -> 2620).
        path = index.get(codes[0])
        if path and os.path.exists(path):
            return path
    return None


def normalize_emoji_aliases(text: str) -> str:
    normalized = text
    for alias, emoji in EMOJI_ALIAS_OVERRIDES.items():
        normalized = normalized.replace(alias, emoji)
    return normalized


def normalize_comment_spaces(text: str) -> str:
    """So'zlar orasidagi ortiqcha bo'shliqlarni bitta bo'shliqqa keltiradi."""
    if not text:
        return ""
    return re.sub(r"[ \t]+", " ", text).strip()


def extract_emoji(text: str) -> str | None:
    """Matn ichidan birinchi ruxsat etilgan/system emojini topib qaytaradi."""
    if not text:
        return None
    # Avval ruxsat etilgan emojilarni qidiramiz
    for emoji in ALLOWED_EMOJI_LIST:
        if emoji in text:
            return emoji
    # Bo'lmasa, umumiy emoji range'idan bittasini topamiz
    match = _EMOJI_RANGE_PATTERN.search(text)
    if match:
        return match.group(0)
    return None


def split_comment_and_emoji(raw_comment: str) -> tuple[str, str | None]:
    """Commentdan emojini ajratadi. Qaytaradi: (text, emoji)."""
    normalized = normalize_emoji_aliases(raw_comment)
    normalized = normalize_comment_spaces(normalized)

    emoji = extract_emoji(normalized)

    # Emojini matndan olib tashlaymiz (PNG sifatida alohida qo'yiladi).
    text = normalized
    if emoji:
        text = text.replace(emoji, " ")
        text = _EMOJI_RANGE_PATTERN.sub(" ", text)
        text = normalize_comment_spaces(text)

    return text, emoji


def _find_emoji_font() -> str | None:
    candidates = [c for c in EMOJI_FONT_CANDIDATES if c]
    windir = os.environ.get("WINDIR", r"C:\Windows")
    candidates.append(os.path.join(windir, "Fonts", "seguiemj.ttf"))
    candidates.append(os.path.join(windir, "Fonts", "Segoe UI Emoji.ttf"))

    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return None


# Bitmap emoji fontlari (masalan NotoColorEmoji) faqat bitta o'lchamni qabul qiladi.
BITMAP_EMOJI_SIZE = 109


def _load_emoji_font(font_path: str) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(font_path, EMOJI_SIZE)
    except OSError:
        # "invalid pixel size" — bitmap font: faqat o'z o'lchamida ochiladi.
        return ImageFont.truetype(font_path, BITMAP_EMOJI_SIZE)


def emoji_to_png(emoji: str, png_path: str) -> str:
    """Zaxira yo'l: emojini system font yordamida PNG faylga render qiladi."""
    font_path = _find_emoji_font()
    if not font_path:
        raise FileNotFoundError("System Color Emoji fonti topilmadi.")

    font = _load_emoji_font(font_path)

    canvas = Image.new("RGBA", (EMOJI_SIZE * 4, EMOJI_SIZE * 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.text((0, 0), emoji, font=font, embedded_color=True)
    bbox = canvas.getbbox()
    if not bbox:
        raise ValueError(f"Emoji render qilinmadi: {emoji}")

    left, top, right, bottom = bbox
    crop = (
        max(0, left - EMOJI_PAD),
        max(0, top - EMOJI_PAD),
        min(canvas.width, right + EMOJI_PAD),
        min(canvas.height, bottom + EMOJI_PAD),
    )
    image = canvas.crop(crop)

    rgba = Image.new("RGBA", image.size, (0, 0, 0, 0))
    rgba.paste(image, (0, 0), image)
    rgba.save(png_path, "PNG")
    return png_path


def _png_has_content(png_path: str) -> bool:
    """PNG faylda haqiqiy (transparent bo'lmagan) piksellar borligini tekshiradi."""
    try:
        with Image.open(png_path) as im:
            im = im.convert("RGBA")
            return any(px[3] > 0 for px in im.getdata())
    except Exception:
        return False


def get_emoji_png_path(emoji: str) -> str:
    """Emoji PNG yo'li: avval iOS pack, topilmasa system fontdan render."""
    if not emoji:
        raise ValueError("Emoji bo'sh.")

    ios_png = find_ios_emoji_png(emoji)
    if ios_png and _png_has_content(ios_png):
        return ios_png

    codepoint = "_".join(f"{ord(c):x}" for c in emoji if c not in "\u200d\ufe0f")
    png_path = os.path.join(config.EMOJI_FOLDER, f"emoji_{codepoint}.png")
    if os.path.exists(png_path) and _png_has_content(png_path):
        return png_path

    os.makedirs(config.EMOJI_FOLDER, exist_ok=True)
    return emoji_to_png(emoji, png_path)
