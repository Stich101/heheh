"""Output validation: final MP4 must be real, playable and structurally sound.

Uses ffprobe. A final video that fails validation is never shipped.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import logger

log = logger.get_logger("validation")

# Common Windows FFmpeg install locations (searched in order).
# The first one found wins. shutil.which is tried first (PATH).
_COMMON_FFMPEG_PATHS = [
    r"C:\ffmpeg\bin",
    r"C:\Program Files\ffmpeg\bin",
    r"C:\Program Files (x86)\ffmpeg\bin",
    r"C:\Program Files\Shotcut",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Microsoft\WinGet\Links"),
    os.path.join(os.environ.get("USERPROFILE", ""), r"ffmpeg\bin"),
]


def _find_ffmpeg_binary(name: str) -> str:
    """Find ffmpeg/ffprobe on PATH or in common Windows locations."""
    path = shutil.which(name)
    if path:
        return path
    for base in _COMMON_FFMPEG_PATHS:
        if not base:
            continue
        candidate = Path(base) / f"{name}.exe"
        if candidate.exists():
            return str(candidate)
    return name  # let the subprocess call fail with a clear error


FFPROBE = _find_ffmpeg_binary("ffprobe")
FFMPEG = _find_ffmpeg_binary("ffmpeg")


class ValidationError(Exception):
    """Raised when a media file fails validation."""


def ffmpeg_available() -> bool:
    return _find_ffmpeg_binary("ffmpeg") != "ffmpeg"


def ffprobe_available() -> bool:
    return _find_ffmpeg_binary("ffprobe") != "ffprobe"


def probe(path: str | Path) -> dict:
    """Return ffprobe JSON for a media file, or raise ValidationError."""
    if not Path(path).exists():
        raise ValidationError(f"File does not exist: {path}")
    if Path(path).stat().st_size == 0:
        raise ValidationError(f"File is empty: {path}")
    cmd = [
        FFPROBE, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except FileNotFoundError as exc:
        raise ValidationError("ffprobe is not installed. Install FFmpeg and retry.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValidationError(f"ffprobe timed out on {path}") from exc
    if result.returncode != 0:
        raise ValidationError(f"ffprobe failed on {path}: {result.stderr.strip()[:300]}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"ffprobe returned unparseable output for {path}") from exc


@dataclass
class StreamInfo:
    kind: str
    codec: str
    width: int = 0
    height: int = 0
    duration: float = 0.0


@dataclass
class MediaInfo:
    duration: float = 0.0
    streams: list[StreamInfo] = field(default_factory=list)
    raw: dict = field(default_factory=dict)

    def video(self) -> StreamInfo | None:
        return next((s for s in self.streams if s.kind == "video"), None)

    def audio(self) -> StreamInfo | None:
        return next((s for s in self.streams if s.kind == "audio"), None)


def inspect(path: str | Path) -> MediaInfo:
    data = probe(path)
    info = MediaInfo(raw=data)
    try:
        info.duration = float(data.get("format", {}).get("duration", 0.0) or 0.0)
    except (TypeError, ValueError):
        info.duration = 0.0
    for stream in data.get("streams", []):
        codec = stream.get("codec_type", "")
        stream_info = StreamInfo(
            kind=codec,
            codec=str(stream.get("codec_name", "")),
            width=int(stream.get("width") or 0),
            height=int(stream.get("height") or 0),
            duration=0.0,
        )
        raw_duration = stream.get("duration")
        if raw_duration:
            try:
                stream_info.duration = float(raw_duration)
            except (TypeError, ValueError):
                pass
        info.streams.append(stream_info)
    return info


def _parse_frame_rate(raw) -> float | None:
    """Parse an ffprobe frame-rate string like '30/1' or '30000/1001'."""
    if not raw:
        return None
    try:
        num, _, den = str(raw).partition("/")
        num, den = float(num), float(den or 1)
        if den == 0:
            return None
        return num / den
    except (TypeError, ValueError):
        return None


def validate_final(path: str | Path, *, expected_duration: float | None = None,
                   width: int | None = None, height: int | None = None,
                   video_codec: str = "h264", pix_fmt: str = "yuv420p",
                   require_cfr: bool = True,
                   audio_codec: str = "aac", audio_sample_rate: int = 48000,
                   duration_tolerance_s: float = 1.5) -> MediaInfo:
    """Strictly validate the final MP4 and return its MediaInfo.

    Enforces the production profile: 1080x1920, H.264, yuv420p, constant frame
    rate, AAC audio @ 48 kHz. Pass explicit ``width/height`` etc. to validate a
    non-production render (tests only). Raises ValidationError on any failure.
    """
    media = inspect(path)
    if not media.video():
        raise ValidationError("Final MP4 has no video stream.")
    if not media.audio():
        raise ValidationError("Final MP4 has no audio stream.")

    video = media.video()
    audio = media.audio()

    if video.codec != video_codec:
        raise ValidationError(
            f"Final MP4 video codec is {video.codec!r}, expected {video_codec!r}."
        )

    if width is not None and video.width != width:
        raise ValidationError(
            f"Final MP4 width is {video.width}, expected {width}."
        )
    if height is not None and video.height != height:
        raise ValidationError(
            f"Final MP4 height is {video.height}, expected {height}."
        )

    if pix_fmt:
        raw_pix_fmt = video_raw_pix_fmt(path)
        if raw_pix_fmt != pix_fmt:
            raise ValidationError(
                f"Final MP4 pixel format is {raw_pix_fmt!r}, expected {pix_fmt!r}."
            )

    if require_cfr:
        r = _parse_frame_rate(stream_raw(path, "r_frame_rate"))
        avg = _parse_frame_rate(stream_raw(path, "avg_frame_rate"))
        if r is None or avg is None or abs(r - avg) > 1e-6:
            raise ValidationError(
                f"Final MP4 is not constant frame rate (r_frame_rate={r}, "
                f"avg_frame_rate={avg})."
            )

    if audio.codec != audio_codec:
        raise ValidationError(
            f"Final MP4 audio codec is {audio.codec!r}, expected {audio_codec!r}."
        )

    if audio_sample_rate is not None:
        sample_rate = audio_raw_sample_rate(path)
        if sample_rate != audio_sample_rate:
            raise ValidationError(
                f"Final MP4 audio sample rate is {sample_rate}, expected "
                f"{audio_sample_rate}."
            )

    if media.duration <= 0:
        raise ValidationError("Final MP4 reports zero/negative duration.")

    if expected_duration is not None:
        delta = abs(media.duration - expected_duration)
        if delta > duration_tolerance_s:
            raise ValidationError(
                f"Final MP4 duration {media.duration:.2f}s differs from expected "
                f"{expected_duration:.2f}s by {delta:.2f}s (tolerance {duration_tolerance_s:.1f}s)."
            )

    return media


def validate_production_final(path: str | Path, *, expected_duration: float | None,
                              width: int = 1080, height: int = 1920,
                              duration_tolerance_s: float = 1.5) -> MediaInfo:
    """Strict full production profile: 1080x1920, H.264, yuv420p, CFR, AAC 48k."""
    return validate_final(
        path,
        expected_duration=expected_duration,
        width=width,
        height=height,
        video_codec="h264",
        pix_fmt="yuv420p",
        require_cfr=True,
        audio_codec="aac",
        audio_sample_rate=48000,
        duration_tolerance_s=duration_tolerance_s,
    )


def _stream_raw_value(path: str | Path, field: str):
    data = probe(path)
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video":
            return stream.get(field)
    return None


def video_raw_pix_fmt(path: str | Path) -> str:
    value = _stream_raw_value(path, "pix_fmt")
    return str(value or "")


def stream_raw(path: str | Path, field: str) -> str:
    value = _stream_raw_value(path, field)
    return str(value or "")


def audio_raw_sample_rate(path: str | Path) -> int:
    data = probe(path)
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "audio":
            try:
                return int(stream.get("sample_rate") or 0)
            except (TypeError, ValueError):
                return 0
    return 0
