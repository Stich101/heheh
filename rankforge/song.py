"""Ranking audio selection for a whole batch.

The ranking audio is chosen like this:
1. ALWAYS ask the operator (by song-file name, or pick from the list).
2. TikTok original sound: keep each video's own audio (entered as 'c', or
   auto-selected when no song files exist).

No AudD, no fingerprinting, no music recognition, no automatic internet search,
and NO auto-resolution from TikTok metadata — the operator always provides the
song.

A chosen song file MUST live in assets/<channel>/songs or assets/_shared/songs.
If it does not, the selection is rejected immediately. A substitute is NEVER
silently chosen.
"""
from __future__ import annotations

from pathlib import Path

from . import logger
from .config import Settings, ASSETS_ROOT, SHARED_ASSET_DIR

log = logger.get_logger("song")

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".flac", ".opus"}

# Sentinel stored in the batch's song_path column when the operator keeps the
# TikTok videos' own sound instead of a separate song file.
CLIP_AUDIO_SENTINEL = "__clip_audio__"
CLIP_AUDIO_LABEL = "TikTok original sound (each clip keeps its own audio)"


def available_songs(channel: str) -> list[Path]:
    """Real song files in assets/<channel>/songs or assets/_shared/songs.

    Files registered as placeholder assets (assets/_shared/.placeholder-manifest.json)
    are excluded so template songs are never offered as real music.
    """
    from .readiness import _load_placeholder_manifest, _relative_key
    excluded = _load_placeholder_manifest()
    result: list[Path] = []
    for directory in (ASSETS_ROOT / channel / "songs", SHARED_ASSET_DIR / "songs"):
        if not directory.exists():
            continue
        for path in sorted(directory.iterdir()):
            if not (path.is_file() and path.suffix.lower() in AUDIO_EXTS):
                continue
            # Never offer template songs: either registered as placeholders or
            # named placeholder_* (covers intermediates not in the manifest).
            if path.stem.startswith("placeholder_"):
                continue
            if _relative_key(path) in excluded:
                continue
            result.append(path)
    return result


def _within_allowed(channel: str, path: Path) -> bool:
    resolved = path.resolve()
    allowed_bases = [
        (ASSETS_ROOT / channel / "songs").resolve(),
        (SHARED_ASSET_DIR / "songs").resolve(),
    ]
    for base in allowed_bases:
        try:
            resolved.relative_to(base)
            return True
        except ValueError:
            continue
    return False


def resolve_song(channel: str, name: str) -> Path | None:
    """Resolve a song name to an existing file in the allowed song dirs."""
    name = name.strip().strip('"').strip("'")
    if not name:
        return None
    for directory in (ASSETS_ROOT / channel / "songs", SHARED_ASSET_DIR / "songs"):
        candidate = directory / name
        if candidate.is_file():
            return candidate if _within_allowed(channel, candidate) else None
        if not candidate.suffix or candidate.suffix.lower() not in AUDIO_EXTS:
            for ext in AUDIO_EXTS:
                with_ext = directory / (name + ext)
                if with_ext.is_file():
                    return with_ext if _within_allowed(channel, with_ext) else None
    return None


def metadata_song_candidates(channel: str, metadata_text: str) -> list[Path]:
    """Find existing local songs whose filename appears in TikTok metadata."""
    if not metadata_text:
        return []
    needle = metadata_text.lower()
    matches: list[Path] = []
    for path in available_songs(channel):
        stem = path.stem.lower()
        if stem and stem in needle:
            matches.append(path)
    return matches


def _pick_from_list(songs: list[Path]) -> Path | None:
    print("\nAvailable songs:")
    for index, path in enumerate(songs, start=1):
        print(f"  {index}. {path.name}  ({path.parent.parent.name}/{path.parent.name})")
    while True:
        try:
            raw = input("Pick a number, or Enter to cancel: ").strip()
        except EOFError:
            return None
        if not raw:
            return None
        try:
            index = int(raw)
        except ValueError:
            print("Enter a number.")
            continue
        if 1 <= index <= len(songs):
            return songs[index - 1]
        print("Out of range.")


def _manual_name(channel: str) -> Path | str:
    """Loop manual entry until the file exists in allowed dirs. Never substitutes.

    Returns a resolved Path, or CLIP_AUDIO_SENTINEL when the operator enters
    "c"/"clip"/"original" to keep each video's own sound.
    """
    while True:
        print(
            "\nAllowed song folders: "
            f"assets/{channel}/songs and assets/_shared/songs"
        )
        try:
            raw = input(
                "Enter song file name, or 'c' for the TikTok original sound "
                "(empty to list): "
            ).strip()
        except EOFError:
            raw = ""
        if raw.lower() in ("c", "clip", "original"):
            return CLIP_AUDIO_SENTINEL
        if not raw:
            songs = available_songs(channel)
            if not songs:
                print("No songs found. Add files and try again.")
                continue
            picked = _pick_from_list(songs)
            if picked is not None:
                return picked
            continue
        resolved = resolve_song(channel, raw)
        if resolved is None:
            print(f"Rejected: song {raw!r} not found in the allowed song folders.")
            continue
        return resolved


def select_song(channel: str, metadata_text: str, settings: Settings) -> Path | str:
    """Select the batch's ranking audio — ALWAYS asked from the operator.

    The song is never auto-chosen from TikTok metadata or description: the
    operator always provides it by name (or picks from the list), or enters
    'c' to keep each TikTok video's own sound. Returns a resolved song Path,
    or CLIP_AUDIO_SENTINEL when the operator chooses (or has no song files,
    so no choice) to keep each TikTok video's original sound.
    """
    songs = available_songs(channel)
    if not songs:
        print(
            f"Warning: no songs found in assets/{channel}/songs or "
            "assets/_shared/songs. Using the TikTok videos' original sound "
            "(each clip keeps its own audio)."
        )
        return CLIP_AUDIO_SENTINEL

    # Always ask the operator. Never auto-resolve from metadata.
    print(
        "\nProvide the song manually, or enter 'c' to keep the TikTok "
        "original sound."
    )
    return _manual_name(channel)


def validate_song_path(channel: str, path) -> Path:
    """Strict validation: file must exist in allowed dirs, else raise."""
    resolved = Path(path).resolve()
    allowed_bases = [
        (ASSETS_ROOT / channel / "songs").resolve(),
        (SHARED_ASSET_DIR / "songs").resolve(),
    ]
    for base in allowed_bases:
        try:
            resolved.relative_to(base)
        except ValueError:
            continue
        if resolved.is_file():
            return resolved
    raise ValueError(
        f"Rejected: song {path} is not inside assets/{channel}/songs or "
        "assets/_shared/songs."
    )
