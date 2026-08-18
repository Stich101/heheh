"""RankForge entry point (run via: python -m rankforge.main).

Pipeline per batch (exactly 3 clips):
    collect sources -> download -> dedup -> classify -> pick channel
    -> batch (3 clips) -> user trim/effects/placement -> process clips
    -> Gemini comments (JJK/Invincible only, sequential on final processed clips)
    -> select ONE song -> render master -> strictly validate final MP4

The batch channel comes from CLASSIFICATION or a manual pick, never from the
CHANNEL environment variable. Only ONE production batch runs at a time (global
file lock). Failed batches can be retried with ``/retry <batch_id>``.
"""
from __future__ import annotations

import queue
import sys
import threading
from pathlib import Path

from . import logger
from .batch import (
    CollectionAborted,
    RetryRequested,
    collect_batch_sources,
    create_batch,
    process_batch_clips,
)
from .config import ALLOWED_CHANNELS, load_channel_config, load_settings, GEMINI_CHANNELS
from .db import Database
from .gemini import (
    GeminiEngine,
    GeminiError,
    GeminiAuthError,
    GeminiModelUnavailableError,
    GeminiNoKeyError,
    MockCommentsEngine,
)
from .lock import ProductionLock, ProductionLockError
from .render.pipeline import render_final
from .song import CLIP_AUDIO_SENTINEL, select_song
from .validation import ffmpeg_available, inspect

log = logger.get_logger("main")


def generate_comments_for_batch(db: Database, batch_id: int, channel: str,
                                settings) -> None:
    """Sequential per-clip comments on the FINAL PROCESSED CLIP.

    JJK/Invincible comment generation FAILS LOUDLY on any error - a commentless
    success is never silently produced. Mock comments only when the operator
    explicitly sets RANKFORGE_MOCK_COMMENTS=1 (tests only, analyzer="mock").
    """
    if channel not in GEMINI_CHANNELS:
        return

    if settings.mock_comments:
        engine = MockCommentsEngine()
        log.warning(
            "RANKFORGE_MOCK_COMMENTS=1: injecting canned comments marked "
            "analyzer='mock'. Tests only."
        )
    else:
        engine = GeminiEngine(settings)
        if not engine.configured():
            raise GeminiNoKeyError(
                f"Channel {channel} requires Gemini comments but no GEMINI_API_KEY "
                "is configured. Set GEMINI_API_KEY_1..4 (or rerun with explicit "
                "RANKFORGE_MOCK_COMMENTS=1 for tests only). Failing loudly."
            )

    clips = db.clips_in_batch(batch_id)
    for row in clips:
        processed = row["processed_path"]
        if not processed or not Path(processed).exists():
            raise GeminiError(
                f"Clip {row['id']} has no processed file; cannot generate comments."
            )
        duration = inspect(processed).duration
        try:
            comments = engine.generate_for_clip(channel, processed, duration)
        except (GeminiAuthError, GeminiModelUnavailableError, GeminiError) as exc:
            db.mark_batch_failed(batch_id, f"{exc.__class__.__name__}: {exc}")
            log.error("Comment generation FAILED for clip %s: %s", row["id"], exc)
            raise
        if not comments:
            db.mark_batch_failed(batch_id, "Comment generation returned zero comments.")
            raise GeminiError(
                f"Clip {row['id']} produced zero comments; failing loudly."
            )
        db.add_comments(int(row["id"]), comments, engine.model)
        log.info("Clip %s: stored %d comment(s) via %s",
                 row["id"], len(comments), engine.model)


def _batch_song_metadata(db: Database, batch_id: int) -> str:
    parts: list[str] = []
    for row in db.clips_in_batch(batch_id):
        src = db.source(int(row["source_id"]))
        if src is not None:
            parts.extend([src["title"] or "", src["description"] or "", src["hashtags"] or ""])
    return " ".join(parts)


def run_batch_pipeline(db: Database, settings, cfg: dict, batch_id: int,
                       channel: str, *, is_retry: bool = False) -> str:
    """Process -> comments -> song -> render -> validate for an existing batch.

    When ``is_retry=True`` (from /retry), already-processed clips are kept,
    comments are replaced (not appended), and the song is only picked if it
    is missing or invalid. The batch resumes from the first failed stage.
    """
    db.set_batch_status(batch_id, "processing")
    try:
        # Stage 1: clip processing (skip if already processed)
        if not is_retry:
            process_batch_clips(db, batch_id, channel, cfg, settings)
        else:
            # Verify all 3 processed files exist; do not re-render.
            clips = db.clips_in_batch(batch_id)
            for row in clips:
                if not row["processed_path"] or not Path(row["processed_path"]).exists():
                    raise RuntimeError(
                        f"Retry batch {batch_id}: clip {row['id']} missing processed file; "
                        "cannot resume — full re-process required."
                    )
            log.info("Retry batch %d: all 3 processed clips present; skipping process_clip", batch_id)

        # Comments temporarily disabled (operator decision). The generation
        # machinery stays intact; only the toggle below is off.
        comments_enabled = False
        if comments_enabled:
            # On retry: wipe old comments for this batch first so they don't
            # accumulate. generate_comments_for_batch will re-insert fresh ones.
            if is_retry:
                for row in db.clips_in_batch(batch_id):
                    db._conn.execute(
                        "DELETE FROM comments WHERE clip_id = ?", (row["id"],)
                    )
                db._conn.commit()
            generate_comments_for_batch(db, batch_id, channel, settings)

        batch_row = db.batch(batch_id)
        song_path = (batch_row["song_path"] or "") if batch_row else ""
        if song_path == CLIP_AUDIO_SENTINEL:
            log.info("Batch %d audio: TikTok original sound (each clip keeps its own audio)",
                     batch_id)
        # On retry: only pick a song if the stored one is missing/invalid.
        elif not song_path or not Path(song_path).exists():
            song = select_song(channel, _batch_song_metadata(db, batch_id), settings)
            db.set_batch_song(batch_id, str(song))
            log.info("Batch %d song: %s", batch_id, song)
        elif is_retry:
            # Validate the existing song path is still allowed.
            from .song import validate_song_path
            try:
                validate_song_path(channel, song_path)
            except ValueError as exc:
                log.warning("Retry batch %d: stored song invalid (%s); re-picking", batch_id, exc)
                song = select_song(channel, _batch_song_metadata(db, batch_id), settings)
                db.set_batch_song(batch_id, str(song))
                log.info("Batch %d song: %s", batch_id, song)

        final_path = render_final(db, batch_id, channel, cfg, settings,
                                  comments_enabled=comments_enabled)
        db.set_batch_status(batch_id, "finalized")
        print(f"\n[render] FINAL MP4: {final_path}")
        return str(final_path)
    except KeyboardInterrupt:
        db.mark_batch_failed(batch_id, "Interrupted by user.")
        raise
    except Exception as exc:  # noqa: BLE001 - record and re-raise
        db.mark_batch_failed(batch_id, f"{exc.__class__.__name__}: {exc}")
        log.error("Batch %d failed: %s", batch_id, exc)
        raise


def _with_production_lock(db: Database, settings, fn):
    lock = ProductionLock(settings.data_dir / "production.lock")
    try:
        lock.acquire()
    except ProductionLockError as exc:
        log.error("%s", exc)
        print(f"[lock] {exc}")
        return
    try:
        fn(lock)
    finally:
        lock.release()


def run_batch_cycle(db: Database, settings, url_provider,
                    interactive: bool = True, forced_channel: str | None = None) -> None:
    """One full batch: collect (classification picks channel) -> render."""
    def _cycle(lock) -> None:
        channel, source_ids = collect_batch_sources(
            db, settings, url_provider, interactive=interactive,
            forced_channel=forced_channel,
        )
        log.info("Collected %d sources; batch channel: %s", len(source_ids), channel)
        cfg = load_channel_config(channel)
        batch_id = create_batch(db, settings, channel, source_ids)
        log.info("Batch %d created (%s)", batch_id, channel)
        run_batch_pipeline(db, settings, cfg, batch_id, channel)

    _with_production_lock(db, settings, _cycle)


def retry_batch(db: Database, settings, batch_id: int) -> bool:
    """Retry a previously failed/aborted batch using its stored clips."""
    row = db.batch(batch_id)
    if row is None:
        print(f"[retry] Batch {batch_id} not found.")
        return False
    channel = row["channel"]
    if channel not in ALLOWED_CHANNELS:
        print(f"[retry] Batch {batch_id} has unknown channel {channel!r}.")
        return False
    cfg = load_channel_config(channel)

    success = [False]

    def _retry(lock) -> None:
        clips = db.clips_in_batch(batch_id)
        if len(clips) != 3:
            print(f"[retry] Batch {batch_id} has {len(clips)} clips; need exactly 3.")
            return
        db.set_batch_status(batch_id, "retrying")
        run_batch_pipeline(db, settings, cfg, batch_id, channel, is_retry=True)
        success[0] = True

    _with_production_lock(db, settings, _retry)
    return success[0]


def _manual_url_provider():
    try:
        return input("\nPaste a TikTok URL (Enter to stop collection, "
                     "/retry <id> to retry a batch): ").strip()
    except EOFError:
        return ""


def _ask_forced_channel() -> str | None:
    """Startup prompt: let the operator pin every link to one channel and
    skip AI classification, for sessions where they already know what
    they're dropping (e.g. only jjk clips today)."""
    print("\nQaysi turdagi linklarni tashlaysiz?")
    for idx, ch in enumerate(ALLOWED_CHANNELS, start=1):
        print(f"  {idx}. {ch}")
    print(f"  {len(ALLOWED_CHANNELS) + 1}. Auto (AI hashtag/matn bo'yicha aniqlasin)")
    try:
        raw = input("Tanlang (Enter = Auto): ").strip()
    except EOFError:
        raw = ""
    if not raw:
        return None
    try:
        idx = int(raw)
    except ValueError:
        return None
    if 1 <= idx <= len(ALLOWED_CHANNELS):
        return ALLOWED_CHANNELS[idx - 1]
    return None


def run_engine(db: Database, settings) -> None:
    interactive = True
    forced_channel = _ask_forced_channel()
    if forced_channel:
        log.info("Manual channel mode: every link will be tagged '%s' (AI classification skipped).",
                 forced_channel)
    if settings.collect_sources:
        from .telegram import TelegramWatcher

        watcher = TelegramWatcher(settings)
        # Log in in the main thread so the phone/code prompts are deterministic.
        try:
            watcher.login()
        except Exception as exc:  # noqa: BLE001
            log.error("Telegram login failed: %s", exc)
            raise

        url_queue: "queue.Queue[str]" = queue.Queue()

        def watch_loop() -> None:
            try:
                watcher.watch(lambda url, _ctx: url_queue.put(url))
            except Exception as exc:  # noqa: BLE001
                log.error("Telegram watcher stopped: %s", exc)

        thread = threading.Thread(target=watch_loop, daemon=True, name="telegram-watch")
        thread.start()
        log.info("Watching Telegram; waiting for TikTok links...")

        def telegram_provider() -> str | None:
            try:
                return url_queue.get(timeout=1.0)
            except queue.Empty:
                return None

        provider = telegram_provider
        interactive = False
    else:
        provider = _manual_url_provider

    while True:
        try:
            run_batch_cycle(db, settings, provider, interactive=interactive,
                            forced_channel=forced_channel)
        except RetryRequested as req:
            print(f"\n[retry] Retrying batch {req.batch_id}...")
            retry_batch(db, settings, req.batch_id)
        except CollectionAborted as exc:
            log.info("Collection aborted: %s", exc)
            break
        except KeyboardInterrupt:
            log.info("Interrupted by user.")
            break
        except GeminiError as exc:
            log.error("Batch aborted (Gemini): %s", exc)
        except Exception as exc:  # noqa: BLE001
            log.error("Batch failed: %s", exc)
        print("\n--- Ready for the next batch. ---")
        if not interactive:
            # Telegram mode gives no further prompt, which reads as "frozen".
            # It isn't: it's silently polling the queue for the next 3 links.
            print("[collect] Waiting for 3 new TikTok links from Telegram...")


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    try:
        settings = load_settings()
    except SystemExit as exc:
        print(f"[config] {exc}", file=sys.stderr)
        return 1

    logger.setup_logging(settings.logs_dir)
    log.info("RankForge started | COLLECT_SOURCES=%s", settings.collect_sources)

    if not ffmpeg_available():
        log.warning("ffmpeg was not found on PATH. Rendering will fail until it is installed.")

    db = Database(settings.data_dir / "rankforge.db")

    if not settings.use_shorts_engine:
        log.warning("USE_SHORTS_ENGINE=0: automated engine disabled. Exiting.")
        return 0

    if not argv:
        run_engine(db, settings)
    elif argv[0] in ("/retry", "retry"):
        if len(argv) < 2 or not argv[1].isdigit():
            print("Usage: python -m rankforge.main /retry <batch_id>")
            return 1
        ok = retry_batch(db, settings, int(argv[1]))
        return 0 if ok else 1
    elif argv == ["--check"] or argv == ["-c"]:
        _run_check(settings)
    else:
        # CLI mode: process one URL and stop (useful for testing).
        from .batch import ingest_url
        for url in argv:
            ingested = ingest_url(url, db, settings)
            if ingested:
                print(f"ingested -> {ingested}")
    return 0


def _run_check(settings) -> None:
    """Offline diagnostics: config, assets, ffmpeg, readiness."""
    from .readiness import check_readiness
    from .song import available_songs
    from .validation import ffmpeg_available, ffprobe_available

    result = check_readiness(settings)
    total_songs = sum(len(available_songs(ch)) for ch in ALLOWED_CHANNELS)
    print(f"Gemini model: {settings.gemini_model}")
    print(f"Gemini keys configured: {len(settings.gemini_api_keys)}")
    print(f"Mock comments (tests only): {settings.mock_comments}")
    print(f"ffmpeg: {'OK' if ffmpeg_available() else 'MISSING'}")
    print(f"ffprobe: {'OK' if ffprobe_available() else 'MISSING'}")
    print(f"songs available: {total_songs}")
    if not settings.telegram_api_id:
        print("WARNING: TELEGRAM_API_ID not set")
    if not settings.telegram_api_hash:
        print("WARNING: TELEGRAM_API_HASH not set")
    if not settings.telegram_target_group:
        print("WARNING: TELEGRAM_TARGET_GROUP not set")
    if settings.gemini_api_keys or settings.mock_comments:
        print("Gemini comments: OK")
    else:
        print("WARNING: no GEMINI_API_KEY set and RANKFORGE_MOCK_COMMENTS=0 "
              "(JJK/Invincible batches will FAIL LOUDLY, never commentless)")
    print("\nReadiness:")
    for key in result["missing"]:
        print(f"  MISSING {key}")
    for key in result["placeholders"]:
        print(f"  PLACEHOLDER {key}")
    for key in result.get("warnings", []):
        print(f"  WARNING {key}")
    if not result["missing"]:
        print("  All required assets present.")


if __name__ == "__main__":
    raise SystemExit(main())
