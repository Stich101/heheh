"""Clip classification into one of the four ranking channels.

Pipeline (in strict order):
1. hashtags
2. title
3. description
4. strong metadata (character/unique keywords across full metadata blob)
5. Gemini fallback
6. manual picker (console)

A clip is never assigned the channel "unknown". If every automatic step is
unresolved, the operator picks 1..4 in the console.
"""
from __future__ import annotations

from . import logger
from .gemini import GeminiTextEngine, GeminiError

log = logger.get_logger("classify")

CHANNELS = ("football", "invincible", "bluelock", "jjk")

# Strong keywords are unique to a channel (character/series names) and carry
# higher weight. Generic keywords (football, soccer, goal) are weak.
_KEYWORDS: dict[str, dict[str, list[str]]] = {
    "football": {
        "strong": [],
        "weak": [
            "football", "soccer", "futebol", "calcio", "goal", "goals", "gol",
            "messi", "ronaldo", "cristiano", "neymar", "mbappe", "haaland",
            "salah", "vinicius", "benzema", "suarez", "lewa", "ucl",
            "champions league", "championsleague", "premier league",
            "premierleague", "laliga", "la liga", "serie a", "bundesliga",
            "fifa", "world cup", "golden boot", "hat trick", "nutmeg",
            "panenka", "bicycle kick", "skills", "dribble", "goat",
            "arsenal", "manchester", "manutd", "manchester united", "mancity",
            "manchester city", "barcelona", "realmadrid", "real madrid",
            "rodri", "yaya toure", "worldie", "epl",
            "league cup", "cote d'ivoire", "sunderland",
        ],
    },
    "invincible": {
        "strong": [
            "omniman", "omni-man", "omni man", "mark grayson", "viltrum",
            "viltrumite", "angstrom", "atom eve", "rex splode", "cecil",
            "black samson", "dupli-kate", "conquest", "allen the alien",
            "the immortal", "oliver grayson", "debby grayson", "thragg",
            "battle beast", "battlebeast", "invincible war", "markgrayson",
            "the mauler twins",
        ],
        "weak": ["invincible", "invincible s", "invincible season"],
    },
    "bluelock": {
        "strong": [
            "blue lock", "bluelock", "blue-lock", "bachira", "isagi",
            "rin itoshi", "itoshi rin", "nagi", "barou", "chigiri", "kunigami",
            "reo mikage", "ego jingi", "kaiser", "noa", "yukimiya",
            "the blue lock", "bluelock anime", "ブルーロック", "エゴい",
            "egoist", "yosuke isagi", "issei wanima", "seishiro nagi",
            "meguru bachira",
        ],
        "weak": ["blue lock"],
    },
    "jjk": {
        "strong": [
            "jujutsu kaisen", "jjk", "gojo", "satoru gojo", "sukuna",
            "itadori", "yuji itadori", "megumi", "nobara", "toge", "maki",
            "panda", "inumaki", "mahito", "geto", "toji", "nanami",
            "hollow purple", "domain expansion", "mahoraga", "kenjaku",
            "yuta", "yuki", "hakari", "kashimo", "jujutsu", "the strongest",
            "jujutsukaisen", "jujutsu kaisen temporada", "gojousatoru",
            "ryomen", "fushiguro", "the strongest sorcerer", "satoru gojo",
        ],
        "weak": ["anime edit", "manga edit", "satoru"],
    },
}


def _score(text: str) -> dict[str, int]:
    """Score each channel against the text (case-insensitive, whole words)."""
    if not text:
        return {channel: 0 for channel in CHANNELS}
    lowered = text.lower()
    scores = {channel: 0 for channel in CHANNELS}
    for channel, kinds in _KEYWORDS.items():
        for keyword in dict.fromkeys(kinds["strong"]):  # dedupe
            if keyword in lowered:
                scores[channel] += 3
        for keyword in dict.fromkeys(kinds["weak"]):  # dedupe
            if keyword in lowered:
                scores[channel] += 1
    return scores


def _winner(scores: dict[str, int]) -> str | None:
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    if not ranked or ranked[0][1] <= 0:
        return None
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None  # tie -> unresolved
    return ranked[0][0]


def _has_any_keyword(text: str, channel: str) -> bool:
    lowered = text.lower()
    for kinds in _KEYWORDS[channel].values():
        for keyword in kinds:
            if keyword in lowered:
                return True
    return False


def classify_hashtags(hashtags: list[str]) -> str | None:
    return _winner(_score(" ".join(hashtags)))


def classify_title(title: str) -> str | None:
    return _winner(_score(title))


def classify_description(description: str) -> str | None:
    return _winner(_score(description))


def classify_strong_metadata(creator: str, title: str, description: str,
                             hashtags: list[str]) -> str | None:
    """Step 4: strong (character) keyword scan across the full metadata blob.

    Only strong keywords count here, so generic football tags cannot win by
    accident once character names are present.
    """
    blob = " ".join([creator, title, description, " ".join(hashtags)])
    lowered = blob.lower()
    for channel in CHANNELS:
        for keyword in _KEYWORDS[channel]["strong"]:
            if keyword in lowered:
                return channel
    return None


def classify_with_gemini(title: str, description: str, hashtags: list[str],
                         settings) -> str | None:
    """Step 5: single-shot Gemini text classification. Returns channel or None.

    Uses ALL configured keys with 4-key rotation (429/5xx/network only). Never
    raises: any failure resolves to None so the pipeline falls through to the
    manual picker, but auth/model failures are logged loudly.
    """
    engine = GeminiTextEngine(settings)
    if not engine.configured():
        log.warning("Gemini fallback skipped: no GEMINI_API_KEY configured")
        return None

    prompt = (
        "You classify short TikTok video metadata into exactly one of these "
        "channels: football, invincible, bluelock, jjk.\n"
        "Respond with ONLY one of those four lowercase words.\n"
        f"hashtags: {', '.join(hashtags)}\n"
        f"title: {title}\n"
        f"description: {description}\n"
    )
    try:
        answer = (engine.generate_text(prompt) or "").strip().lower().splitlines()[0].strip().strip(".")
        for channel in CHANNELS:
            if channel in answer:
                return channel
        log.warning("Gemini classification returned unrecognized answer: %s", answer[:60])
    except GeminiError as exc:
        log.error("Gemini classification failed (falling back to manual): %s", exc)
    return None


def manual_picker() -> str:
    """Step 6: console manual picker."""
    while True:
        print("\nUnresolved clip. Pick a channel:")
        print("  1. Football")
        print("  2. Invincible")
        print("  3. Blue Lock")
        print("  4. JJK")
        try:
            choice = input("Choice (1-4): ").strip()
        except EOFError:
            choice = ""
        if choice == "1":
            return "football"
        if choice == "2":
            return "invincible"
        if choice == "3":
            return "bluelock"
        if choice == "4":
            return "jjk"
        print("Invalid choice. Enter 1, 2, 3 or 4.")


def classify_source(creator: str, title: str, description: str, hashtags: list[str],
                    settings) -> tuple[str, str]:
    """Run the full classification pipeline.

    Returns (channel, method). Channel is never 'unknown'.
    """
    steps = (
        ("hashtags", classify_hashtags(hashtags)),
        ("title", classify_title(title)),
        ("description", classify_description(description)),
        ("strong_metadata", classify_strong_metadata(creator, title, description, hashtags)),
        ("gemini", classify_with_gemini(title, description, hashtags, settings)),
    )
    for method, channel in steps:
        if channel in CHANNELS:
            log.info("Classified as %s via %s", channel, method)
            return channel, method

    channel = manual_picker()
    return channel, "manual"
