"""TikTok URL handling: extraction, normalization, video-ID parsing.

Supported shapes:
- https://www.tiktok.com/@user/video/<id>[?...]
- https://www.tiktok.com/@user/photo/<id>         (rejected: not a video)
- https://vm.tiktok.com/<token>[?...]             (short link, resolved by yt-dlp)
- https://vt.tiktok.com/<token>[?...]             (short link, resolved by yt-dlp)

Normalized canonical URL for dedup is always:
- https://www.tiktok.com/video/<id>   (when the ID is known)
- https://<host>/<token>              (short links, as-is, until resolved)
"""
from __future__ import annotations

import re

_VIDEO_ID_RE = re.compile(r"(?:@[\w.\-]+/video/|/video/)(\d{9,25})")
_PHOTO_RE = re.compile(r"(?:@[\w.\-]+/photo/|/photo/)")
_SHORT_HOSTS = ("vm.tiktok.com", "vt.tiktok.com")
_URL_RE = re.compile(r"https?://[^\s<>\"']+")


def extract_tiktok_url(text: str) -> str | None:
    """Return the first TikTok URL found in arbitrary text, or None."""
    if not text:
        return None
    for match in _URL_RE.findall(text):
        url = match.rstrip(".,;!?)")
        if is_tiktok_url(url):
            return url
    return None


def is_tiktok_url(url: str) -> bool:
    lowered = url.lower()
    return ("tiktok.com" in lowered) and ("tiktok.com" in lowered.split("//", 1)[-1])


def _strip_query(url: str) -> str:
    return url.split("?", 1)[0].split("#", 1)[0]


def extract_video_id(url: str) -> str | None:
    """Return the numeric video ID from a canonical TikTok URL, or None."""
    match = _VIDEO_ID_RE.search(url)
    return match.group(1) if match else None


def is_photo_link(url: str) -> bool:
    return bool(_PHOTO_RE.search(url))


def normalize_url(url: str) -> str | None:
    """Return a normalized URL for dedup, or None if it is not a TikTok video URL."""
    url = url.strip()
    url = _strip_query(url)

    if not is_tiktok_url(url):
        return None

    # Photos are not videos; refuse them explicitly.
    if is_photo_link(url):
        return None

    video_id = extract_video_id(url)
    if video_id:
        return f"https://www.tiktok.com/video/{video_id}"

    # Short links: keep scheme+host+path (normalized case).
    try:
        scheme, _, host, path = url.split("/", 3)
        host = host.lower()
    except ValueError:
        return None
    if host in _SHORT_HOSTS:
        return f"{scheme}//{host}/{path}".rstrip("/")
    return None


def is_short_link(url: str) -> bool:
    try:
        host = url.split("/")[2].lower()
    except IndexError:
        return False
    return host in _SHORT_HOSTS
