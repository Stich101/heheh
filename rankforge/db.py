"""SQLite persistence.

Tables:
- sources: downloaded TikTok videos (dedup on video_id / normalized_url / sha256)
- batches: ranking batches (exactly 3 clips)
- clips: per-clip processing records
- comments: Gemini-generated comments for a clip
- failures: preserved download/classification failures
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    tiktok_video_id   TEXT UNIQUE,
    normalized_url    TEXT UNIQUE,
    creator           TEXT,
    title             TEXT,
    description       TEXT,
    hashtags          TEXT,
    duration_seconds  REAL,
    local_path        TEXT,
    file_sha256       TEXT,
    channel           TEXT,
    classify_method   TEXT,
    status            TEXT NOT NULL DEFAULT 'collected',
    failure_reason    TEXT,
    created_at        TEXT NOT NULL,
    downloaded_at     TEXT
);

CREATE TABLE IF NOT EXISTS batches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    channel      TEXT NOT NULL,
    subject      TEXT,
    song_path    TEXT,
    status       TEXT NOT NULL DEFAULT 'collecting',
    error        TEXT,
    created_at   TEXT NOT NULL,
    finalized_at TEXT
);

CREATE TABLE IF NOT EXISTS clips (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id         INTEGER NOT NULL REFERENCES batches(id),
    source_id        INTEGER NOT NULL REFERENCES sources(id),
    channel          TEXT NOT NULL,
    source_url       TEXT,
    local_path       TEXT,
    processed_path   TEXT,
    creator          TEXT,
    placement        INTEGER,
    trim_start       REAL,
    trim_end         REAL,
    speed            REAL DEFAULT 1.0,
    mirror           INTEGER DEFAULT 0,
    zoom             REAL DEFAULT 1.0,
    crop             TEXT,
    grain            REAL DEFAULT 0.0,
    pitch            REAL DEFAULT 0.0,
    color_correction TEXT,
    rotate           INTEGER DEFAULT 0,
    effects          TEXT,
    status           TEXT NOT NULL DEFAULT 'pending',
    created_at       TEXT NOT NULL,
    updated_at       TEXT
);

CREATE TABLE IF NOT EXISTS comments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    clip_id    INTEGER NOT NULL REFERENCES clips(id),
    text       TEXT NOT NULL,
    start_s    REAL,
    end_s      REAL,
    model      TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS failures (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL,
    source_url    TEXT,
    tiktok_video_id TEXT,
    reason        TEXT,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sources_status ON sources(status);
CREATE INDEX IF NOT EXISTS idx_sources_channel ON sources(channel);
CREATE INDEX IF NOT EXISTS idx_clips_batch ON clips(batch_id);
CREATE INDEX IF NOT EXISTS idx_clips_channel ON clips(channel);
CREATE INDEX IF NOT EXISTS idx_comments_clip ON comments(clip_id);
"""


# Statuses that mean a batch is currently being produced. Only ONE such batch
# may exist at a time (global single-batch production lock).
ACTIVE_BATCH_STATUSES = ("collecting", "processing", "active", "retrying")


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def _migrate(self) -> None:
        """Add columns introduced after the initial schema (idempotent)."""
        columns = {row["name"] for row in
                   self._conn.execute("PRAGMA table_info(batches)").fetchall()}
        if "error" not in columns:
            self._conn.execute("ALTER TABLE batches ADD COLUMN error TEXT")

    # -- sources -----------------------------------------------------------

    def add_source(self, **fields) -> int:
        fields.setdefault("created_at", _now())
        keys = ", ".join(fields)
        marks = ", ".join("?" * len(fields))
        cur = self._conn.execute(
            f"INSERT INTO sources ({keys}) VALUES ({marks})", tuple(fields.values())
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def source_by_video_id(self, video_id: str):
        return self._conn.execute(
            "SELECT * FROM sources WHERE tiktok_video_id = ?", (video_id,)
        ).fetchone()

    def source_by_url(self, normalized_url: str):
        return self._conn.execute(
            "SELECT * FROM sources WHERE normalized_url = ?", (normalized_url,)
        ).fetchone()

    def source_by_sha256(self, sha256: str):
        return self._conn.execute(
            "SELECT * FROM sources WHERE file_sha256 = ?", (sha256,)
        ).fetchone()

    def source(self, source_id: int):
        return self._conn.execute(
            "SELECT * FROM sources WHERE id = ?", (source_id,)
        ).fetchone()

    def update_source(self, source_id: int, **fields) -> None:
        fields["downloaded_at"] = _now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._conn.execute(
            f"UPDATE sources SET {sets} WHERE id = ?", (*fields.values(), source_id)
        )
        self._conn.commit()

    def mark_source_failed(self, source_id: int, reason: str) -> None:
        self.update_source(source_id, status="failed", failure_reason=reason)

    def list_sources(self, status: str | None = None) -> list[sqlite3.Row]:
        if status is None:
            return self._conn.execute("SELECT * FROM sources").fetchall()
        return self._conn.execute(
            "SELECT * FROM sources WHERE status = ?", (status,)
        ).fetchall()

    # -- failures ----------------------------------------------------------

    def add_failure(self, kind: str, reason: str, **extra) -> None:
        fields = {"kind": kind, "reason": reason, "created_at": _now()}
        fields.update(extra)
        keys = ", ".join(fields)
        marks = ", ".join("?" * len(fields))
        self._conn.execute(
            f"INSERT INTO failures ({keys}) VALUES ({marks})", tuple(fields.values())
        )
        self._conn.commit()

    # -- batches -----------------------------------------------------------

    def create_batch(self, channel: str, subject: str | None = None) -> int:
        cur = self._conn.execute(
            "INSERT INTO batches (channel, subject, status, created_at) "
            "VALUES (?, ?, 'collecting', ?)",
            (channel, subject, _now()),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def set_batch_subject(self, batch_id: int, subject: str) -> None:
        self._conn.execute(
            "UPDATE batches SET subject = ? WHERE id = ?", (subject, batch_id)
        )
        self._conn.commit()

    def batch(self, batch_id: int):
        return self._conn.execute(
            "SELECT * FROM batches WHERE id = ?", (batch_id,)
        ).fetchone()

    def set_batch_status(self, batch_id: int, status: str) -> None:
        self._conn.execute(
            "UPDATE batches SET status = ?, finalized_at = CASE WHEN ? = 'finalized' "
            "THEN ? ELSE finalized_at END WHERE id = ?",
            (status, status, _now(), batch_id),
        )
        self._conn.commit()

    def set_batch_song(self, batch_id: int, song_path: str) -> None:
        self._conn.execute(
            "UPDATE batches SET song_path = ? WHERE id = ?", (song_path, batch_id)
        )
        self._conn.commit()

    def mark_batch_failed(self, batch_id: int, reason: str) -> None:
        self._conn.execute(
            "UPDATE batches SET status = 'failed', error = ? WHERE id = ?",
            (reason, batch_id),
        )
        self._conn.commit()

    def active_batch(self):
        """Return the single in-progress batch, or None."""
        marks = ",".join("?" * len(ACTIVE_BATCH_STATUSES))
        return self._conn.execute(
            f"SELECT * FROM batches WHERE status IN ({marks}) "
            "ORDER BY created_at DESC LIMIT 1",
            tuple(ACTIVE_BATCH_STATUSES),
        ).fetchone()

    def clips_in_batch(self, batch_id: int) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM clips WHERE batch_id = ? ORDER BY id", (batch_id,)
        ).fetchall()

    # -- clips -------------------------------------------------------------

    def add_clip(self, batch_id: int, **fields) -> int:
        fields.setdefault("created_at", _now())
        fields.setdefault("status", "pending")
        fields["batch_id"] = batch_id
        keys = ", ".join(fields)
        marks = ", ".join("?" * len(fields))
        cur = self._conn.execute(
            f"INSERT INTO clips ({keys}) VALUES ({marks})", tuple(fields.values())
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def clip(self, clip_id: int):
        return self._conn.execute(
            "SELECT * FROM clips WHERE id = ?", (clip_id,)
        ).fetchone()

    def update_clip(self, clip_id: int, **fields) -> None:
        fields["updated_at"] = _now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._conn.execute(
            f"UPDATE clips SET {sets} WHERE id = ?", (*fields.values(), clip_id)
        )
        self._conn.commit()

    def placements_in_batch(self, batch_id: int) -> list[int]:
        rows = self._conn.execute(
            "SELECT placement FROM clips WHERE batch_id = ? AND placement IS NOT NULL",
            (batch_id,),
        ).fetchall()
        return [int(r["placement"]) for r in rows]

    # -- comments ----------------------------------------------------------

    def add_comments(self, clip_id: int, comments: list[dict], model: str) -> None:
        for comment in comments:
            self._conn.execute(
                "INSERT INTO comments (clip_id, text, start_s, end_s, model, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    clip_id,
                    comment.get("text", ""),
                    comment.get("start_s"),
                    comment.get("end_s"),
                    model,
                    _now(),
                ),
            )
        self._conn.commit()

    def comments_for_clip(self, clip_id: int) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM comments WHERE clip_id = ? ORDER BY start_s", (clip_id,)
        ).fetchall()
