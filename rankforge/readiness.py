"""Asset readiness checking (reports what is missing; NEVER fakes).

- ``check_readiness`` verifies every asset the renderer actually needs, per
  channel, plus shared resources (font, comment box, emoji mapping, songs).
- Placeholder assets (generated templates to be replaced with real branded
  assets) are detected via ``assets/_shared/.placeholder-manifest.json`` and
  reported as placeholders, never as real assets.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import logger
from .config import ALLOWED_CHANNELS, ASSETS_ROOT, SHARED_ASSET_DIR, Settings, asset_path, GEMINI_CHANNELS

log = logger.get_logger("readiness")

PLACEHOLDER_MANIFEST = SHARED_ASSET_DIR / ".placeholder-manifest.json"


def _load_placeholder_manifest() -> set[str]:
    if not PLACEHOLDER_MANIFEST.exists():
        return set()
    try:
        with open(PLACEHOLDER_MANIFEST, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return set(str(p) for p in data.get("files", []))
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("Failed to read placeholder manifest: %s", exc)
        return set()


def _relative_key(path: Path) -> str:
    """Manifest key for a path: relative to ASSETS_ROOT, forward slashes.

    Forward slashes keep the manifest portable between OSes (it may be written
    on any machine and read on another).
    """
    try:
        key = path.resolve().relative_to(ASSETS_ROOT.resolve())
    except ValueError:
        return str(path)
    return str(key).replace("\\", "/")


def check_readiness(settings: Settings) -> dict:
    """Return {'missing': [...], 'placeholders': [...], 'warnings': [...], 'ok': bool}."""
    placeholders = _load_placeholder_manifest()
    missing: list[str] = []
    placeholder_hits: list[str] = []
    warnings: list[str] = []

    def check(rel_resolved: Path, label: str) -> None:
        if not rel_resolved.exists():
            missing.append(label)
        elif _relative_key(rel_resolved) in placeholders:
            placeholder_hits.append(label)

    def resolve_or_missing(channel: str, rel: str, label: str) -> Path:
        path = asset_path(channel, rel)
        check(path, label)
        return path

    # Per-channel required assets + songs.
    for channel in ALLOWED_CHANNELS:
        cfg = None
        try:
            from .config import load_channel_config
            cfg = load_channel_config(channel)
        except (FileNotFoundError, ValueError) as exc:
            missing.append(f"{channel}: config ({exc})")
            continue

        assets = cfg.get("assets", {})
        resolve_or_missing(channel, assets["background"], f"{channel}: background")
        # Outro "subscribe for more" audio is optional: when configured but
        # missing it is reported as a warning (the renderer just skips it).
        outro_rel = assets.get("outro_audio")
        if outro_rel:
            resolved = asset_path(channel, outro_rel)
            if not resolved.exists():
                warnings.append(f"{channel}: outro_audio {outro_rel} missing (will be skipped)")
            else:
                check(resolved, f"{channel}: outro_audio")
        if assets.get("font"):
            resolve_or_missing(channel, assets["font"], f"{channel}: font")

        # Comment box overlay (used by the comment renderer).
        box_rel = cfg.get("overlays", {}).get("comment_box")
        if box_rel:
            resolve_or_missing(channel, box_rel, f"{channel}: comment_box")

        # Songs are OPTIONAL: when no real song exists the batch uses the
        # TikTok videos' original sound (clip audio). Placeholders are already
        # excluded by available_songs, so reaching here means no real song.
        from .song import available_songs
        if not available_songs(channel):
            warnings.append(
                f"{channel}: no real song in assets/{channel}/songs or "
                "assets/_shared/songs (batch will use TikTok original sound)"
            )

    # Shared emoji assets (only required for comment channels).
    for channel in GEMINI_CHANNELS:
        emoji_dir = SHARED_ASSET_DIR / "emoji"
        mapping = emoji_dir / "mapping.json"
        if not mapping.exists():
            missing.append(f"{channel}: emoji mapping.json missing")
            continue
        pngs = [p for p in emoji_dir.rglob("*.png") if "_open_source" not in p.parts]
        if not pngs:
            missing.append(f"{channel}: no emoji PNG assets present")
        else:
            all_placeholder = all(_relative_key(p) in placeholders for p in pngs)
            if all_placeholder:
                placeholder_hits.append(f"{channel}: emoji PNGs (placeholders)")

    return {
        "missing": missing,
        "placeholders": placeholder_hits,
        "warnings": warnings,
        "ok": not missing,
    }


def write_placeholder_manifest(files: list[Path]) -> None:
    """Record generated placeholder assets so readiness can flag them."""
    SHARED_ASSET_DIR.mkdir(parents=True, exist_ok=True)
    existing = _load_placeholder_manifest()
    for path in files:
        existing.add(_relative_key(path))
    with open(PLACEHOLDER_MANIFEST, "w", encoding="utf-8") as fh:
        json.dump({"files": sorted(existing)}, fh, indent=2, sort_keys=True)
