"""Source ingestion and batch building.

- Ingest: download (bounded retries) -> dedup (3 keys) -> classify -> store.
- Downloads are never re-downloaded: dedup rules reuse the existing file.
- A batch holds EXACTLY 3 valid clips. Never 2, never 4.
- The batch channel comes from CLASSIFICATION (or a user manual pick), never
  from the CHANNEL environment variable.
- Every clip stores its own record (batch_id, source_id, channel, urls, paths,
  creator, placement, trim, effects, status).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from . import logger
from . import urls as urlutil
from .classify import classify_source
from .config import ALLOWED_CHANNELS, Settings
from .db import Database
from .dedup import check_dedup, register_source
from .placement import validate_full_set
from .tiktok import DownloadError, download_tiktok, NotAVideoError
from .user_processing import collect_clip_settings

log = logger.get_logger("batch")

UrlProvider = Callable[[], str | None]


class CollectionAborted(Exception):
    """Raised when source collection is stopped by the user before 3 clips."""


class RetryRequested(Exception):
    """Raised when the operator types '/retry <batch_id>' during collection."""

    def __init__(self, batch_id: int):
        self.batch_id = batch_id
        super().__init__(f"/retry {batch_id}")


def ingest_url(url: str, db: Database, settings: Settings,
               forced_channel: str | None = None) -> tuple[int, str] | None:
    """Download + dedup + classify one TikTok URL.

    Returns (source_id, channel) when a new source was ingested, else None
    (duplicate / failure already recorded and preserved).

    ``forced_channel``: skip AI classification and assign this channel
    directly (manual-session mode).
    """
    normalized = urlutil.normalize_url(url)
    video_id = urlutil.extract_video_id(url)

    # Pre-download dedup (video id / normalized URL).
    pre_hit = None
    if video_id:
        pre_hit = db.source_by_video_id(video_id)
    if pre_hit is None and normalized:
        pre_hit = db.source_by_url(normalized)
    if pre_hit is not None:
        log.info("Skipped duplicate (pre-download): source %d", pre_hit["id"])
        return None

    try:
        result = download_tiktok(url, settings)
    except NotAVideoError as exc:
        db.add_failure("not_a_video", str(exc), source_url=url)
        log.warning("Not a video: %s", url)
        return None
    except DownloadError as exc:
        db.add_failure("download", str(exc), source_url=url)
        log.error("Download failed (preserved): %s", exc)
        return None

    # Post-download dedup across all three keys.
    hit = check_dedup(db, result)
    if hit.is_duplicate:
        db.add_failure(
            "duplicate",
            hit.detail,
            source_url=result.normalized_url,
            tiktok_video_id=result.video_id,
        )
        log.info("Skipped duplicate: %s", hit.detail)
        return None

    source_id = register_source(db, result)
    if forced_channel:
        channel, method = forced_channel, "manual"
    else:
        channel, method = classify_source(
            result.creator, result.title, result.description, result.hashtags, settings
        )
    db.update_source(source_id, channel=channel, classify_method=method, status="classified")
    log.info("Ingested source %d -> %s (%s)", source_id, channel, method)
    return source_id, channel


def _print_progress(pending: dict[str, list[int]]) -> None:
    counts = ", ".join(f"{ch}={len(ids)}" for ch, ids in pending.items()) or "none"
    total = sum(len(ids) for ids in pending.values())
    print(f"[collect] valid clips so far: {counts} (total {total}/3)")


def _pick_channel_interactive(ready: list[str],
                              pending: dict[str, list[int]]) -> str:
    print("\nMultiple channels have 3 or more valid clips. Pick one:")
    for index, ch in enumerate(ready, start=1):
        print(f"  {index}. {ch} ({len(pending[ch])} clips)")
    while True:
        try:
            raw = input("Channel number: ").strip()
        except EOFError:
            return ready[0]
        if not raw:
            return ready[0]
        try:
            index = int(raw)
        except ValueError:
            print("Enter a number.")
            continue
        if 1 <= index <= len(ready):
            return ready[index - 1]
        print("Out of range.")


def collect_batch_sources(db: Database, settings: Settings,
                          url_provider: UrlProvider,
                          interactive: bool = True,
                          forced_channel: str | None = None) -> tuple[str, list[int]]:
    """Collect exactly 3 sources and let CLASSIFICATION pick the channel.

    Returns (channel, [source_id, ...]). ``interactive=True`` (manual paste
    mode) keeps collecting until the user presses Enter, then finalizes with a
    manual channel picker if several channels have enough clips. ``interactive=
    False`` (Telegram watch mode) auto-finalizes as soon as any channel reaches
    3. The empty provider return is a STOP signal, never an infinite loop.

    ``forced_channel``: when set, every ingested source is assigned this
    channel directly and AI classification is skipped entirely (the operator
    already knows what they're dropping, e.g. a dedicated jjk-only session).
    """
    pending: dict[str, list[int]] = {}

    def ready_channels() -> list[str]:
        return [ch for ch, ids in pending.items() if len(ids) >= 3]

    while True:
        url = url_provider()
        if url is None or (isinstance(url, str) and not url.strip()):
            ready = ready_channels()
            if ready:
                if interactive:
                    chosen = ready[0] if len(ready) == 1 else _pick_channel_interactive(ready, pending)
                else:
                    chosen = ready[0]
                return chosen, pending[chosen][:3]
            if interactive:
                print("\nNo channel has 3 valid clips yet.")
                try:
                    again = input("Keep collecting? (y/n): ").strip().lower()
                except EOFError:
                    again = ""
                if again not in ("y", "yes", "1"):
                    raise CollectionAborted(
                        "Collection stopped by user before reaching 3 clips."
                    )
                continue
            # Non-interactive (Telegram): keep waiting for more URLs.
            continue

        if isinstance(url, str) and url.strip().lower().startswith("/retry"):
            parts = url.strip().split()
            if len(parts) == 2 and parts[1].isdigit():
                raise RetryRequested(int(parts[1]))
            print("Usage: /retry <batch_id>")
            _print_progress(pending)
            continue

        url = url.strip()
        if not url:
            continue

        ingested = ingest_url(url, db, settings, forced_channel=forced_channel)
        if ingested is None:
            _print_progress(pending)
            continue

        source_id, classified = ingested
        if classified not in ALLOWED_CHANNELS:
            db.update_source(source_id, status="unclassified")
            print(f"[collect] Classified as unknown channel '{classified}'; skipped.")
            _print_progress(pending)
            continue
        db.update_source(source_id, status="available")
        pending.setdefault(classified, []).append(source_id)
        print(f"[collect] Classified as '{classified}' ({len(pending[classified])}/3 for that channel).")
        _print_progress(pending)

        if not interactive and ready_channels():
            chosen = ready_channels()[0]
            return chosen, pending[chosen][:3]


def create_batch(db: Database, settings: Settings, channel: str,
                 source_ids: list[int], subject: str | None = None) -> int:
    """Create a batch of exactly 3 clips with authoritative user settings."""
    if len(source_ids) != 3:
        raise ValueError(f"Exactly 3 clips required; got {len(source_ids)}")

    if subject is None:
        print(f"\nRanking format: TOP 3 [SUBJECT] (channel: {channel})")
        try:
            subject = input("Subject (e.g. 'Football Goals'): ").strip()
        except EOFError:
            subject = ""
        if not subject:
            subject = channel.capitalize()

    batch_id = db.create_batch(channel, subject)
    used_placements: list[int] = []
    clip_ids: list[int] = []

    for position, source_id in enumerate(source_ids, start=1):
        src = db.source(source_id)
        if src is None:
            raise RuntimeError(f"Source {source_id} missing from DB")
        label = f"{position} ({src['normalized_url'] or src['local_path']})"

        duration = float(src["duration_seconds"] or 0.0)
        if duration <= 0:
            raise RuntimeError(f"Source {source_id} has unknown duration")
        if src["local_path"] and not Path(src["local_path"]).exists():
            raise RuntimeError(f"Source {source_id} file missing on disk")

        cs = collect_clip_settings(duration, used_placements, label)
        used_placements.append(cs.placement)

        clip_id = db.add_clip(
            batch_id,
            source_id=source_id,
            channel=channel,
            source_url=src["normalized_url"],
            local_path=src["local_path"],
            creator=src["creator"],
            placement=cs.placement,
            trim_start=cs.trim_start,
            trim_end=cs.trim_end,
            speed=cs.speed,
            mirror=1 if cs.mirror else 0,
            zoom=cs.zoom,
            crop=cs.crop or None,
            grain=cs.grain,
            pitch=cs.pitch,
            color_correction=cs.color_correction or None,
            rotate=cs.rotate,
            effects=json.dumps(cs.as_effects_json()),
            status="pending",
        )
        clip_ids.append(clip_id)
        log.info("Added clip %d (placement #%d) to batch %d", clip_id, cs.placement, batch_id)

    errors = validate_full_set(used_placements)
    if errors:
        db.set_batch_status(batch_id, "aborted")
        raise RuntimeError("Placement set is invalid: " + "; ".join(errors))

    db.set_batch_status(batch_id, "processing")
    return batch_id


def process_batch_clips(db: Database, batch_id: int, channel: str, cfg: dict,
                        settings: Settings) -> None:
    """Render each processed clip for the batch."""
    clips = db.clips_in_batch(batch_id)
    if len(clips) != 3:
        raise RuntimeError(f"Batch {batch_id} must have exactly 3 clips")

    from .render.pipeline import process_clip

    for row in clips:
        process_clip(db, int(row["id"]), channel, cfg, settings)
