"""Creator credit normalization.

Rule: normalize ``CC:`` / ``Creator:`` / ``By:`` / ``Edit by:`` prefixes into a
clean ``@username`` form. Never fabricate a creator. An empty result means the
clip has no usable creator and must be blocked from final production.
"""
from __future__ import annotations

import re

_PREFIX_RE = re.compile(
    r"^\s*(?:cc|creator|credit|by|edit(?:ed)?\s*by|edited\s*by|video\s*by|original\s*creator)"
    r"\s*[:.\-]?\s*",
    flags=re.IGNORECASE,
)
_INVALID_VALUES = {
    "", "unknown", "none", "n/a", "na", "null", "tiktok", "tiktok user",
    "anonymous", "author", "user", "creator", "tiktoker", "undefined",
}


def normalize_creator(raw: str | None) -> str:
    """Normalize a raw creator string into ``@username`` (without the '@').

    Returns an empty string when the creator is unknown/placeholder; callers
    must treat an empty result as 'blocks the clip'.
    """
    if raw is None:
        return ""
    value = raw.strip()
    value = _PREFIX_RE.sub("", value).strip()
    value = value.lstrip("@").strip()
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"[\.\s]+$", "", value)
    lowered = value.lower().strip()
    if lowered in _INVALID_VALUES or "unknown" in lowered:
        return ""
    return value


def cc_label(username: str) -> str:
    """Render a normalized username as the final ``CC: @username`` label."""
    username = (username or "").strip().lstrip("@")
    if not username:
        return ""
    return f"CC: @{username}"
