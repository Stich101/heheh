"""Central configuration.

Loads ``.env`` from the project root, validates the active channel, loads the
per-channel ``channels/<name>.json`` config and resolves asset paths.

Rules enforced here:
- Secrets are registered with the logger redactor and are never logged.
- Gemini keys are accepted in ANY non-empty format (no "AIza" requirement).
- The channel must be one of: football, invincible, bluelock, jjk.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from . import logger

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"

ALLOWED_CHANNELS = ("football", "invincible", "bluelock", "jjk")

# Gemini comment generation is ONLY allowed for these channels.
GEMINI_CHANNELS = ("invincible", "jjk")

ASSETS_ROOT = PROJECT_ROOT / "assets"
CHANNELS_DIR = PROJECT_ROOT / "channels"
SHARED_ASSET_DIR = ASSETS_ROOT / "_shared"

load_dotenv(ENV_PATH)


def _getenv(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return value.strip() if isinstance(value, str) else default


def _register_secret_if_present(name: str) -> str:
    value = _getenv(name)
    if value:
        logger.register_secret(value)
    return value


@dataclass
class Settings:
    root: Path = PROJECT_ROOT
    data_dir: Path = PROJECT_ROOT / "data"
    downloads_dir: Path = PROJECT_ROOT / "downloads"
    output_dir: Path = PROJECT_ROOT / "output"
    logs_dir: Path = PROJECT_ROOT / "logs"
    sessions_dir: Path = PROJECT_ROOT / "sessions"

    channel: str = "football"

    # Telegram (MTProto)
    telegram_api_id: str = ""
    telegram_api_hash: str = ""
    telegram_target_group: str = ""
    telegram_bot_token: str = ""  # reserved; Bot API is NOT used

    # Gemini
    gemini_api_keys: list[str] = field(default_factory=list)
    gemini_model: str = "gemini-3.5-flash"

    # Optional providers (unused unless configured)
    openrouter_api_key: str = ""
    openrouter_model: str = ""
    cloudflare_api_token: str = ""
    cloudflare_account_id: str = ""
    cloudflare_model: str = ""

    ytdlp_cookies_file: str = ""

    use_shorts_engine: bool = True
    collect_sources: bool = True

    # Test-only explicit opt-in: inject deterministic canned comments instead of
    # calling Gemini. NEVER enabled implicitly; output is marked analyzer="mock".
    mock_comments: bool = False

    @property
    def active_channel(self) -> str:
        return self.channel


def load_settings() -> Settings:
    channel = _getenv("CHANNEL", "football").lower()
    if channel not in ALLOWED_CHANNELS:
        raise SystemExit(
            f"Invalid CHANNEL={channel!r}. Must be one of {', '.join(ALLOWED_CHANNELS)}."
        )

    settings = Settings(
        channel=channel,
        telegram_api_id=_getenv("TELEGRAM_API_ID"),
        telegram_api_hash=_register_secret_if_present("TELEGRAM_API_HASH"),
        telegram_target_group=_getenv("TELEGRAM_TARGET_GROUP"),
        telegram_bot_token=_register_secret_if_present("TELEGRAM_BOT_TOKEN"),
        gemini_model=_getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        openrouter_api_key=_register_secret_if_present("OPENROUTER_API_KEY"),
        openrouter_model=_getenv("OPENROUTER_MODEL"),
        cloudflare_api_token=_register_secret_if_present("CLOUDFLARE_API_TOKEN"),
        cloudflare_account_id=_getenv("CLOUDFLARE_ACCOUNT_ID"),
        cloudflare_model=_getenv("CLOUDFLARE_MODEL"),
        ytdlp_cookies_file=_getenv("YTDLP_COOKIES_FILE"),
        use_shorts_engine=_getenv("USE_SHORTS_ENGINE", "1") == "1",
        collect_sources=_getenv("COLLECT_SOURCES", "1") == "1",
        mock_comments=_getenv("RANKFORGE_MOCK_COMMENTS", "0") == "1",
    )

    # Gemini keys: accept ANY non-empty value. No AIza prefix requirement.
    keys: list[str] = []
    for name in ("GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEY_2",
                 "GEMINI_API_KEY_3", "GEMINI_API_KEY_4"):
        value = _register_secret_if_present(name)
        if value:
            keys.append(value)
    settings.gemini_api_keys = keys

    for directory in (settings.data_dir, settings.downloads_dir,
                      settings.output_dir, settings.logs_dir,
                      settings.sessions_dir):
        directory.mkdir(parents=True, exist_ok=True)

    return settings


# ---------------------------------------------------------------------------
# Channel config (channels/<name>.json)
# ---------------------------------------------------------------------------

_REQUIRED_CHANNEL_KEYS = (
    "channel",
    "display_name",
    "assets",
    "timing",
    "pip",
    "overlays",
)


def _require_keys(data: dict, keys: tuple[str, ...], context: str) -> None:
    missing = [k for k in keys if k not in data]
    if missing:
        raise ValueError(f"Channel config {context} is missing keys: {', '.join(missing)}")


def load_channel_config(channel: str) -> dict:
    """Load and validate a channel config from channels/<channel>.json."""
    if channel not in ALLOWED_CHANNELS:
        raise ValueError(f"Unknown channel: {channel!r}")

    path = CHANNELS_DIR / f"{channel}.json"
    if not path.exists():
        raise FileNotFoundError(f"Channel config not found: {path}")

    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    _require_keys(data, _REQUIRED_CHANNEL_KEYS, str(path))
    if data.get("channel") != channel:
        raise ValueError(
            f"Channel config {path} declares channel={data.get('channel')!r} "
            f"but was loaded for {channel!r}"
        )

    # Timing defaults to avoid a hard crash on missing optional keys.
    timing = data.setdefault("timing", {})
    timing.setdefault("canvas_w", 1080)
    timing.setdefault("canvas_h", 1920)
    timing.setdefault("fps", 30)
    timing.setdefault("intro_ms", 900)
    timing.setdefault("clip_min_s", 4.0)
    timing.setdefault("clip_max_s", 10.0)
    timing.setdefault("rank_reveal_ms", 450)
    timing.setdefault("transition_ms", 250)
    timing.setdefault("song_fade_ms", 500)
    timing.setdefault("outro_duck_volume", 0.3)

    pip = data.setdefault("pip", {})
    for key in ("x", "y", "w", "h"):
        pip.setdefault(key, 0)
    if pip["w"] <= 0 or pip["h"] <= 0:
        raise ValueError(f"Channel {channel}: pip.w/pip.h must be > 0")

    overlays = data.setdefault("overlays", {})
    overlays.setdefault("ranking_font_size", 72)
    overlays.setdefault("cc_font_size", 40)
    overlays.setdefault("comment_font_min", 30)
    overlays.setdefault("comment_font_max", 58)
    overlays.setdefault("comment_max_lines", 2)

    return data


def asset_path(channel: str, relative: str) -> Path:
    """Resolve a relative asset path against assets/<channel> then assets/_shared.

    Assets are looked up channel-first, then the shared dir.
    """
    channel_dir = ASSETS_ROOT / channel
    shared_dir = SHARED_ASSET_DIR
    rel = Path(relative)

    candidates = [channel_dir / rel]
    if rel.parts and rel.parts[0] == "_shared":
        candidates.insert(0, shared_dir / Path(*rel.parts[1:]))
    else:
        candidates.append(shared_dir / rel)

    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]
