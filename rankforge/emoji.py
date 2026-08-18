"""Emoji rendering assets: Unicode -> iOS-style PNG mapping.

Rules:
- Use existing PNG assets first.
- The mapping (assets/_shared/emoji/mapping.json) maps a normalized emoji key to
  a PNG path. Key = codepoint hex, e.g. "1f62d" or ZWJ sequence "1f469-200d-2764".
- If a codepoint is not mapped, search every existing emoji asset directory for a
  file named after the key.
- If still missing, look in assets/_shared/emoji/_open_source/ (a folder where the
  operator drops legally reusable / open-source emoji PNGs). If found there, the
  mapping is auto-updated.
- Never fetch or add unofficial copyrighted Apple emoji assets.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import logger
from .config import SHARED_ASSET_DIR

log = logger.get_logger("emoji")

EMOJI_DIR = SHARED_ASSET_DIR / "emoji"
MAPPING_FILE = EMOJI_DIR / "mapping.json"
OPEN_SOURCE_DIR = EMOJI_DIR / "_open_source"

_VARIATION_SELECTOR = 0xFE0F
_CODEPOINT_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]")


class MissingEmojiError(Exception):
    """Raised when a comment emoji has no resolvable PNG asset.

    Missing assets must be REPORTED, never silently faked as a text glyph.
    """


def emoji_key(emoji_char: str) -> str:
    """Normalize an emoji (or ZWJ sequence) into a mapping key."""
    codes = [f"{ord(ch):x}" for ch in emoji_char if ord(ch) != _VARIATION_SELECTOR]
    return "-".join(codes)


def emoji_runs(text: str) -> list[tuple[str, bool]]:
    """Split text into [(segment, is_emoji), ...] preserving order."""
    runs: list[tuple[str, bool]] = []
    for char in text:
        is_emoji = bool(_CODEPOINT_RE.fullmatch(char))
        if runs and runs[-1][1] == is_emoji:
            runs[-1] = (runs[-1][0] + char, is_emoji)
        else:
            runs.append((char, is_emoji))
    return runs


def _load_mapping() -> dict[str, str]:
    if not MAPPING_FILE.exists():
        return {}
    try:
        with open(MAPPING_FILE, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("Failed to read emoji mapping: %s", exc)
        return {}


def _save_mapping(mapping: dict[str, str]) -> None:
    EMOJI_DIR.mkdir(parents=True, exist_ok=True)
    with open(MAPPING_FILE, "w", encoding="utf-8") as fh:
        json.dump(mapping, fh, indent=2, sort_keys=True, ensure_ascii=False)


def _all_emoji_pngs() -> list[Path]:
    if not EMOJI_DIR.exists():
        return []
    return [p for p in EMOJI_DIR.rglob("*.png") if "_open_source" not in p.parts]


def _find_by_key(key: str) -> Path | None:
    for png in _all_emoji_pngs():
        stem = png.stem.lower()
        if stem == key:
            return png
        if "-" in stem and stem.split("-")[-1] == key:
            return png
    return None


def resolve_emoji(emoji_char: str) -> Path | None:
    """Resolve an emoji character to a PNG asset path, updating the mapping.

    Returns None if the emoji cannot be resolved to an existing file.
    """
    key = emoji_key(emoji_char)
    mapping = _load_mapping()

    registered = mapping.get(key)
    if registered:
        candidate = EMOJI_DIR / registered
        if candidate.exists():
            return candidate
        log.warning("Emoji mapping points to missing file %s", registered)

    existing = _find_by_key(key)
    if existing is not None:
        mapping[key] = str(existing.relative_to(EMOJI_DIR))
        _save_mapping(mapping)
        return existing

    # Open-source fallback folder (operator-provided, legally reusable assets).
    for ext in ("png", "PNG"):
        candidate = OPEN_SOURCE_DIR / f"{key}.{ext}"
        if candidate.exists():
            mapping[key] = str(candidate.relative_to(EMOJI_DIR))
            _save_mapping(mapping)
            return candidate

    log.debug("No emoji asset found for key %s", key)
    return None


def missing_emojis(text: str) -> list[str]:
    """Return emoji characters from text that have no resolvable PNG.

    Checks whole emoji runs first (so ZWJ sequences match one mapped key), then
    falls back to per-character resolution to pinpoint the exact missing piece.
    """
    missing: list[str] = []
    for run, is_emoji in emoji_runs(text):
        if not is_emoji:
            continue
        if resolve_emoji(run) is not None:
            continue
        for char in run:
            if resolve_emoji(char) is None:
                missing.append(char)
    return missing
