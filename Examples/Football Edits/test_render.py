"""Lokal test: uch xil o'lchamdagi klip bilan to'liq render (bot/Telegram ishlatilmaydi)."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "telegram_edit_bot"))

import config  # noqa: E402
import mlt_builder  # noqa: E402
import video_utils  # noqa: E402

FF = video_utils.FFMPEG_PATH
WORK = os.path.join(config.BASE_DIR, "temp")
os.makedirs(WORK, exist_ok=True)

SIZES = [("1080x1920", "full vertical"), ("1920x1080", "wide"), ("720x900", "small")]


def make_clip(index: int, size: str) -> str:
    path = os.path.join(WORK, f"src_{index}.mp4")
    cmd = [
        FF, "-y",
        "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration=4",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


clips = []
names = ["Ronaldo \U0001F1F5\U0001F1F9", "Mbappe \U0001F525", "Some Very Long Placement Name Here \U0001F480"]
for i, (size, _label) in enumerate(SIZES):
    clips.append({
        "name": names[i],
        "cc": "@salarxeditz",
        "song": ["Sped up", "Kordhell - Murder In My Mind",
                 "Kordhell - Murder In My Mind (super long song title for testing)"][i],
        "rank": [3, 2, 1][i],
        "trimmed_video_path": make_clip(i, size),
    })

mlt_path = os.path.join(WORK, "test_project.mlt")
mlt_builder.build_final_mlt(clips, mlt_path)
rendered = os.path.join(WORK, "test_rendered.mp4")
mlt_builder.render_mlt_to_video(mlt_path, rendered)

final = os.path.join(config.OUTPUT_FOLDER, "test_final.mp4")
intro = [p for p in (config.INTRO_TITLE_AUDIO, config.INTRO_DING_AUDIO) if p]
video_utils.add_intro_outro_audio(rendered, final, intro, config.OUTRO_AUDIO)
print("FINAL:", final, video_utils.get_duration_seconds(final))

for label, ts in [("hook", 1), ("seg1", 4), ("seg2", 9), ("seg3", 13)]:
    shot = os.path.join(WORK, f"shot_{label}.png")
    subprocess.run([FF, "-y", "-ss", str(ts), "-i", final, "-frames:v", "1", shot],
                   check=True, capture_output=True)
    print("SHOT:", shot)
