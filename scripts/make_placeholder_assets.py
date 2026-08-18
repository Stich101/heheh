"""Generate legally-safe TEMPLATE placeholder assets so the pipeline can render.

These are clearly marked placeholders (see assets/_shared/.placeholder-manifest.json)
that the operator must REPLACE with real branded assets (background, CTA, fonts,
ding, songs, emoji PNGs). They are generated locally; nothing here is copied from
a third party.

Usage:
    python3 scripts/make_placeholder_assets.py

Regenerated files are safe to re-run; they are overwritten in place.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from rankforge.config import ASSETS_ROOT, SHARED_ASSET_DIR  # noqa: E402
from rankforge.readiness import write_placeholder_manifest  # noqa: E402

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

FFMPEG = "ffmpeg"

SHARED = SHARED_ASSET_DIR

# Canvas is 1080x1920 (portrait short).
W, H = 1080, 1920

# Cross-platform font resolution. Prefer the project's own bundled font
# (assets/_shared/fonts/main.ttf, a DejaVu Sans Bold copy), then common
# Windows system fonts, then the Linux DejaVu path. Never hardcode a
# Linux-only path.
_FONT_CANDIDATES = [
    SHARED / "fonts" / "main.ttf",
    Path("C:/Windows/Fonts/arialbd.ttf"),
    Path("C:/Windows/Fonts/segoeuib.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
]


def _resolve_font() -> Path | None:
    for candidate in _FONT_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def _font(size: int) -> ImageFont.FreeTypeFont:
    path = _resolve_font()
    if path is not None:
        return ImageFont.truetype(str(path), size)
    # Last resort: PIL's bundled default font (no external file needed).
    return ImageFont.load_default(size)


def _fade_gradient(size: tuple[int, int], top, bottom) -> Image.Image:
    width, height = size
    base = Image.new("RGB", (width, height), top)
    overlay = Image.new("RGB", (width, height), bottom)
    mask = Image.new("L", (width, height), 0)
    mask_draw = ImageDraw.Draw(mask)
    for y in range(height):
        alpha = int(255 * y / max(1, height - 1))
        mask_draw.line([(0, y), (width, y)], fill=alpha)
    return Image.composite(overlay, base, mask)


def _centered_text(image: Image.Image, text: str, font, fill, y_center=None) -> None:
    draw = ImageDraw.Draw(image)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (image.width - tw) // 2 - bbox[0]
    y = ((y_center if y_center is not None else image.height // 2)
         - th // 2 - bbox[1])
    draw.text((x, y), text, font=font, fill=fill)


def _audio(path: Path, lavfi: str, args: list[str]) -> None:
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i", lavfi, "-c:a", "libmp3lame",
         "-b:a", "128k", *args, str(path)],
        check=True, capture_output=True,
    )


def main() -> None:
    generated: list[Path] = []

    # 1. Font (real DejaVu Sans Bold; brand fonts replace this).
    fonts_dir = SHARED / "fonts"
    fonts_dir.mkdir(parents=True, exist_ok=True)
    font_main = fonts_dir / "main.ttf"
    resolved_font = _resolve_font()
    if resolved_font is None:
        raise RuntimeError(
            "No usable font found. Install a TrueType font or place one at "
            "assets/_shared/fonts/main.ttf before generating placeholder assets."
        )
    shutil.copyfile(resolved_font, font_main)
    generated.append(font_main)

    # 2. Background: dark vertical gradient.
    bg_dir = SHARED / "backgrounds"
    bg_dir.mkdir(parents=True, exist_ok=True)
    bg = bg_dir / "background.png"
    image = _fade_gradient((W, H), (24, 22, 34), (10, 10, 16))
    _centered_text(image, "PLACEHOLDER BACKGROUND", _font(72), (120, 120, 140))
    image.save(bg)
    generated.append(bg)

    # 3. Outro ("subscribe for more") audio. There is NO CTA video/image.
    cta_dir = SHARED / "cta"
    cta_dir.mkdir(parents=True, exist_ok=True)
    cta_mp3 = cta_dir / "cta.mp3"
    _audio(cta_mp3, "sine=frequency=440:duration=0.6", ["-af", "volume=0.25"])
    generated.append(cta_mp3)

    # 4. Ding: short high beep.
    ding_dir = SHARED / "ding"
    ding_dir.mkdir(parents=True, exist_ok=True)
    ding = ding_dir / "ding.mp3"
    _audio(ding, "sine=frequency=880:duration=0.15", ["-af", "volume=0.4,afade=t=out:st=0.08:d=0.07"])
    generated.append(ding)

    # 5. Comment box: translucent rounded rectangle.
    box_dir = SHARED / "comment_box"
    box_dir.mkdir(parents=True, exist_ok=True)
    box = box_dir / "comment_box.png"
    bw, bh = 960, 110
    canvas = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((0, 0, bw - 1, bh - 1), radius=28, fill=(20, 20, 26, 170))
    canvas.save(box)
    generated.append(box)

    # 6. Watermark: small translucent strip.
    wm_dir = SHARED / "watermark"
    wm_dir.mkdir(parents=True, exist_ok=True)
    wm = wm_dir / "watermark.png"
    ww, wh = 300, 76
    canvas = Image.new("RGBA", (ww, wh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((0, 0, ww - 1, wh - 1), radius=20, fill=(0, 0, 0, 110))
    _centered_text(canvas, "WATERMARK", _font(34), (220, 220, 230))
    canvas.save(wm)
    generated.append(wm)

    # 7. Song: gentle placeholder arpeggio (Python-synthesized WAV -> MP3).
    import math
    import wave
    import struct as _struct

    songs_dir = SHARED / "songs"
    songs_dir.mkdir(parents=True, exist_ok=True)
    song = songs_dir / "placeholder_song.mp3"
    song_wav = songs_dir / "placeholder_song.wav"
    sr = 48000
    duration = 30.0
    n = int(sr * duration)
    base = [440.0, 523.25, 587.33, 659.25, 783.99, 587.33, 523.25, 440.0]
    with wave.open(str(song_wav), "w") as fh:
        fh.setnchannels(2)
        fh.setsampwidth(2)
        fh.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            t = i / sr
            step = int(t // 0.6)
            freq = base[step % len(base)]
            phase = t % 0.6
            env = math.exp(-4.0 * phase)
            sample = 0.16 * math.sin(2 * math.pi * freq * t) * env
            value = int(max(-1.0, min(1.0, sample)) * 32767)
            frames += _struct.pack("<hh", value, value)
        fh.writeframes(bytes(frames))
    subprocess.run(
        [FFMPEG, "-y", "-i", str(song_wav), "-c:a", "libmp3lame",
         "-b:a", "128k", str(song)],
        check=True, capture_output=True,
    )
    generated.append(song)

    # 8. Emoji PNGs + mapping.json (template placeholders).
    emoji_dir = SHARED / "emoji"
    emoji_dir.mkdir(parents=True, exist_ok=True)
    emoji_spec = [
        ("1f525", (255, 140, 40), "F"),
        ("1f62d", (90, 160, 255), "C"),
        ("1f602", (255, 200, 60), "J"),
        ("1f44f", (240, 180, 120), "C"),
        ("1f4aa", (220, 160, 90), "M"),
        ("1f480", (120, 130, 140), "S"),
        ("1f973", (255, 90, 160), "P"),
        ("2764", (235, 70, 90), "H"),
        ("1f451", (250, 200, 60), "K"),
        ("1f64f", (190, 140, 90), "P"),
    ]
    mapping: dict[str, str] = {}
    for key, color, letter in emoji_spec:
        png = emoji_dir / f"{key}.png"
        canvas = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        draw.ellipse((2, 2, 93, 93), fill=(*color, 255))
        draw.text((33, 20), letter, font=_font(40), fill=(255, 255, 255, 255))
        canvas.save(png)
        mapping[key] = f"{key}.png"
        generated.append(png)
    mapping_file = emoji_dir / "mapping.json"
    with open(mapping_file, "w", encoding="utf-8") as fh:
        json.dump(mapping, fh, indent=2, sort_keys=True)
    generated.append(mapping_file)

    write_placeholder_manifest(generated)
    print(f"Generated {len(generated)} placeholder assets under assets/_shared/.")
    print("Marked in assets/_shared/.placeholder-manifest.json. "
          "Replace with real branded assets before production.")


if __name__ == "__main__":
    main()
