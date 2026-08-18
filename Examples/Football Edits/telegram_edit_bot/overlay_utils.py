"""
Butun kadr (1080x1920) uchun bitta shaffof overlay PNG yasaydi.

Nima uchun hamma matn Pillow bilan chiziladi:
- melt.exe `dynamictext` filtri soya (shadow) qo'ya olmaydi, rangli emoji chiza
  olmaydi va uzun matnni box ichiga sig'dirmasdan kesib qo'yadi.
- Pillow bilan chizilganda: har bir matnda soya bor, emoji iOS PNG sifatida
  matn yonida turadi va font box ichiga avtomatik sig'adi (hech narsa kesilmaydi).

Overlayda: sarlavha bloki (Ranking the best / <temp> / Edits / (wait for the
last one)), 1-2-3 rank qatorlari, pastdagi Song va nevinranks yozuvlari.
"""
import os
import re

import emoji_utils
from PIL import Image, ImageDraw, ImageFilter, ImageFont

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920

WINDIR = os.environ.get("WINDIR", r"C:\Windows")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Barcha yozuvlar uchun bitta font (referens dizayndagi qalin/keng font).
FONT_CANDIDATES = [
    os.path.join(BASE_DIR, "fonts", "Anton-Regular.ttf"),
    os.path.join(BASE_DIR, "fonts", "anton.ttf"),
    os.path.join(BASE_DIR, "fonts", "impact.ttf"),
    os.path.join(WINDIR, "Fonts", "impact.ttf"),
    os.path.join(WINDIR, "Fonts", "arialbd.ttf"),
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]

# --- Layout (1080x1920) ---
TITLE_TOP = 64
TITLE_MAX_WIDTH = 980
TITLE_LINE_GAP = 6

# Trim qilingan video shu maydonda turadi (sarlavha va pastdagi yozuvlar tegmaydi).
VIDEO_AREA = (0, 470, 1080, 1210)

RANK_X = 44
RANK_NUMBER_WIDTH = 90   # raqam ("1.") uchun maksimal kenglik
RANK_NUMBER_GAP = 14     # raqam bilan nom orasidagi bo'sh joy (pikselda)
RANK_ROW_HEIGHT = 64
# Qatorlar orasida ozgina gap bor, lekin videoni ko'p to'smaydi.
RANK_ROWS_Y = {1: 500, 2: 570, 3: 640}
RANK_NUMBER_COLOURS = {1: "#ffd93b", 2: "#2b9bff", 3: "#ff3b3b"}
RANK_NAME_COLOUR = "#ffffff"

SONG_BOX = (40, 1692, 1000, 96)
CC_BOX = (40, 1798, 1000, 84)

# Watermark (nevinranks) videoning o'z maydonining pastki o'rtasida turadi.
WATERMARK_SIZE = 44
WATERMARK_BOTTOM_MARGIN = 26

WAIT_TEXT = "(wait for the last one)"
WAIT_COLOUR = "#f5d20b"
TITLE_COLOUR = "#ffffff"

SHADOW_COLOUR = (0, 0, 0, 235)
SHADOW_BLUR = 5
SHADOW_OFFSET_RATIO = 0.075  # font o'lchamiga nisbatan soya siljishi
OUTLINE_RATIO = 0.055        # font o'lchamiga nisbatan kontur qalinligi
TILE_PAD = 40

MIN_FONT_SIZE = 22
EMOJI_SCALE = 1.0
EMOJI_GAP_RATIO = 0.18

_EMOJI_CLUSTER_PATTERN = re.compile(
    "(?:"
    "[\U0001F1E6-\U0001F1FF]{2}"          # flaglar (regional indicator juftligi)
    "|[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\u2300-\u23FF]"
    "[\uFE0F\u20E3]?"
    "(?:\u200D[\U0001F000-\U0001FAFF\u2600-\u27BF][\uFE0F]?)*"
    ")"
)

_font_cache: dict[int, ImageFont.FreeTypeFont] = {}
_emoji_cache: dict[str, Image.Image | None] = {}


def _font_path() -> str:
    for candidate in FONT_CANDIDATES:
        if candidate and os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(
        "Matn uchun font topilmadi. 'fonts' papkasiga Anton-Regular.ttf qo'ying."
    )


def _font(size: int) -> ImageFont.FreeTypeFont:
    font = _font_cache.get(size)
    if font is None:
        font = ImageFont.truetype(_font_path(), size)
        _font_cache[size] = font
    return font


def get_png_size(png_path: str) -> tuple[int, int]:
    with Image.open(png_path) as im:
        return im.width, im.height


def _parse_colour(value: str | None, fallback: str = "#ffffff") -> tuple[int, int, int, int]:
    """`#RRGGBB`, `#AARRGGBB` (MLT uslubi) yoki `#RRGGBBAA` ni RGBA ga o'giradi."""
    raw = (value or "").strip().lstrip("#")
    if len(raw) == 8:
        # templates.json MLT formatida saqlaydi: AARRGGBB
        alpha = int(raw[0:2], 16)
        r, g, b = int(raw[2:4], 16), int(raw[4:6], 16), int(raw[6:8], 16)
        return (r, g, b, alpha)
    if len(raw) == 6:
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16), 255)
    return _parse_colour(fallback)


def _load_emoji_image(cluster: str) -> Image.Image | None:
    if cluster in _emoji_cache:
        return _emoji_cache[cluster]
    image = None
    try:
        png_path = emoji_utils.get_emoji_png_path(cluster)
        with Image.open(png_path) as im:
            image = im.convert("RGBA")
    except Exception as exc:
        print(f"  [Emoji] chizib bo'lmadi ({cluster!r}): {exc}")
    _emoji_cache[cluster] = image
    return image


def _segments(text: str) -> list[tuple[str, object]]:
    """Matnni matn va emoji bo'laklariga ajratadi."""
    segments: list[tuple[str, object]] = []
    position = 0
    for match in _EMOJI_CLUSTER_PATTERN.finditer(text or ""):
        if match.start() > position:
            chunk = text[position:match.start()]
            if chunk:
                segments.append(("text", chunk))
        image = _load_emoji_image(match.group(0))
        if image is not None:
            segments.append(("emoji", image))
        position = match.end()
    tail = (text or "")[position:]
    if tail:
        segments.append(("text", tail))
    return segments


def _measure(segments: list[tuple[str, object]], size: int) -> tuple[int, int]:
    font = _font(size)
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


def _fit_size(segments: list[tuple[str, object]], max_width: int, max_height: int, start: int) -> int:
    size = start
    while size > MIN_FONT_SIZE:
        width, height = _measure(segments, size)
        if width <= max_width and height <= max_height:
            break
        size -= 2
    return size


def _render_tile(
    segments: list[tuple[str, object]],
    size: int,
    fill: tuple[int, int, int, int],
) -> Image.Image:
    """Bitta qatorni (matn + emoji) alohida shaffof rasmga chizadi."""
    font = _font(size)
    width, height = _measure(segments, size)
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


def _paste_with_shadow(canvas: Image.Image, tile: Image.Image, left: int, top: int, size: int) -> None:
    offset = max(3, int(size * SHADOW_OFFSET_RATIO))
    alpha = tile.split()[3]
    shadow = Image.new("RGBA", tile.size, SHADOW_COLOUR)
    shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(SHADOW_BLUR)))
    canvas.alpha_composite(shadow, (left + offset, top + offset))
    canvas.alpha_composite(tile, (left, top))


def _draw_line(
    canvas: Image.Image,
    text: str,
    *,
    centre_x: int,
    top_y: int,
    max_width: int,
    max_height: int,
    start_size: int,
    colour: str,
) -> int:
    """Markazlashtirilgan qatorni soyasi bilan chizadi. Qaytaradi: qator balandligi."""
    segments = _segments(text)
    if not segments:
        return 0
    size = _fit_size(segments, max_width, max_height, start_size)
    tile = _render_tile(segments, size, _parse_colour(colour))
    left = centre_x - tile.width // 2
    _paste_with_shadow(canvas, tile, left, top_y - TILE_PAD, size)
    return _measure(segments, size)[1]


def _draw_left_line(
    canvas: Image.Image,
    text: str,
    *,
    left_x: int,
    centre_y: int,
    max_width: int,
    max_height: int,
    start_size: int,
    colour: str,
) -> int:
    """Chapdan boshlab qator chizadi. Qaytaradi: chizilgan matn kengligi."""
    segments = _segments(text)
    if not segments:
        return 0
    size = _fit_size(segments, max_width, max_height, start_size)
    tile = _render_tile(segments, size, _parse_colour(colour))
    _paste_with_shadow(canvas, tile, left_x - TILE_PAD, centre_y - tile.height // 2, size)
    return tile.width - TILE_PAD * 2


def _paste_logo(canvas: Image.Image, logo_path: str, centre_x: int, top_y: int, max_height: int, max_width: int) -> int:
    with Image.open(logo_path) as im:
        logo = im.convert("RGBA")
    height = max_height
    width = max(1, round(logo.width * height / logo.height))
    if width > max_width:
        width = max_width
        height = max(1, round(logo.height * width / logo.width))
    resized = logo.resize((width, height), Image.LANCZOS)
    tile = Image.new("RGBA", (width + TILE_PAD * 2, height + TILE_PAD * 2), (0, 0, 0, 0))
    tile.alpha_composite(resized, (TILE_PAD, TILE_PAD))
    _paste_with_shadow(canvas, tile, centre_x - tile.width // 2, top_y - TILE_PAD, height)
    return height


def _draw_title(canvas: Image.Image, title: dict) -> None:
    """Sarlavha: Ranking the best / <temp matn yoki logo> / Edits / (wait for the last one)."""
    centre_x = CANVAS_WIDTH // 2
    y = TITLE_TOP

    y += _draw_line(
        canvas, "Ranking the best",
        centre_x=centre_x, top_y=y, max_width=TITLE_MAX_WIDTH, max_height=90,
        start_size=64, colour=TITLE_COLOUR,
    ) + TITLE_LINE_GAP

    if title.get("mode") == "png" and title.get("logo_path"):
        y += _paste_logo(canvas, title["logo_path"], centre_x, y, 116, TITLE_MAX_WIDTH) + TITLE_LINE_GAP
    else:
        middle_text = (title.get("text") or "Football").upper()
        y += _draw_line(
            canvas, middle_text,
            centre_x=centre_x, top_y=y, max_width=TITLE_MAX_WIDTH, max_height=120,
            start_size=92, colour=title.get("colour") or "#ff2b2b",
        ) + TITLE_LINE_GAP

    y += _draw_line(
        canvas, "Edits",
        centre_x=centre_x, top_y=y, max_width=TITLE_MAX_WIDTH, max_height=100,
        start_size=76, colour=TITLE_COLOUR,
    ) + TITLE_LINE_GAP

    _draw_line(
        canvas, WAIT_TEXT,
        centre_x=centre_x, top_y=y, max_width=TITLE_MAX_WIDTH, max_height=70,
        start_size=48, colour=WAIT_COLOUR,
    )


def render_frame_overlay(
    output_png_path: str,
    *,
    title: dict,
    ranks: list[tuple[int, str]] | None = None,
    song_text: str = "",
    cc_text: str = "",
    watermark_text: str = "",
    video_rect: tuple[int, int, int, int] | None = None,
) -> str:
    """Bitta segment uchun to'liq overlay PNG.

    title: doim chiziladi (intro parchasida ham).
    ranks / song_text / cc_text: intro parchasida bo'sh qoldiriladi — ular faqat
    trim qilingan kliplar boshlanganda chiqadi.
    watermark_text + video_rect: watermark videoning haqiqiy maydonining pastki
    o'rtasiga chiziladi (blur fonga emas).
    """
    canvas = Image.new("RGBA", (CANVAS_WIDTH, CANVAS_HEIGHT), (0, 0, 0, 0))

    _draw_title(canvas, title)

    for rank, name in ranks or []:
        row_y = RANK_ROWS_Y[rank]
        centre_y = row_y + RANK_ROW_HEIGHT // 2
        number_width = _draw_left_line(
            canvas, f"{rank}.",
            left_x=RANK_X, centre_y=centre_y,
            max_width=RANK_NUMBER_WIDTH, max_height=RANK_ROW_HEIGHT,
            start_size=66, colour=RANK_NUMBER_COLOURS[rank],
        )
        if name:
            name_x = RANK_X + number_width + RANK_NUMBER_GAP
            _draw_left_line(
                canvas, name,
                left_x=name_x,
                centre_y=centre_y,
                max_width=CANVAS_WIDTH - name_x - 40,
                max_height=RANK_ROW_HEIGHT,
                start_size=58, colour=RANK_NAME_COLOUR,
            )

    if song_text:
        box_x, box_y, box_w, box_h = SONG_BOX
        _draw_line(
            canvas, song_text,
            centre_x=box_x + box_w // 2, top_y=box_y,
            max_width=box_w, max_height=box_h,
            start_size=72, colour="#ffffff",
        )

    if cc_text:
        box_x, box_y, box_w, box_h = CC_BOX
        _draw_line(
            canvas, cc_text,
            centre_x=box_x + box_w // 2, top_y=box_y,
            max_width=box_w, max_height=box_h,
            start_size=62, colour="#ffffff",
        )

    if watermark_text and video_rect:
        rect_x, rect_y, rect_w, rect_h = video_rect
        segments = _segments(watermark_text)
        if segments:
            size = _fit_size(segments, rect_w - 80, WATERMARK_SIZE * 2, WATERMARK_SIZE)
            tile = _render_tile(segments, size, _parse_colour("#ffffff"))
            left = rect_x + (rect_w - tile.width) // 2
            top = rect_y + rect_h - WATERMARK_BOTTOM_MARGIN - tile.height + TILE_PAD
            _paste_with_shadow(canvas, tile, left, top, size)

    os.makedirs(os.path.dirname(os.path.abspath(output_png_path)), exist_ok=True)
    canvas.save(output_png_path, "PNG")
    return output_png_path
