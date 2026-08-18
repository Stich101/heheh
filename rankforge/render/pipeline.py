"""FFmpeg render orchestration.

Two passes + mux:
1. master video (background + full-canvas clips + header + progressive ranking
   list + watermark + footer; no CTA video)
2. master audio (one continuous song + ONE ding at clip-#3 start + intro audio
   + outro "subscribe for more" over the end with ducking)
3. mux into the final MP4, then validate.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from .. import logger
from ..config import Settings, asset_path, GEMINI_CHANNELS
from ..db import Database
from .. import emoji as emoji_mod
from ..song import CLIP_AUDIO_SENTINEL, validate_song_path
from ..user_processing import ClipSettings
from ..validation import inspect, validate_production_final, FFMPEG as VALIDATION_FFMPEG
from . import filters
from .overlays import (
    render_header,
    render_ranking_list,
    render_footer,
    render_watermark,
    render_comment,
)
from .timing import build_timeline

log = logger.get_logger("render")

FFMPEG = VALIDATION_FFMPEG


class RenderError(Exception):
    """Raised when any rendering step fails."""


def _run_ffmpeg(args: list[str], label: str) -> None:
    log.info("ffmpeg [%s] -> %s", label, args[-1])
    try:
        result = subprocess.run(args, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise RenderError("ffmpeg is not installed. Install FFmpeg and retry.") from exc
    if result.returncode != 0:
        tail = (result.stderr or result.stdout).strip().splitlines()[-12:]
        raise RenderError(f"ffmpeg {label} failed (rc={result.returncode}):\n" + "\n".join(tail))


def _clip_settings_from_row(row) -> ClipSettings:
    return ClipSettings(
        trim_start=float(row["trim_start"] or 0.0),
        trim_end=float(row["trim_end"] or 0.0),
        placement=int(row["placement"] or 0),
        speed=float(row["speed"] or 1.0),
        mirror=bool(row["mirror"]),
        zoom=float(row["zoom"] or 1.0),
        crop=row["crop"] or "",
        grain=float(row["grain"] or 0.0),
        pitch=float(row["pitch"] or 0.0),
        color_correction=row["color_correction"] or "",
        rotate=int(row["rotate"] or 0),
    )


def _clip_display_name(db: Database, row) -> str:
    """Extract a clean ranking-row name for a clip from its source metadata.

    Hashtags are stripped, whitespace collapsed, and long titles are truncated
    so the ranking row stays on one line.
    """
    src = db.source(int(row["source_id"])) if row["source_id"] else None
    raw = ""
    if src is not None:
        raw = (src["title"] or src["description"] or "").strip()
    name = re.sub(r"#\S+", " ", raw).strip()
    name = re.sub(r"\s+", " ", name)
    name = re.sub(r"\.+$", "", name)
    if len(name) > 30:
        name = name[:29].rstrip() + "…"
    return name


def format_song_name(song_path) -> str:
    """Format the active song's filename stem into a readable Song: label."""
    stem = Path(song_path).stem
    stem = re.sub(r"[_-]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem.title() if stem else "Original Sound"


# ---------------------------------------------------------------------------
# Asset resolution
# ---------------------------------------------------------------------------


def resolve_required(channel: str, cfg: dict, key: str) -> str:
    rel = cfg.get("assets", {}).get(key)
    if not rel:
        raise RenderError(f"Channel {channel}: assets.{key} is not configured")
    path = asset_path(channel, rel)
    if not path.exists():
        raise RenderError(f"Channel {channel}: required asset missing: {path}")
    return str(path)


def resolve_optional(channel: str, cfg: dict, key: str) -> str | None:
    rel = cfg.get("assets", {}).get(key)
    if not rel:
        return None
    path = asset_path(channel, rel)
    if not path.exists():
        log.warning("Channel %s: optional asset missing (%s): %s", channel, key, path)
        return None
    return str(path)


# ---------------------------------------------------------------------------
# Per-clip processing
# ---------------------------------------------------------------------------


def process_clip(db: Database, clip_id: int, channel: str, cfg: dict,
                 settings: Settings) -> float:
    """Render one processed clip (trim + effects + full-canvas blur framing).

    Returns its duration.
    """
    row = db.clip(clip_id)
    if row is None:
        raise RenderError(f"Clip {clip_id} not found")
    cs = _clip_settings_from_row(row)
    if cs.placement not in (1, 2, 3):
        raise RenderError(f"Clip {clip_id} has invalid placement {cs.placement}")

    source = row["local_path"]
    if not source or not Path(source).exists():
        raise RenderError(f"Clip {clip_id} source file missing: {source}")

    pip = cfg["pip"]
    canvas_w = int(cfg["timing"]["canvas_w"])
    canvas_h = int(cfg["timing"]["canvas_h"])
    clip_dir = settings.output_dir / "clips"
    clip_dir.mkdir(parents=True, exist_ok=True)
    processed_path = clip_dir / f"clip_{clip_id}_{cs.placement}.mp4"

    video_filter = filters.build_clip_video_filters(
        cs, pip["w"], pip["h"], canvas_w=canvas_w, canvas_h=canvas_h,
        pip_x=pip["x"], pip_y=pip["y"],
    )

    source_media = inspect(source)
    has_audio = source_media.audio() is not None

    args = [FFMPEG, "-y", "-i", str(source)]
    if has_audio:
        audio_filter = filters.build_clip_audio_filters(cs)
        # Reference template fades each clip's own audio out over the last
        # 0.4s so clips join without a click; output is 48 kHz stereo.
        duration = (cs.trim_end - cs.trim_start) / cs.speed if cs.speed else 0.0
        fade = min(filters.CLIP_AUDIO_FADE_OUT, max(0.0, duration))
        if fade > 0:
            audio_filter += f",afade=t=out:st={max(0.0, duration - fade):.3f}:d={fade:.3f}"
        audio_filter += ",aresample=48000,aformat=channel_layouts=stereo"
        args += ["-filter_complex", f"[0:v]{video_filter}[vout];[0:a]{audio_filter}[aout]",
                 "-map", "[vout]", "-map", "[aout]"]
        args += ["-c:a", "aac", "-b:a", "160k"]
    else:
        log.warning("Clip %d source has no audio track; processing video-only", clip_id)
        args += ["-filter_complex", f"[0:v]{video_filter}[vout]", "-map", "[vout]"]
    args += [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        str(processed_path),
    ]
    _run_ffmpeg(args, "process_clip")

    media = inspect(processed_path)
    duration = media.duration
    db.update_clip(clip_id, processed_path=str(processed_path), status="processed")
    log.info("Processed clip %d -> %s (%.2fs)", clip_id, processed_path, duration)
    return duration


# ---------------------------------------------------------------------------
# Final assembly
# ---------------------------------------------------------------------------


def _resolve_comments(db: Database, clip_id: int, channel: str, cfg: dict,
                      segment_start: float, segment_end: float,
                      overlay_dir: Path) -> list[dict]:
    """Render each comment PNG and map timestamps into the master timeline."""
    rows = db.comments_for_clip(clip_id)
    mapped: list[dict] = []
    for row in rows:
        start = segment_start + float(row["start_s"] or 0.0)
        end = segment_start + float(row["end_s"] or 0.0)
        start = max(segment_start, min(start, segment_end))
        end = max(segment_start, min(end, segment_end))
        if end <= start:
            continue
        path = render_comment(channel, cfg, row["text"], overlay_dir)
        mapped.append({"path": str(path), "start": start, "end": end, "clip_id": clip_id})
    return mapped


def render_final(db: Database, batch_id: int, channel: str, cfg: dict,
                 settings: Settings, comments_enabled: bool = True) -> str:
    """Assemble and render the final ranking MP4. Returns the final path."""
    clips = db.clips_in_batch(batch_id)
    if len(clips) != 3:
        raise RenderError(f"Batch {batch_id} has {len(clips)} clips; exactly 3 required.")

    for row in clips:
        if not (row["creator"] or "").strip():
            raise RenderError(
                f"Clip {row['id']} has no creator credit. Blocked from final production."
            )
        if not row["processed_path"] or not Path(row["processed_path"]).exists():
            raise RenderError(
                f"Clip {row['id']} is not processed (missing processed file)."
            )

    timing = cfg["timing"]
    canvas_w = int(timing["canvas_w"])
    canvas_h = int(timing["canvas_h"])
    fps = int(timing.get("fps", 30))

    intermediates_dir = settings.output_dir / "_intermediates" / f"batch_{batch_id}"
    intermediates_dir.mkdir(parents=True, exist_ok=True)
    output_channel_dir = settings.output_dir / channel
    output_channel_dir.mkdir(parents=True, exist_ok=True)

    background = resolve_required(channel, cfg, "background")
    outro_audio = resolve_optional(channel, cfg, "outro_audio")
    ding = resolve_optional(channel, cfg, "ding")
    intro_audio_asset = resolve_optional(channel, cfg, "intro_audio")

    # Ranking audio: ONE song for the whole batch (validated to live inside the
    # allowed dirs), or TikTok original sound when the batch uses clip audio.
    batch_row = db.batch(batch_id)
    song_path = (batch_row["song_path"] or "") if batch_row else ""
    clip_audio_mode = song_path == CLIP_AUDIO_SENTINEL
    if clip_audio_mode:
        song_name = "Original Sound"
    else:
        if not song_path or not Path(song_path).exists():
            raise RenderError(f"Batch {batch_id} has no valid song. Cannot render.")
        try:
            validate_song_path(channel, song_path)
        except ValueError as exc:
            raise RenderError(
                f"Batch {batch_id} song {song_path!r} is outside assets/<channel>/songs or "
                "assets/_shared/songs. Songs are never substituted."
            ) from exc
        song_name = format_song_name(song_path)

    clip_rows = []
    for row in clips:
        media = inspect(row["processed_path"])
        clip_rows.append({
            "placement": int(row["placement"]),
            "processed_path": row["processed_path"],
            "creator": (row["creator"] or "").strip(),
            "clip_duration": media.duration,
        })

    # The ranking audio (ding + "ranking the best ..." mp3) defines the audio
    # intro window (see timing.py): its real length drives timeline.intro_end.
    # The "subscribe for more" mp3 (when present) defines the outro window.
    intro_audio_duration = None
    if intro_audio_asset:
        try:
            intro_audio_duration = inspect(intro_audio_asset).duration
        except Exception as exc:  # noqa: BLE001 - fall back to no duck window
            log.warning("Could not read intro_audio duration (%s): %s", intro_audio_asset, exc)

    outro_audio_duration = None
    if outro_audio:
        try:
            outro_audio_duration = inspect(outro_audio).duration
        except Exception as exc:  # noqa: BLE001 - fall back to no outro window
            log.warning("Could not read outro_audio duration (%s): %s", outro_audio, exc)

    timeline = build_timeline(clip_rows, cfg,
                              intro_audio_duration=intro_audio_duration,
                              outro_audio_duration=outro_audio_duration)
    log.info("Timeline: intro [0..%.2f] ranking [%.2f..%.2f] outro [%.2f..%.2f] total %.2f",
             timeline.intro_end, timeline.ranking_start, timeline.ranking_end,
             timeline.outro_start, timeline.outro_end, timeline.total)

    overlay_dir = settings.output_dir / "overlays"
    overlay_dir.mkdir(parents=True, exist_ok=True)

    # --- Template overlays -------------------------------------------------
    # Header: 'Ranking the best / <THEME> / Edits / (wait for the last one)'.
    header_subject = cfg.get("display_name") or channel
    header_path = str(render_header(channel, cfg, header_subject, overlay_dir))

    # Progressive ranking list: clip names are extracted from source metadata;
    # one PNG per reveal state (#3 only, then #3+#2, then all three).
    clips_meta = [
        {"placement": int(row["placement"]), "name": _clip_display_name(db, row)}
        for row in clips
    ]
    ranking: dict[int, str] = {}
    for placement in (3, 2, 1):
        ranking[placement] = str(
            render_ranking_list(channel, cfg, clips_meta, placement, overlay_dir)
        )

    # Footer per segment: Song + CC. Creator missing -> blocked earlier, so
    # render_footer must never return None here; we still guard defensively.
    footer: dict[int, str] = {}
    for row in clips:
        segment = timeline.segment_for_placement(int(row["placement"]))
        if segment is None:
            continue
        path = render_footer(channel, cfg, song_name, row["creator"], overlay_dir)
        if path is not None:
            footer[int(row["placement"])] = str(path)

    watermark_path = str(render_watermark(channel, cfg, overlay_dir))

    # Comments (JJK / Invincible only)
    comments: list[dict] = []
    if comments_enabled and channel in GEMINI_CHANNELS:
        for row in clips:
            segment = timeline.segment_for_placement(int(row["placement"]))
            if segment is None:
                continue
            try:
                mapped = _resolve_comments(db, int(row["id"]), channel, cfg,
                                           segment.start, segment.end, overlay_dir)
            except emoji_mod.MissingEmojiError as exc:
                raise RenderError(str(exc)) from exc
            if not mapped:
                raise RenderError(
                    f"Clip {row['id']} ({channel}) has no comments. "
                    "Comment-generation channels must produce at least one "
                    "comment per clip; missing comments fail the batch loudly."
                )
            comments.extend(mapped)

    video_assets = filters.MasterVideoAssets(
        background=background,
        clips=timeline.ordered_segments(),
        header=header_path,
        ranking=ranking,
        footer=footer,
        watermark=watermark_path,
        comments=comments,
        intro=None,
    )
    video_inputs, video_graph = filters.build_master_video_graph(cfg, timeline, video_assets)

    video_path = intermediates_dir / "master_video.mp4"
    vargs = [FFMPEG, "-y"]
    for inp in video_inputs:
        vargs += inp.flags + ["-i", inp.path]
    vargs += [
        "-filter_complex", video_graph,
        "-map", "[vout]",
        "-t", f"{timeline.total:.3f}",
        "-r", str(fps),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-an",
        str(video_path),
    ]
    _run_ffmpeg(vargs, "master_video")

    # Audio pass. In TikTok-original-sound mode each processed clip keeps its
    # own audio, back-to-back in placement order (#3 -> #2 -> #1).
    if clip_audio_mode:
        clip_audio = [
            {
                "path": segment.clip_path,
                "start": segment.start,
                "duration": segment.clip_duration,
            }
            for segment in timeline.ordered_segments()
        ]
    else:
        clip_audio = None
    audio_inputs, audio_graph = filters.build_master_audio_graph(
        cfg, timeline, song_path,
        ding=ding,
        intro_audio=intro_audio_asset,
        outro_audio=outro_audio,
        clip_audio=clip_audio,
    )
    audio_path = intermediates_dir / "master_audio.m4a"
    aargs = [FFMPEG, "-y"]
    for inp in audio_inputs:
        aargs += inp.flags + ["-i", inp.path]
    aargs += [
        "-filter_complex", audio_graph,
        "-map", "[aout]",
        "-t", f"{timeline.total:.3f}",
        "-c:a", "aac", "-b:a", "192k",
        str(audio_path),
    ]
    _run_ffmpeg(aargs, "master_audio")

    # Mux to the final production path: output/<channel>/final_video_YYYYMMDD_HHMMSS.mp4
    final_name = f"final_video_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
    final_path = output_channel_dir / final_name
    mux_args = [
        FFMPEG, "-y",
        "-i", str(video_path),
        "-i", str(audio_path),
        "-c:v", "copy", "-c:a", "copy",
        "-movflags", "+faststart",
        str(final_path),
    ]
    _run_ffmpeg(mux_args, "mux")

    validate_production_final(final_path, expected_duration=timeline.total)
    _write_sidecar(final_path, db, batch_id, channel, timeline, comments_enabled)
    log.info("Final MP4 validated: %s (%.2fs)", final_path, timeline.total)
    return str(final_path)


def _write_sidecar(final_path: Path, db: Database, batch_id: int, channel: str,
                   timeline, comments_enabled: bool) -> None:
    """Write a JSON sidecar describing the finished batch next to the MP4."""
    batch_row = db.batch(batch_id)
    clips = []
    for row in db.clips_in_batch(batch_id):
        comments = [dict(c) for c in db.comments_for_clip(int(row["id"]))]
        clips.append({
            "clip_id": row["id"],
            "source_url": row["source_url"],
            "creator": row["creator"],
            "placement": row["placement"],
            "rank_title": _clip_display_name(db, row),
            "trim_start": row["trim_start"],
            "trim_end": row["trim_end"],
            "effects": {
                "speed": row["speed"], "mirror": row["mirror"], "zoom": row["zoom"],
                "crop": row["crop"], "grain": row["grain"], "pitch": row["pitch"],
                "color_correction": row["color_correction"], "rotate": row["rotate"],
            },
            "processed_path": row["processed_path"],
            "comments": comments,
        })
    sidecar = {
        "batch_id": batch_id,
        "channel": channel,
        "subject": batch_row["subject"] if batch_row else None,
        "song": batch_row["song_path"] if batch_row else None,
        "comments_enabled": comments_enabled,
        "timeline": {
            "intro_end": timeline.intro_end,
            "ranking_start": timeline.ranking_start,
            "ranking_end": timeline.ranking_end,
            "song_fade_start": timeline.song_fade_start,
            "outro_start": timeline.outro_start,
            "outro_end": timeline.outro_end,
            "total": timeline.total,
        },
        "clips": clips,
    }
    sidecar_path = final_path.with_suffix(".json")
    with open(sidecar_path, "w", encoding="utf-8") as fh:
        json.dump(sidecar, fh, indent=2, ensure_ascii=False)
    log.info("Wrote sidecar: %s", sidecar_path)