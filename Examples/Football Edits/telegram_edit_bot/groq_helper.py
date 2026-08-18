"""
Groq AI orqali placement nomi taklif qilinadi:
extract_rank_name() -> TikTok caption/description'dan personaj/editor ismini ajratadi.
"""
import re
from groq import Groq
import config

class GroqConnectionError(RuntimeError):
    """Raised when Groq API calls fail due to network/VPN connectivity issues."""

NETWORK_ERROR_KEYWORDS = [
    "timed out", "timeout", "connect", "connection", "socket",
    "dns", "name or service not known", "ssl", "tls",
    "proxy", "refused", "reset", "unreachable", "vpn",
]
HTTP_ERROR_KEYWORDS = [
    "http/1.1 401", "http/1.1 403", "http/1.1 404", "http/1.1 429",
    "http/1.1 500", "http/1.1 502", "http/1.1 503", "http/1.1 504",
    "401 unauthorized", "403 forbidden", "404 not found", "429 too many requests",
    "500 internal server error", "502 bad gateway", "503 service unavailable",
    "504 gateway timeout",
]

def _is_http_status_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(keyword in text for keyword in HTTP_ERROR_KEYWORDS)


def _is_network_error(exc: Exception) -> bool:
    text = str(exc).lower()
    if _is_http_status_error(exc):
        return False
    return any(keyword in text for keyword in NETWORK_ERROR_KEYWORDS)

groq_client = Groq(api_key=config.GROQ_API_KEY)
MODELS_TO_TRY = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
NAME_PATTERNS = [
    r"\b([a-z0-9][a-z0-9' -]{1,30})\s+edit(?:s)?\b",
    r"\bedit(?:s)?\s+of\s+([a-z0-9][a-z0-9' -]{1,30})\b",
    r"\b([a-z0-9][a-z0-9' -]{1,30})\s+amv\b",
]
STOP_WORDS = {
    "edit", "edits", "cc", "4k", "hd", "fyp", "fy", "viral", "anime", "song",
    "audio", "sound", "funk", "preset", "quality", "clips", "clip",
}
SPECIAL_NAME_NORMALIZATIONS = {
    "omniman": "Omni Man",
    "omni man": "Omni Man",
    "omni-man": "Omni Man",
    "invincible": "Invincible",
}


def _call_groq(prompt: str, fallback: str, temperature: float = 0.9) -> str:
    for model_name in MODELS_TO_TRY:
        try:
            resp = groq_client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=model_name,
                temperature=temperature,
                timeout=10.0,  # AI javob berishi uchun maksimal 10 soniya kutadi
            )
            if resp and resp.choices:
                return resp.choices[0].message.content.strip().strip('"')
        except Exception as e:
            if _is_network_error(e):
                raise GroqConnectionError(
                    "Groq API network failure detected. VPN or connection may be down."
                ) from e
            print(f"⚠️ [Groq] {model_name} xatoligi: {e}")
            continue
    print(f"⚠️ [Groq] Barcha modellar xato berdi. Zaxira qiymat ishlatilmoqda: '{fallback}'")
    return fallback


def _normalize_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _clean_candidate(text: str) -> str:
    text = _normalize_spaces(re.sub(r"[_./|]+", " ", text or ""))
    text = re.sub(r"[^A-Za-z0-9' -]", " ", text)
    words = [w for w in text.split() if w.lower() not in STOP_WORDS]
    cleaned = " ".join(words[:3]).strip()
    return cleaned.title()


def _normalize_rank_name(name: str, fallback: str) -> str:
    cleaned = _clean_candidate(name)
    if not cleaned:
        return fallback
    normalized = SPECIAL_NAME_NORMALIZATIONS.get(cleaned.lower())
    return normalized or cleaned


def _extract_hashtag_candidates(*sources: str) -> list[str]:
    candidates: list[str] = []
    for source in sources:
        for tag in re.findall(r"#([A-Za-z0-9_]{3,40})", source or ""):
            candidate = _clean_candidate(tag.replace("_", " "))
            if candidate:
                candidates.append(candidate)
    return candidates


def _heuristic_rank_name(*sources: str) -> str | None:
    for source in sources:
        lowered = _normalize_spaces((source or "").lower())
        if not lowered:
            continue
        for pattern in NAME_PATTERNS:
            match = re.search(pattern, lowered)
            if not match:
                continue
            candidate = _clean_candidate(match.group(1))
            if candidate:
                return candidate
    for candidate in _extract_hashtag_candidates(*sources):
        return candidate
    return None


def extract_rank_name(caption: str, uploader: str, description: str = "") -> str:
    heuristic_name = _heuristic_rank_name(caption, description)
    if heuristic_name:
        return _normalize_rank_name(heuristic_name, _clean_candidate(uploader.lstrip("@")) or "Unknown")

    prompt = f"""
    You extract a short "editor or character name" for a TikTok top-3 ranking video overlay.

    Caption: "{caption}"
    Description: "{description}"
    Username: "{uploader}"

    RULES:
    - Look at the caption, hashtags, and description for the main edit subject or editor handle.
    - Convert obvious joined character names into readable form (e.g. "omniman edit" -> "Omni Man").
    - Output 1-3 words MAX, no @ symbol, no punctuation.
    - If nothing usable is in the caption, output the username without @.
    - OUTPUT ONLY THE NAME, nothing else.
    """
    fallback = _clean_candidate(uploader.lstrip("@")) or "Unknown"
    name = _call_groq(prompt, fallback, temperature=0.2)
    return _normalize_rank_name(name, fallback)
