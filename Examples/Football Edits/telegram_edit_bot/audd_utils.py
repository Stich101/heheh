"""
Musiqani AudD.io API orqali aniqlash.
Topilmasa yoki xato bersa, bot qotib qolmaydi — avtomatik "Original Sound" qaytaradi.
"""
import re
import requests
import config
import console

TRACK_PATTERNS = [
    r"(?:song|sound|audio|music)\s*[:=-]\s*([^\n|]+)",
    r"(?:song|sound|audio|music)\s+([^\n|]+)",
]


def _clean_track_name(raw_track: str) -> str | None:
    if not raw_track:
        return None
    track = raw_track.strip()
    # Remove leading "song:" or "song =" or "song -" prefix
    track = re.sub(r"^song\s*[:=-]\s*", "", track, flags=re.IGNORECASE).strip()
    # Remove leading "name:" or "name =" or "name -" prefix
    track = re.sub(r"^name\s*[:=-]\s*", "", track, flags=re.IGNORECASE).strip()
    # Remove trailing backslashes
    track = track.rstrip("\\").strip()
    # Remove extra punctuation
    track = track.strip("-:|").strip()
    # Remove hashtags, mentions, URLs
    track = re.split(r"(?:#|@|http)", track, maxsplit=1)[0].strip()
    # Remove extra spaces
    track = re.sub(r"\s{2,}", " ", track)
    if len(track) < 2:
        return None
    return track[:80]


def extract_track_from_text(*texts: str) -> str | None:
    for text in texts:
        normalized = (text or "").replace("\r", "\n")
        if not normalized.strip():
            continue
        for pattern in TRACK_PATTERNS:
            match = re.search(pattern, normalized, flags=re.IGNORECASE)
            if not match:
                continue
            cleaned = _clean_track_name(match.group(1))
            if cleaned:
                return cleaned
    return None


def recognize_track(file_path: str) -> str | None:
    try:
        with open(file_path, "rb") as f:
            data = {"api_token": config.AUDD_API_TOKEN, "return": "apple_music,spotify"}
            files = {"file": f}
            resp = requests.post("https://api.audd.io/", data=data, files=files, timeout=15)
            res_json = resp.json()
            if res_json.get("status") == "success" and res_json.get("result"):
                artist = res_json["result"].get("artist", "")
                title = res_json["result"].get("title", "")
                if artist or title:
                    return f"{artist} - {title}".strip(" -")
    except Exception as e:
        print(f"⚠️ [Song] AudD API xatoligi: {e}")
    return None


def resolve_track_or_ask(file_path: str, tiktok_url: str, description: str = "", title: str = "") -> str:
    """
    Avval description/title ichidan qo'shiqni qidiradi, keyin AudD bilan urinadi.
    Topilgan bo'lsa ham CMD oynada tasdiqlash so'raladi:
    bo'sh Enter = taklifni qabul qilish, yozilsa = foydalanuvchi kiritgani olinadi.
    """
    suggestion = None
    source = None

    track = extract_track_from_text(description, title)
    if track:
        suggestion, source = track, "Description"
    else:
        track = recognize_track(file_path)
        if track:
            suggestion, source = track, "AudD API"

    if suggestion:
        prompt = (
            "\n[Song]\n"
            f"URL: {tiktok_url}\n"
            f"Topildi ({source}): ({suggestion})\n"
            "Shuni qo'yilmoqchi songga. O'zingizniki bo'lsa yozing va Enter bosing.\n"
            "Taklifni qabul qilish uchun bo'sh qoldirib Enter bosing: "
        )
    else:
        prompt = (
            "\n[Song Needed]\n"
            f"URL: {tiktok_url}\n"
            f"Description preview: {(description or title or 'yoq')[:150]}\n"
            "Qo'shiq nomini kiriting va Enter bosing.\n"
            "Agar topa olmasangiz bo'sh qoldirib Enter bosing: "
        )

    manual_track = _clean_track_name(console.ask(prompt))
    if manual_track:
        print(f"  [Song] Foydalanuvchi kiritdi: {manual_track}")
        return manual_track

    if suggestion:
        print(f"  [Song] Taklif qabul qilindi: {suggestion}")
        return suggestion

    print("  [Song] Default: 'Original Sound' qo'llanildi.")
    return "Original Sound"
