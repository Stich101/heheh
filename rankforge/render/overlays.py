"""Dynamic overlay rendering with Pillow: header, ranking list, footer, watermark.

Visual style follows the reference "Ranking the best ... Edits" TikTok template:
- Every text line has a soft black shadow + dark outline (drawn with Pillow,
  never with ffmpeg drawtext).
- Emoji are composited as iOS-style PNGs from assets/_shared/emoji (mapping.json
  + fallback resolution). Ranking/footer lines resolve emoji LENIENTLY (an
  unresolvable decorative emoji is skipped, never crashes). Comments are STRICT
  (missing emoji raise ``MissingEmojiError`` — reported, never faked).
- All geometry/font sizes/colors come from the channel config JSON.

New API (used by pipeline.py):
- render_header(channel, config, subject, out_dir)        -> Path
- render_ranking_list(channel, config, clips_meta, current_placement, out_dir)
- render_footer(channel, config, song_name, creator, out_dir) -> Path | None
- render_watermark(channel, config, out_dir)              -> Path

Legacy API kept for compatibility (still exercised by tests):
render_ranking_badge, render_title, render_cc, render_comment.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import emoji as emoji_mod
from .. import logger
from ..config import asset_path
from ..creator import cc_label

log = logger.get_logger("overlays")

_LOGGER = logging.getLogger("Pillow")
_LOGGER.setLevel(logging.ERROR)

_font_cache: dict[str, ImageFont.FreeTypeFont] = {}

# --- visual constants (from the reference template) -------------------------
SHADOW_COLOUR = (0, 0, 0, 235)
SHADOW_BLUR = 5
SHADOW_OFFSET_RATIO = 0.075   # shadow offset relative to font size
OUTLINE_RATIO = 0.055         # outline width relative to font size
TILE_PAD = 40                 # transparent padding around every rendered line
MIN_FONT_SIZE = 22
EMOJI_SCALE = 1.0
EMOJI_GAP_RATIO = 0.18


def _load_font(font_path: str | None, size: int) -> ImageFont.FreeTypeFont:
    cache_key = f"{font_path}|{size}"
    if cache_key in _font_cache:
        return _font_cache[cache_key]
    if font_path and Path(font_path).exists():
        font = ImageFont.truetype(font_path, size)
    else:
        if font_path:
            log.warning("Font file missing: %s", font_path)
        try:
            font = ImageFont.truetype("arial.ttf", size)
        except OSError:
            try:
                font = ImageFont.truetype("DejaVuSans.ttf", size)
            except OSError:
                font = ImageFont.load_default()
    _font_cache[cache_key] = font
    return font


def _font_from_channel(channel: str, config: dict, size: int) -> ImageFont.FreeTypeFont:
    rel = config.get("assets", {}).get("font")
    path = str(asset_path(channel, rel)) if rel else None
    if path and not Path(path).exists():
        path = None
    return _load_font(path, size)


def _parse_colour(value: str | None, fallback: str = "#FFFFFF") -> tuple[int, int, int, int]:
    """Parse ``#RRGGBB`` (or ``#AARRGGBB``) into an RGBA tuple."""
    raw = (value or "").strip().lstrip("#")
    if len(raw) == 8:
        alpha = int(raw[0:2], 16)
        return (int(raw[2:4], 16), int(raw[4:6], 16), int(raw[6:8], 16), alpha)
    if len(raw) == 6:
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16), 255)
    return _parse_colour(fallback)


# ---------------------------------------------------------------------------
# Mixed text + emoji rendering (shared by all new overlays)
# ---------------------------------------------------------------------------


def _segments(text: str, strict: bool = False) -> list[tuple[str, object]]:
    """Split text into ('text', str) and ('emoji', Image) segments.

    Emoji runs resolve through ``emoji_mod.resolve_emoji``. When a decorative
    emoji has no PNG asset and ``strict=False`` it is skipped (with a debug
    log); when ``strict=True`` a missing emoji raises ``MissingEmojiError``.
    """
    segments: list[tuple[str, object]] = []
    for run, is_emoji in emoji_mod.emoji_runs(text or ""):
        if not is_emoji:
            segments.append(("text", run))
            continue
        png = emoji_mod.resolve_emoji(run)
        if png is None:
            if strict:
                raise emoji_mod.MissingEmojiError(
                    f"Emoji {run!r} (key {emoji_mod.emoji_key(run)}) has no PNG "
                    "asset. Add it to assets/_shared/emoji/ and mapping.json. "
                    "Missing emoji assets are reported, never faked."
                )
            log.debug("Skipping decorative emoji %r (no PNG asset)", run)
            continue
        try:
            image = Image.open(png).convert("RGBA")
        except OSError as exc:
            if strict:
                raise emoji_mod.MissingEmojiError(
                    f"Emoji PNG asset unreadable: {png}"
                ) from exc
            log.warning("Skipping decorative emoji %r (unreadable %s)", run, png)
            continue
        segments.append(("emoji", image))
    return segments


def _measure(segments: list[tuple[str, object]], size: int,
             channel: str, config: dict) -> tuple[int, int]:
    font = _font_from_channel(channel, config, size)
    emoji_h = max(1, int(size * EMOJI_SCALE))
    gap = max(1, int(size * EMOJI_GAP_RATIO))
    width = 0.0
    height = size
    for index, (kind, value) in enumerate(segments):
        if kind == "text":
            width += font.getlength(value)
        else:
            image = value
            width += emoji_h * image.width / image.height
            if index > 0:
                width += gap
            height = max(height, emoji_h)
    return int(round(width)), int(round(height * 1.25))


def _fit_size(segments: list[tuple[str, object]], max_width: int,
              max_height: int, start: int, channel: str, config: dict) -> int:
    size = start
    while size > MIN_FONT_SIZE:
        width, height = _measure(segments, size, channel, config)
        if width <= max_width and height <= max_height:
            break
        size -= 2
    return size


def _render_tile(segments: list[tuple[str, object]], size: int,
                 fill: tuple[int, int, int, int],
                 channel: str, config: dict) -> Image.Image:
    """Render one line (text + emoji) into a transparent tile."""
    font = _font_from_channel(channel, config, size)
    width, height = _measure(segments, size, channel, config)
    tile = Image.new("RGBA", (width + TILE_PAD * 2, height + TILE_PAD * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(tile)
    stroke = max(2, int(size * OUTLINE_RATIO))

    emoji_h = max(1, int(size * EMOJI_SCALE))
    gap = max(1, int(size * EMOJI_GAP_RATIO))
    centre_y = TILE_PAD + height // 2
    x = float(TILE_PAD)

    for index, (kind, value) in enumerate(segments):
        if kind == "text":
            draw.text(
                (x, centre_y),
                value,
                font=font,
                fill=fill,
                anchor="lm",
                stroke_width=stroke,
                stroke_fill=(0, 0, 0, 255),
            )
            x += font.getlength(value)
        else:
            image = value
            emoji_w = max(1, int(emoji_h * image.width / image.height))
            if index > 0:
                x += gap
            resized = image.resize((emoji_w, emoji_h), Image.LANCZOS)
            tile.alpha_composite(resized, (int(x), centre_y - emoji_h // 2))
            x += emoji_w
    return tile


def _paste_with_shadow(canvas: Image.Image, tile: Image.Image,
                       left: int, top: int, size: int) -> None:
    offset = max(3, int(size * SHADOW_OFFSET_RATIO))
    alpha = tile.split()[3]
    shadow = Image.new("RGBA", tile.size, SHADOW_COLOUR)
    shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(SHADOW_BLUR)))
    canvas.alpha_composite(shadow, (left + offset, top + offset))
    canvas.alpha_composite(tile, (left, top))


def _draw_centered_line(canvas: Image.Image, text: str, *,
                        channel: str, config: dict,
                        centre_x: int, top_y: int,
                        max_width: int, max_height: int,
                        start_size: int, colour: str,
                        strict: bool = False) -> int:
    """Draw a centered line with shadow. Returns the drawn height."""
    segments = _segments(text, strict=strict)
    if not segments:
        return 0
    size = _fit_size(segments, max_width, max_height, start_size, channel, config)
    tile = _render_tile(segments, size, _parse_colour(colour), channel, config)
    left = centre_x - tile.width // 2
    _paste_with_shadow(canvas, tile, left, top_y - TILE_PAD, size)
    return _measure(segments, size, channel, config)[1]


def _draw_left_line(canvas: Image.Image, text: str, *,
                    channel: str, config: dict,
                    left_x: int, centre_y: int,
                    max_width: int, max_height: int,
                    start_size: int, colour: str,
                    strict: bool = False) -> int:
    """Draw a left-aligned line. Returns the drawn content width."""
    segments = _segments(text, strict=strict)
    if not segments:
        return 0
    size = _fit_size(segments, max_width, max_height, start_size, channel, config)
    tile = _render_tile(segments, size, _parse_colour(colour), channel, config)
    _paste_with_shadow(canvas, tile, left_x - TILE_PAD, centre_y - tile.height // 2, size)
    return tile.width - TILE_PAD * 2


def _line_height(text: str, *, channel: str, config: dict,
                 max_width: int, max_height: int, start_size: int) -> int:
    segments = _segments(text)
    size = _fit_size(segments, max_width, max_height, start_size, channel, config)
    return _measure(segments, size, channel, config)[1]


# ---------------------------------------------------------------------------
# Header: "Ranking the best / $SUBJECT / Edits / (wait for the last one)"
# ---------------------------------------------------------------------------

_HEADER_DEFAULT_LINES = [
    {"text": "Ranking the best", "size": 48, "color": "#FFFFFF"},
    {"text": "$SUBJECT", "size": 72, "color": "#FF2222"},
    {"text": "Edits", "size": 48, "color": "#FFFFFF"},
    {"text": "(wait for the last one)", "size": 38, "color": "#FFD700"},
]


def render_header(channel: str, config: dict, subject: str, out_dir: Path) -> Path:
    """Render the 4-line top header PNG.

    ``subject`` is the THEME word rendered on line 2 (uppercased), e.g.
    ``FOOTBALL`` / ``JJK`` / ``INVINCIBLE`` / ``BLUE LOCK``. The ``$SUBJECT``
    placeholder inside ``overlays.header.lines[].text`` is replaced by it.
    The line-2 colour (theme red ``#FF2222``) comes from the channel config.
    """
    hcfg = config.get("overlays", {}).get("header", {})
    canvas_w = int(config.get("timing", {}).get("canvas_w", 1080))
    width = int(hcfg.get("w", canvas_w))
    x = int(hcfg.get("x", 0))
    y = int(hcfg.get("y", 35))
    line_gap = int(hcfg.get("line_gap", 6))
    lines = hcfg.get("lines", _HEADER_DEFAULT_LINES)

    subject_upper = (subject or "").upper().strip()
    resolved = []
    for spec in lines:
        text = str(spec.get("text", "")).replace("$SUBJECT", subject_upper)
        size = int(spec.get("size", 48))
        max_h = int(spec.get("max_height", size * 2))
        resolved.append({
            "text": text,
            "size": size,
            "colour": spec.get("color", "#FFFFFF"),
            "max_height": max_h,
        })

    # Compute each line's fitted height first so the canvas is exactly tall enough.
    heights = [
        _line_height(spec["text"], channel=channel, config=config,
                     max_width=width, max_height=spec["max_height"],
                     start_size=spec["size"])
        for spec in resolved
    ]
    total_h = sum(heights) + line_gap * (len(heights) - 1) + TILE_PAD * 2

    canvas = Image.new("RGBA", (width, total_h), (0, 0, 0, 0))
    cursor = TILE_PAD
    for spec, height in zip(resolved, heights):
        _draw_centered_line(
            canvas, spec["text"],
            channel=channel, config=config,
            centre_x=width // 2, top_y=cursor,
            max_width=width, max_height=spec["max_height"],
            start_size=spec["size"], colour=spec["colour"],
        )
        cursor += height + line_gap

    safe = "".join(c if c.isalnum() else "_" for c in subject_upper)[:24] or "header"
    out = out_dir / f"header_{safe}.png"
    canvas.save(out)
    log.debug("Rendered header %s at (%d, %d) %dx%d", out.name, x, y, width, total_h)
    return out


# ---------------------------------------------------------------------------
# Progressive ranking list (rows 1 / 2 / 3, top-to-bottom)
# ---------------------------------------------------------------------------

_DEFAULT_RANKING_EMOJI: dict[str, str] = {}


def render_ranking_list(channel: str, config: dict, clips_meta: list[dict],
                        current_placement: int, out_dir: Path) -> Path:
    """Render the progressive ranking block PNG for one reveal state.

    ``clips_meta`` is a list of ``{"placement": int, "name": str}`` for all 3
    clips. ``current_placement`` is the placement whose reveal is shown right
    now (3, 2 or 1). Only rows revealed so far are drawn:

    - current 3 -> only ``3. Name3``
    - current 2 -> ``2. Name2`` and ``3. Name3``
    - current 1 -> ``1. Name1``, ``2. Name2``, ``3. Name3``

    Row format: ``{number}.`` in the per-placement colour + ``Name`` in white
    + optional per-row emoji (lenient: unresolvable decorative emoji skipped).
    """
    rcfg = config.get("overlays", {}).get("ranking", {})
    width = int(rcfg.get("w", 980))
    row_height = int(rcfg.get("row_height", 68))
    row_gap = int(rcfg.get("row_gap", 8))
    number_width = int(rcfg.get("number_width", 80))
    number_gap = int(rcfg.get("number_gap", 14))
    number_size = int(rcfg.get("number_size", 56))
    name_size = int(rcfg.get("name_size", 48))
    colours = rcfg.get("colors", {})
    name_colour = rcfg.get("name_color", "#FFFFFF")
    emoji_by_placement = rcfg.get("emoji", _DEFAULT_RANKING_EMOJI)

    meta = {int(m["placement"]): m for m in clips_meta}
    current_reveal = 3 - int(current_placement)  # rank3 -> 0, rank2 -> 1, rank1 -> 2

    total_h = 3 * row_height + 2 * row_gap + TILE_PAD * 2
    canvas = Image.new("RGBA", (width, total_h), (0, 0, 0, 0))

    for placement in (1, 2, 3):
        reveal = 3 - placement
        if reveal > current_reveal:
            continue  # not yet revealed -> line hidden/blank
        # Rank 1 sits on the TOP row, rank 3 on the BOTTOM row; rows fill in
        # upward as the ranking progresses (3 -> 3+2 -> 3+2+1).
        row_top = (placement - 1) * (row_height + row_gap) + TILE_PAD
        centre_y = row_top + row_height // 2

        number_colour = colours.get(str(placement), "#FFFFFF")
        number_w = _draw_left_line(
            canvas, f"{placement}.",
            channel=channel, config=config,
            left_x=0, centre_y=centre_y,
            max_width=number_width, max_height=row_height,
            start_size=number_size, colour=number_colour,
        )

        name = (meta.get(placement) or {}).get("name", "")
        emoji = (meta.get(placement) or {}).get("emoji") or \
            emoji_by_placement.get(str(placement), "")
        row_text = f"{name} {emoji}".strip() if emoji else name
        if row_text:
            name_x = number_w + number_gap
            _draw_left_line(
                canvas, row_text,
                channel=channel, config=config,
                left_x=name_x, centre_y=centre_y,
                max_width=width - name_x - 20, max_height=row_height,
                start_size=name_size, colour=name_colour,
            )

    out = out_dir / f"ranking_{int(current_placement)}.png"
    canvas.save(out)
    return out


# ---------------------------------------------------------------------------
# Footer: "Song:<name>" + "CC:@creator"
# ---------------------------------------------------------------------------


def render_footer(channel: str, config: dict, song_name: str,
                  creator: str, out_dir: Path) -> Path | None:
    """Render the bottom footer PNG (Song + CC) for one segment.

    Returns None when the creator is unknown/empty (callers treat that as a
    blocked clip — the pipeline already rejects such clips before rendering).
    """
    username = (creator or "").strip().lstrip("@")
    if not username:
        return None

    fcfg = config.get("overlays", {}).get("footer", {})
    width = int(fcfg.get("w", 1000))
    song_size = int(fcfg.get("song_size", 46))
    cc_size = int(fcfg.get("cc_size", 42))
    song_colour = fcfg.get("song_color", "#FFFFFF")
    cc_colour = fcfg.get("cc_color", "#FFFFFF")
    song_prefix = fcfg.get("song_prefix", "Song:")
    cc_prefix = fcfg.get("cc_prefix", "CC:@")
    line_gap = int(fcfg.get("line_gap", 14))

    song_text = f"{song_prefix}{song_name}"
    cc_text = f"{cc_prefix}{username}"

    song_h = _line_height(song_text, channel=channel, config=config,
                          max_width=width, max_height=song_size * 2,
                          start_size=song_size)
    cc_h = _line_height(cc_text, channel=channel, config=config,
                        max_width=width, max_height=cc_size * 2,
                        start_size=cc_size)
    total_h = song_h + line_gap + cc_h + TILE_PAD * 2

    canvas = Image.new("RGBA", (width, total_h), (0, 0, 0, 0))
    centre_x = width // 2
    cursor = TILE_PAD
    cursor += _draw_centered_line(
        canvas, song_text,
        channel=channel, config=config,
        centre_x=centre_x, top_y=cursor,
        max_width=width, max_height=song_size * 2,
        start_size=song_size, colour=song_colour,
    )
    cursor += line_gap
    _draw_centered_line(
        canvas, cc_text,
        channel=channel, config=config,
        centre_x=centre_x, top_y=cursor,
        max_width=width, max_height=cc_size * 2,
        start_size=cc_size, colour=cc_colour,
    )

    safe = "".join(c if c.isalnum() or c in "_" else "_" for c in username)[:28] or "cc"
    out = out_dir / f"footer_{safe}.png"
    canvas.save(out)
    return out


# ---------------------------------------------------------------------------
# Watermark (small centered branding under the PIP box)
# ---------------------------------------------------------------------------


def render_watermark(channel: str, config: dict, out_dir: Path) -> Path:
    """Render the small centered watermark PNG."""
    wcfg = config.get("overlays", {}).get("watermark", {})
    canvas_w = int(config.get("timing", {}).get("canvas_w", 1080))
    width = int(wcfg.get("w", canvas_w))
    height = int(wcfg.get("h", 60))
    text = wcfg.get("text", "nevinranks")
    size = int(wcfg.get("size", 44))
    colour = wcfg.get("color", "#FFFFFF")

    canvas = Image.new("RGBA", (width, height + TILE_PAD * 2), (0, 0, 0, 0))
    _draw_centered_line(
        canvas, text,
        channel=channel, config=config,
        centre_x=width // 2, top_y=TILE_PAD,
        max_width=width, max_height=height,
        start_size=size, colour=colour,
    )
    out = out_dir / "watermark.png"
    canvas.save(out)
    return out


# ---------------------------------------------------------------------------
# Legacy overlays (kept for backward compatibility and tests)
# ---------------------------------------------------------------------------


def render_ranking_badge(channel: str, config: dict, placement: int,
                         out_dir: Path) -> Path:
    """Render the '#N' ranking badge PNG for one placement (legacy)."""
    overlays = config.get("overlays", {})
    pos = overlays.get("ranking_ui", {})
    width = int(pos.get("w", 400))
    height = int(pos.get("h", 160))
    font_size = int(overlays.get("ranking_font_size", 72))

    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    font = _font_from_channel(channel, config, font_size)

    text = f"#{placement}"
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    x = (width - text_w) // 2 - bbox[0]
    y = (height - text_h) // 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=(255, 255, 255, 255))

    out = out_dir / f"badge_{placement}.png"
    image.save(out)
    return out


def render_title(channel: str, config: dict, subject: str, out_dir: Path) -> Path:
    """Render the 'TOP 3 [SUBJECT]' title overlay PNG (legacy)."""
    prefix = config.get("ranking_prefix", "TOP 3")
    text = f"{prefix} {subject}".strip()
    overlays = config.get("overlays", {})
    pos = overlays.get("title_ui", {})
    width = int(pos.get("w", 900))
    height = int(pos.get("h", 120))
    font_size = int(overlays.get("title_font_size", 56))

    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    font = _font_from_channel(channel, config, font_size)
    bbox = draw.textbbox((0, 0), text, font=font)
    x = (width - (bbox[2] - bbox[0])) // 2 - bbox[0]
    y = (height - (bbox[3] - bbox[1])) // 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=(255, 255, 255, 255))

    safe = "".join(c if c.isalnum() else "_" for c in text)[:48] or "title"
    out = out_dir / f"title_{safe}.png"
    image.save(out)
    return out


def render_cc(channel: str, config: dict, creator: str, out_dir: Path) -> Path | None:
    """Render the 'CC: @creator' credit PNG (legacy). Returns None if unknown."""
    label = cc_label(creator)
    if not label:
        return None

    overlays = config.get("overlays", {})
    pos = overlays.get("cc", {})
    width = int(pos.get("w", 900))
    height = int(pos.get("h", 90))
    font_size = int(overlays.get("cc_font_size", 40))

    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    font = _font_from_channel(channel, config, font_size)
    bbox = draw.textbbox((0, 0), label, font=font)
    x = (width - (bbox[2] - bbox[0])) // 2 - bbox[0]
    y = (height - (bbox[3] - bbox[1])) // 2 - bbox[1]
    draw.text((x, y), label, font=font, fill=(255, 255, 255, 255))

    safe_creator = "".join(c if c.isalnum() or c in "_-." else "_" for c in label)
    out = out_dir / f"cc_{safe_creator}.png"
    image.save(out)
    return out


def _draw_emoji(canvas: Image.Image, x: int, y: int, png: Path,
                font: ImageFont.FreeTypeFont) -> int:
    """Composite one emoji PNG onto the canvas. Returns the advance width."""
    try:
        emoji_image = Image.open(png).convert("RGBA")
    except OSError:
        return font.size
    emoji_size = int(font.size * 1.0)
    emoji_image = emoji_image.resize((emoji_size, emoji_size), Image.LANCZOS)
    canvas.alpha_composite(emoji_image, (x, y))
    return emoji_size


def _render_text_with_emoji(canvas: Image.Image, x: int, y: int,
                            text: str, font: ImageFont.FreeTypeFont,
                            fill: tuple[int, int, int, int]) -> int:
    """Draw mixed text+emoji onto a canvas (legacy strict path for comments)."""
    draw = ImageDraw.Draw(canvas)
    cursor = x
    for run, is_emoji in emoji_mod.emoji_runs(text):
        if not is_emoji:
            draw.text((cursor, y), run, font=font, fill=fill)
            bbox = draw.textbbox((0, 0), run, font=font)
            cursor += bbox[2] - bbox[0]
            continue
        png = emoji_mod.resolve_emoji(run)
        if png is not None:
            cursor += _draw_emoji(canvas, cursor, y, png, font)
            continue
        for char in run:
            char_png = emoji_mod.resolve_emoji(char)
            if char_png is None:
                raise emoji_mod.MissingEmojiError(
                    f"Emoji {char!r} (key {emoji_mod.emoji_key(char)}) has no PNG "
                    "asset. Add it to assets/_shared/emoji/ (or _open_source/) and "
                    "mapping.json. Missing emoji assets are reported, never faked."
                )
            cursor += _draw_emoji(canvas, cursor, y, char_png, font)
    return cursor


def _measure_text(text: str, font: ImageFont.FreeTypeFont) -> int:
    size = 0
    for run, is_emoji in emoji_mod.emoji_runs(text):
        if is_emoji:
            png = emoji_mod.resolve_emoji(run)
            if png is None:
                size += int(font.size * 1.0) * len(run)
            else:
                size += int(font.size * 1.0)
        else:
            bbox = font.getbbox(run)
            size += bbox[2] - bbox[0]
    return size


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        probe = f"{current} {word}"
        if _measure_text(probe, font) <= max_width:
            current = probe
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def render_comment(channel: str, config: dict, comment_text: str,
                   out_dir: Path) -> Path:
    """Render one comment into a PNG sized to the COMMENT_BOX with shrink-to-fit.

    Font starts at comment_font_max (58px) and shrinks by 2px until the text
    fits the box within comment_max_lines (2) lines. Never below comment_font_min.

    Missing emoji assets raise ``MissingEmojiError`` (reported, never faked).
    """
    missing = emoji_mod.missing_emojis(comment_text)
    if missing:
        raise emoji_mod.MissingEmojiError(
            "Comment contains emoji with no PNG asset: "
            + ", ".join(repr(c) for c in dict.fromkeys(missing))
            + ". Add them to assets/_shared/emoji/ and mapping.json."
        )

    overlays = config.get("overlays", {})
    pos = overlays.get("comments", {})
    width = int(pos.get("w", 900))
    height = int(pos.get("h", 160))
    max_font = int(overlays.get("comment_font_max", 58))
    min_font = int(overlays.get("comment_font_min", 30))
    max_lines = int(overlays.get("comment_max_lines", 2))
    pad_x = 24
    pad_y = 16

    # Build the box (use the configured COMMENT_BOX asset).
    box_rel = config.get("overlays", {}).get("comment_box")
    box = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if box_rel:
        box_path = asset_path(channel, box_rel)
        if box_path.exists():
            box = Image.open(box_path).convert("RGBA")
            box = box.resize((width, height), Image.LANCZOS)
        else:
            log.warning("COMMENT_BOX asset missing: %s", box_path)
    else:
        log.warning("No comment_box asset configured; using rounded-rect fallback.")

    # Draw base box.
    canvas = box.copy()

    # Find the largest fitting font.
    font_size = max_font
    lines: list[str] = []
    font: ImageFont.FreeTypeFont | None = None
    while font_size >= min_font:
        font = _font_from_channel(channel, config, font_size)
        lines = _wrap(comment_text, font, width - 2 * pad_x)
        line_height = font_size + 8
        if len(lines) <= max_lines and len(lines) * line_height <= height - 2 * pad_y:
            break
        font_size -= 2

    if font is None:
        font = _font_from_channel(channel, config, min_font)
        lines = _wrap(comment_text, font, width - 2 * pad_x)

    # At min font with too many lines, truncate the last line with an ellipsis.
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while True:
            clipped = lines[-1][:-1]
            if not clipped:
                break
            probe_lines = lines[:-1] + [clipped + "…"]
            if all(_measure_text(line, font) <= width - 2 * pad_x for line in probe_lines):
                lines = probe_lines
                break
            lines[-1] = clipped

    line_height = font_size + 8
    total_text_h = len(lines) * line_height
    start_y = (height - total_text_h) // 2

    for index, line in enumerate(lines):
        line_w = _measure_text(line, font)
        x = (width - line_w) // 2
        y = start_y + index * line_height
        _render_text_with_emoji(canvas, x, y, line, font, (255, 255, 255, 255))

    safe = "".join(c if c.isalnum() else "_" for c in comment_text)[:40] or "comment"
    out = out_dir / f"comment_{safe}.png"
    canvas.save(out)
    return out