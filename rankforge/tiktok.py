"""TikTok download + metadata extraction via yt-dlp.

Bounded retries only. Failures are preserved and surfaced, never retried forever.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yt_dlp

from . import logger
from .config import Settings
from . import urls as urlutil
from .creator import normalize_creator

log = logger.get_logger("tiktok")

MAX_DOWNLOAD_ATTEMPTS = 3

# TikTok anti-bot blocks plain HTTP; impersonation (curl_cffi) is used when
# available so yt-dlp can bypass the JS challenge.
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_DEFAULT_OPTS = {
    # Cap at 720p: TikTok's raw 4K exports otherwise download in full and
    # every ffmpeg pass downstream (frame-fit, overlays, effects) runs much
    # slower on that resolution than the final 1080x1920 output needs. 720p
    # is plenty of source resolution once it's scaled into the PIP region.
    "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720]/mp4/best",
    "noplaylist": True,
    "no_warnings": True,
    "quiet": True,
    "merge_output_format": "mp4",
    "socket_timeout": 45,
    "http_headers": {"User-Agent": _BROWSER_UA},
    "retries": 0,  # we bound retries ourselves
    "fragment_retries": 0,
    "concurrent_fragment_downloads": 1,
}


def _impersonate_opts() -> dict:
    """Enable browser impersonation when curl_cffi is installed.

    yt-dlp's Python API (YoutubeDL(opts)) requires ``opts["impersonate"]`` to
    already be an ``ImpersonateTarget`` instance in recent yt-dlp versions -
    NOT a plain string and NOT a dict. Only the CLI (--impersonate chrome)
    converts a string to ImpersonateTarget for you; going through the opts
    dict directly skips that conversion, and YoutubeDL.__init__ hits
    ``assert isinstance(target, ImpersonateTarget)`` in
    yt_dlp/networking/impersonate.py before the download even starts,
    raising an AssertionError with no message. A dict has the same problem
    plus gets stringified verbatim into an unhelpful "Impersonate target
    "{'target': 'chrome', ...}" is not available" error.

    We don't pin an exact browser version: the specific Chrome fingerprint
    versions curl_cffi ships vary by build, so we ask for any available
    Chrome target and let curl_cffi pick one it actually has.
    """
    try:
        import curl_cffi  # noqa: F401
    except ImportError:
        return {}
    try:
        import yt_dlp
        version = tuple(int(p) for p in yt_dlp.version.__version__.split(".")[:3])
        if version >= (2024, 4, 9):
            try:
                from yt_dlp.networking.impersonate import ImpersonateTarget
                return {"impersonate": ImpersonateTarget.from_str("chrome")}
            except Exception:  # pragma: no cover - API differs across versions
                return {"impersonate": "chrome"}
    except Exception:  # pragma: no cover - defensive
        pass
    return {}


class DownloadError(Exception):
    """Raised when a download fails; carries a stable reason."""


class NotAVideoError(DownloadError):
    """Raised when the URL points to a TikTok photo/non-video page."""


@dataclass
class DownloadResult:
    video_id: str
    normalized_url: str
    creator: str
    title: str
    description: str
    hashtags: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    local_path: str = ""
    file_sha256: str = ""
    webpage_url: str = ""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_hashtags(info: dict) -> list[str]:
    tags: list[str] = []
    raw = info.get("tags") or []
    for tag in raw:
        tag = str(tag).lstrip("#").strip()
        if tag:
            tags.append(tag)
    # Fallback: hashtags embedded in the description.
    description = info.get("description") or ""
    tags.extend(re.findall(r"#([\w]+)", description))
    seen: set[str] = set()
    ordered: list[str] = []
    for tag in tags:
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            ordered.append(tag)
    return ordered


def _build_opts(settings: Settings, download_dir: Path, video_id_hint: str | None) -> dict:
    opts = dict(_DEFAULT_OPTS)
    opts.update(_impersonate_opts())
    if settings.ytdlp_cookies_file and Path(settings.ytdlp_cookies_file).exists():
        opts["cookiefile"] = settings.ytdlp_cookies_file
    outtmpl = download_dir / (f"{video_id_hint}.%(ext)s" if video_id_hint else "%(id)s.%(ext)s")
    opts["outtmpl"] = str(outtmpl)
    return opts


def _is_impersonate_unavailable(exc: Exception) -> bool:
    """True if curl_cffi/yt-dlp reports the requested impersonation target
    isn't compiled in on this machine. This is a permanent local
    configuration issue, not a transient network condition - retrying with
    the same options will fail identically every time."""
    message = str(exc).lower()
    return "impersonate target" in message and "not available" in message


def _is_transient(exc: Exception) -> bool:
    message = str(exc).lower()
    if _is_impersonate_unavailable(exc):
        return False
    transient_markers = (
        "timed out", "timeout", "network is unreachable", "connection",
        "403", "429", "500", "501", "502", "503", "504", "505",
        "unexpected error", "temporarily",
        "ssl", "tls", "read timed out",
        "universal data for rehydration", "unexpected response from webpage",
        "challenge", "blocked", "frequently",
    )
    return any(marker in message for marker in transient_markers)


def download_tiktok(url: str, settings: Settings) -> DownloadResult:
    """Download a TikTok video with bounded retries and return extracted metadata.

    Raises:
        NotAVideoError  - URL is a photo / not a video
        DownloadError   - persistent failure after MAX_DOWNLOAD_ATTEMPTS
    """
    if not urlutil.is_tiktok_url(url):
        raise DownloadError(f"Not a TikTok URL: {url[:120]!r}")
    if urlutil.is_photo_link(url):
        raise NotAVideoError("TikTok photo links are not videos")

    normalized = urlutil.normalize_url(url)
    video_id_hint = urlutil.extract_video_id(url)
    download_dir = settings.downloads_dir
    download_dir.mkdir(parents=True, exist_ok=True)

    last_error: Exception | None = None
    info: dict | None = None
    local_path: Path | None = None
    force_no_impersonate = False
    warned_impersonate_unavailable = False

    for attempt in range(1, MAX_DOWNLOAD_ATTEMPTS + 1):
        opts = _build_opts(settings, download_dir, video_id_hint)
        if force_no_impersonate:
            opts.pop("impersonate", None)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
            break
        except Exception as exc:  # noqa: BLE001 - yt-dlp raises many types
            last_error = exc
            log.warning(
                "Download attempt %d/%d failed for %s: [%s] %s",
                attempt, MAX_DOWNLOAD_ATTEMPTS, normalized,
                type(exc).__name__, exc or repr(exc),
            )
            if _is_impersonate_unavailable(exc) and not force_no_impersonate:
                if not warned_impersonate_unavailable:
                    log.error(
                        "curl_cffi has no usable browser-impersonation target on "
                        "this machine (check with: python -m yt_dlp "
                        "--list-impersonate-targets). Retrying without "
                        "impersonation; TikTok downloads may still fail without it."
                    )
                    warned_impersonate_unavailable = True
                force_no_impersonate = True
                continue
            if attempt >= MAX_DOWNLOAD_ATTEMPTS or not _is_transient(exc):
                log.warning("Full traceback for last attempt:", exc_info=exc)
                break
            import time
            time.sleep(min(2 ** attempt, 15))

    if info is None or last_error is not None:
        reason = str(last_error) if last_error else "yt-dlp returned no info"
        raise DownloadError(reason)

    video_id = str(info.get("id") or video_id_hint or "unknown")
    local_path = Path(str(info.get("requested_downloads", [{}])[0].get("filepath", "")))
    if not local_path.exists():
        # Fallback: look for the most recently downloaded file matching the id.
        candidates = sorted(download_dir.glob(f"{video_id}.*"), key=lambda p: p.stat().st_mtime)
        if candidates:
            local_path = candidates[-1]
    if not local_path.exists():
        raise DownloadError(f"Downloaded file missing on disk for video {video_id}")

    creator = normalize_creator(
        info.get("uploader") or info.get("channel") or info.get("creator") or ""
    )
    title = str(info.get("title") or "").strip()
    description = str(info.get("description") or "").strip()
    hashtags = _extract_hashtags(info)
    duration = float(info.get("duration") or 0.0)

    canonical_id = urlutil.extract_video_id(info.get("webpage_url") or "") or video_id
    resolved_normalized = f"https://www.tiktok.com/video/{canonical_id}"
    final_normalized = resolved_normalized if urlutil.is_short_link(url) else (normalized or resolved_normalized)

    return DownloadResult(
        video_id=video_id,
        normalized_url=final_normalized,
        creator=creator,
        title=title,
        description=description,
        hashtags=hashtags,
        duration_seconds=duration,
        local_path=str(local_path),
        file_sha256=_sha256(local_path),
        webpage_url=info.get("webpage_url") or url,
    )


def extract_metadata_only(url: str, settings: Settings) -> dict:
    """Fetch metadata without downloading (used to resolve short links)."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 30,
        "cookiefile": settings.ytdlp_cookies_file if settings.ytdlp_cookies_file else None,
    }
    if not opts["cookiefile"]:
        opts.pop("cookiefile")
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return info
