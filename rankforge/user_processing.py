"""Interactive per-clip processing prompts.

User trim/settings are authoritative. Every value is validated; invalid input is
rejected and re-prompted (never silently defaulted for trim or placement).

UX (per product spec): trim start/end, placement 1/2/3, speed, mirror y/n,
zoom (intended subtle 4%), grain y/n, pitch none/up/down, color y/n, and a
small intended rotation (0/90/180/270).
"""
from __future__ import annotations

from dataclasses import dataclass

from . import logger
from .placement import check_placement, VALID_PLACEMENTS

log = logger.get_logger("user_processing")

VALID_ROTATIONS = (0, 90, 180, 270)

# Intended magnitudes for the friendly prompts.
ZOOM_INTENDED = 1.04          # subtle 4% zoom
GRAIN_INTENDED = 8.0          # fixed film-grain intensity when enabled
PITCH_UP_ST = 2.0             # semitones
PITCH_DOWN_ST = -2.0
COLOR_PRESET = "brightness=1.06:contrast=1.08:saturation=1.15"


@dataclass
class ClipSettings:
    trim_start: float = 0.0
    trim_end: float = 0.0
    placement: int = 0
    speed: float = 1.0
    mirror: bool = False
    zoom: float = 1.0
    crop: str = ""             # legacy field, kept for DB compatibility
    grain: float = 0.0         # 0 = none
    pitch: float = 0.0         # semitones (0 = none)
    color_correction: str = ""  # ffmpeg eq params, or ""
    rotate: int = 0

    def as_effects_json(self) -> dict:
        return {
            "speed": self.speed,
            "mirror": self.mirror,
            "zoom": self.zoom,
            "crop": self.crop,
            "grain": self.grain,
            "pitch": self.pitch,
            "color_correction": self.color_correction,
            "rotate": self.rotate,
        }


def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        value = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        value = ""
    return value if value else default


def _ask_float(prompt: str, default: float | None = None,
               minimum: float | None = None, maximum: float | None = None) -> float:
    while True:
        raw = _ask(prompt, "" if default is None else str(default))
        try:
            value = float(raw)
        except ValueError:
            print(f"Invalid number: {raw!r}. Try again.")
            continue
        if minimum is not None and value < minimum:
            print(f"Value must be >= {minimum}. Try again.")
            continue
        if maximum is not None and value > maximum:
            print(f"Value must be <= {maximum}. Try again.")
            continue
        return value


def _ask_int(prompt: str, default: int | None = None,
             choices: tuple[int, ...] = ()) -> int:
    while True:
        raw = _ask(prompt, "" if default is None else str(default))
        try:
            value = int(float(raw))
        except ValueError:
            print(f"Invalid integer: {raw!r}. Try again.")
            continue
        if choices and value not in choices:
            print(f"Invalid choice {value}. Allowed: {', '.join(map(str, choices))}. Try again.")
            continue
        return value


def _ask_bool(prompt: str, default: bool = False) -> bool:
    while True:
        raw = _ask(prompt, "y" if default else "n").lower()
        if raw in ("y", "yes", "true", "1"):
            return True
        if raw in ("n", "no", "false", "0"):
            return False
        print("Answer y or n.")


def _ask_choice(prompt: str, choices: dict[str, str], default: str = "") -> str:
    """Ask a labeled choice. ``choices`` maps a short key to its description."""
    allowed = ", ".join(f"{key}({desc})" for key, desc in choices.items())
    while True:
        raw = _ask(f"{prompt} [{allowed}]", default).lower()
        if raw in choices:
            return raw
        print(f"Invalid choice. Allowed: {allowed}. Try again.")


def collect_trim(duration: float) -> tuple[float, float]:
    """Ask trim start/end, validated against the source duration."""
    while True:
        start = _ask_float(f"Trim start (0..{duration:.1f}s)", 0.0, 0.0, duration)
        end = _ask_float(f"Trim end ({start:.1f}..{duration:.1f}s)", duration,
                         start, duration)
        if end - start <= 0:
            print("Trim end must be after trim start. Try again.")
            continue
        if end - start < 0.5:
            print("Trimmed clip must be at least 0.5s long. Try again.")
            continue
        return start, end


def collect_clip_settings(duration: float, used_placements: list[int],
                          clip_label: str) -> ClipSettings:
    """Collect all authoritative user settings for one clip."""
    print(f"\n--- Processing clip: {clip_label} (source duration {duration:.1f}s) ---")

    trim_start, trim_end = collect_trim(duration)

    while True:
        placement = _ask_int(
            "Placement (1, 2 or 3)", None, VALID_PLACEMENTS
        )
        error = check_placement(used_placements, placement)
        if error:
            print(f"Rejected: {error}")
            continue
        break

    speed = _ask_float("Speed (0.25..4.0)", 1.0, 0.25, 4.0)
    mirror = _ask_bool("Mirror horizontally?", False)

    zoom = ZOOM_INTENDED if _ask_bool(
        "Apply a subtle 4% zoom?", False
    ) else 1.0

    grain = GRAIN_INTENDED if _ask_bool(
        "Add film grain?", False
    ) else 0.0

    pitch_choice = _ask_choice(
        "Pitch shift",
        {"none": "keep as-is", "up": "slightly higher", "down": "slightly lower"},
        default="none",
    )
    pitch = {"none": 0.0, "up": PITCH_UP_ST, "down": PITCH_DOWN_ST}[pitch_choice]

    color_correction = COLOR_PRESET if _ask_bool(
        "Apply color grade?", False
    ) else ""

    rotate = _ask_int("Rotate (0=none, 90, 180, 270)", 0, VALID_ROTATIONS)

    return ClipSettings(
        trim_start=trim_start,
        trim_end=trim_end,
        placement=placement,
        speed=speed,
        mirror=mirror,
        zoom=zoom,
        crop="",
        grain=grain,
        pitch=pitch,
        color_correction=color_correction,
        rotate=rotate,
    )
