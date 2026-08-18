"""Deduplication across three orthogonal keys:

1. TikTok video ID
2. Normalized URL
3. SHA-256 hash of the downloaded file

A clip is a duplicate if ANY key already exists in the sources table.
"""
from __future__ import annotations

from dataclasses import dataclass

from .db import Database
from .tiktok import DownloadResult


@dataclass
class DedupHit:
    is_duplicate: bool
    rule: str = ""          # "video_id" | "normalized_url" | "sha256"
    existing_source_id: int | None = None
    detail: str = ""


def check_dedup(db: Database, result: DownloadResult) -> DedupHit:
    checks = (
        (result.video_id, db.source_by_video_id, "video_id"),
        (result.normalized_url, db.source_by_url, "normalized_url"),
        (result.file_sha256, db.source_by_sha256, "sha256"),
    )
    for value, lookup, rule in checks:
        if not value:
            continue
        existing = lookup(value)
        if existing is not None and existing["id"] != 0:
            return DedupHit(
                is_duplicate=True,
                rule=rule,
                existing_source_id=int(existing["id"]),
                detail=f"duplicate by {rule}: {value[:80]}",
            )
    return DedupHit(is_duplicate=False)


def register_source(db: Database, result: DownloadResult) -> int:
    """Insert a source record and return its id."""
    return db.add_source(
        tiktok_video_id=result.video_id,
        normalized_url=result.normalized_url,
        creator=result.creator or None,
        title=result.title or None,
        description=result.description or None,
        hashtags=",".join(result.hashtags),
        duration_seconds=result.duration_seconds or None,
        local_path=result.local_path,
        file_sha256=result.file_sha256,
        status="downloaded",
        downloaded_at=None,
    )
