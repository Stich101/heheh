"""End-to-end render test (requires ffmpeg on PATH).

Generates dummy assets, processes 3 clips, renders the final JJK MP4 with
comments at the real production canvas (1080x1920), and validates it with the
strict production profile. No network access.

Run:  python -m tests.e2e_render_test
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw

import math

from rankforge import config as cfg_mod
from rankforge.config import Settings
from rankforge.db import Database
from rankforge.render import pipeline
from rankforge.render.timing import build_timeline
from rankforge.validation import validate_production_final, ffmpeg_available, inspect, FFMPEG



def run(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed:\n{result.stderr[-2000:]}")


def make_video(path: Path, pattern: str, duration: float, size: str = "1080x1920",
               audio: bool = True, freq: int = 440) -> None:
    args = [FFMPEG, "-y", "-f", "lavfi", "-i", f"{pattern}=duration={duration}:size={size}:rate=30"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={duration}"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast"]
    if audio:
        args += ["-c:a", "aac"]
    args += [str(path)]
    run(args)


def make_audio(path: Path, duration: float, frequency: int = 300) -> None:
    run([FFMPEG, "-y", "-f", "lavfi", "-i", f"sine=frequency={frequency}:duration={duration}",
         "-c:a", "libmp3lame", "-q:a", "2", str(path)])


def make_png(path: Path, size=(1080, 1920), color=(40, 40, 60), text: str = "",
             mode: str = "RGB") -> None:
    img = Image.new(mode, size, color)
    if text:
        d = ImageDraw.Draw(img)
        d.text((50, 50), text, fill=(255, 255, 255))
    img.save(path)


def main() -> int:
    if not ffmpeg_available():
        print("ffmpeg not available; skipping e2e render test")
        return 0

    channel = "jjk"
    VIDEO_SIZE = "1080x1920"
    tmp = Path(tempfile.mkdtemp(prefix="rankforge_e2e_"))
    print(f"tmp: {tmp}")

    # Monkeypatch asset roots to the temp tree (channel config JSONs stay real).
    assets_root = tmp / "assets"
    shared = assets_root / "_shared"
    for rel in ("backgrounds", "header", "intro", "ding", "cta", "songs",
                "watermark", "fonts"):
        (assets_root / channel / rel).mkdir(parents=True, exist_ok=True)
    for rel in ("comment_box", "emoji", "songs", "fonts"):
        (shared / rel).mkdir(parents=True, exist_ok=True)

    cfg_mod.ASSETS_ROOT = assets_root
    cfg_mod.SHARED_ASSET_DIR = shared

    # Song path validation reads ASSETS_ROOT from its own module globals.
    import rankforge.song as song_mod
    song_mod.ASSETS_ROOT = assets_root
    song_mod.SHARED_ASSET_DIR = shared

    # Dummy assets (production canvas size). No CTA video (the reference
    # template has none); cta.mp3 is the outro "subscribe for more" audio.
    make_png(assets_root / channel / "backgrounds" / "background.png")
    make_png(assets_root / channel / "header" / "header.png", (1080, 100), (20, 20, 30))
    make_png(assets_root / channel / "watermark" / "watermark.png", (240, 68), (0, 0, 0, 0), mode="RGBA")
    make_png(shared / "comment_box" / "comment_box.png", (960, 110), (0, 0, 0, 0), mode="RGBA")
    make_audio(assets_root / channel / "intro" / "intro.mp3", 1.0, 500)
    make_audio(assets_root / channel / "ding" / "ding.mp3", 0.4, 1000)
    make_audio(assets_root / channel / "cta" / "cta.mp3", 1.0, 300)
    make_audio(assets_root / channel / "songs" / "beat.mp3", 20.0, 220)

    settings = Settings(
        root=tmp,
        data_dir=tmp / "data",
        downloads_dir=tmp / "downloads",
        output_dir=tmp / "output",
        logs_dir=tmp / "logs",
        sessions_dir=tmp / "sessions",
        channel=channel,
        gemini_api_keys=[],
    )
    for d in (settings.data_dir, settings.downloads_dir, settings.output_dir,
              settings.logs_dir, settings.sessions_dir):
        d.mkdir(parents=True, exist_ok=True)

    cfg = cfg_mod.load_channel_config(channel)
    # Keep the real production canvas: 1080x1920 @ 30fps.

    db = Database(settings.data_dir / "rankforge.db")

    # Sources (no downloads; just register rows)
    source_ids = []
    for i, (vid, dur) in enumerate([("3001", 6.0), ("3002", 6.0), ("3003", 6.0)], start=1):
        source_ids.append(db.add_source(
            tiktok_video_id=vid,
            normalized_url=f"https://www.tiktok.com/video/{vid}",
            creator=f"creator{i}",
            title="test",
            description="",
            hashtags="jjk",
            duration_seconds=dur,
            local_path=str(tmp / f"src{i}.mp4"),
            status="available",
            channel=channel,
        ))
        make_video(tmp / f"src{i}.mp4", ["testsrc", "testsrc2", "smptehdbars"][i - 1], dur,
                   VIDEO_SIZE, freq=[880, 660, 440][i - 1])

    # Batch
    batch_id = db.create_batch(channel, subject="Fights")
    for idx, sid in enumerate(source_ids):
        cs = {
            "trim_start": 0.0, "trim_end": 4.0, "speed": 1.0, "mirror": 0,
            "zoom": 1.0, "crop": None, "grain": 0.0, "pitch": 0.0,
            "color_correction": None, "rotate": 0,
        }
        db.add_clip(
            batch_id, source_id=sid, channel=channel,
            source_url=f"https://www.tiktok.com/video/{db.source(sid)['tiktok_video_id']}",
            local_path=str(tmp / f"src{idx+1}.mp4"),
            creator=f"creator{idx+1}",
            placement=[3, 2, 1][idx],
            **cs,
            status="pending",
        )

    db.set_batch_song(batch_id, str(assets_root / channel / "songs" / "beat.mp3"))

    # Process clips
    clips = db.clips_in_batch(batch_id)
    for row in clips:
        pipeline.process_clip(db, int(row["id"]), channel, cfg, settings)
    clips = db.clips_in_batch(batch_id)

    # Comments for jjk
    for row in clips:
        db.add_comments(int(row["id"]), [
            {"text": "mark is cooking \U0001f62d\U0001f64f", "start_s": 0.5, "end_s": 2.5},
            {"text": "bro is different", "start_s": 2.6, "end_s": 3.5},
        ], model="test-model")

    # Render final
    final = pipeline.render_final(db, batch_id, channel, cfg, settings,
                                  comments_enabled=True)
    media = validate_production_final(final, expected_duration=None)
    print(f"final: {final}")
    print(f"  duration={media.duration:.2f}s codec={media.video().codec} "
          f"{media.video().width}x{media.video().height}")
    assert media.video() and media.audio()
    assert media.video().width == 1080 and media.video().height == 1920
    assert media.duration > 5.0, "final video too short"

    # --- Audio content verification: continuous song + single final fade ---
    # Rebuild the timeline from the processed clips to know exact boundaries.
    clip_rows = [
        {"placement": int(r["placement"]), "processed_path": r["processed_path"],
         "creator": r["creator"], "clip_duration": inspect(r["processed_path"]).duration}
        for r in clips
    ]
    # The ranking sequence starts at t=0; the intro mp3 (1.0s) defines the
    # audio intro window; the cta.mp3 (1.0s) is the outro "subscribe for more"
    # over the very end (11..12s). No CTA video: total == ranking_end.
    tl = build_timeline(clip_rows, cfg, intro_audio_duration=1.0,
                        outro_audio_duration=1.0)
    ranking_start = tl.ranking_start
    ranking_end = tl.ranking_end
    song_fade_start = tl.song_fade_start
    assert [s.placement for s in tl.ordered_segments()] == [3, 2, 1], "ranking order must be #3->#2->#1"

    wav = tmp / "final_audio.wav"
    run([FFMPEG, "-y", "-i", str(final), "-vn", "-acodec", "pcm_s16le",
         "-ar", "48000", "-ac", "2", str(wav)])
    import struct as _struct, wave as _wave
    wf = _wave.open(str(wav), "rb")
    raw = wf.readframes(wf.getnframes())
    wf.close()
    n = len(raw) // 2
    samples = _struct.unpack("<" + "h" * n, raw[:n * 2]) if n else []
    left = samples[0::2] if samples else []
    rate = 48000
    win = int(rate * 0.25)

    def rms_db(t: float) -> float:
        i = int(t * rate)
        chunk = left[i:i + win]
        if not chunk:
            return -91.0
        rms = (sum(x * x for x in chunk) / len(chunk)) ** 0.5
        return 20 * math.log10(rms / 32768) if rms > 0 else -91.0

    def rms_db(t: float) -> float:
        i = int(t * rate)
        chunk = left[i:i + win]
        if not chunk:
            return -91.0
        rms = (sum(x * x for x in chunk) / len(chunk)) ** 0.5
        return 20 * math.log10(rms / 32768) if rms > 0 else -91.0

    # Song must be audible (continuous) throughout the ranking span (skip the
    # final 0.5s fade window which we allow to drop).
    song_mid = rms_db(ranking_start + 1.0)
    song_late = rms_db(ranking_end - 1.0)
    assert song_mid > -60, f"song silent at ranking mid ({song_mid} dB)"
    assert song_late > -60, f"song silent just before fade ({song_late} dB)"
    # The outro "subscribe for more" audio must be audible over the very end
    # of the ranking (the song is ducked to 0.3 while it plays).
    outro_db = rms_db(ranking_end - 0.1)
    assert outro_db > -40, f"outro audio not audible at ranking end ({outro_db} dB)"
    print(f"  audio: song continuous ({song_mid:.1f}/{song_late:.1f} dB), "
          f"outro over end ({outro_db:.1f} dB), order ok")

    # --- Clip-audio mode: each TikTok video keeps its own sound --------------
    # Re-render the same batch with the original-sound sentinel, then verify
    # each clip's distinct tone is audible inside its own segment window. The
    # clip-audio intro window (clip #3 silent while the ranking mp3 plays) is
    # exercised end-to-end here.
    from rankforge.song import CLIP_AUDIO_SENTINEL
    db.set_batch_song(batch_id, CLIP_AUDIO_SENTINEL)
    final2 = pipeline.render_final(db, batch_id, channel, cfg, settings,
                                   comments_enabled=True)
    media2 = validate_production_final(final2, expected_duration=None)
    print(f"clip-audio final: {final2}")
    print(f"  duration={media2.duration:.2f}s codec={media2.video().codec}")

    wav2 = tmp / "final2_audio.wav"
    run([FFMPEG, "-y", "-i", str(final2), "-vn", "-acodec", "pcm_s16le",
         "-ar", "48000", "-ac", "1", str(wav2)])
    wf = _wave.open(str(wav2), "rb")
    raw = wf.readframes(wf.getnframes())
    wf.close()
    mono = _struct.unpack("<" + "h" * (len(raw) // 2), raw)
    rate = 48000

    def dominant_freq(t: float, win: float = 0.6) -> float:
        i = int(t * rate)
        chunk = mono[i:i + int(rate * win)]
        crossings = sum(1 for a, b in zip(chunk, chunk[1:]) if (a < 0) != (b < 0))
        if not chunk or crossings == 0:
            return 0.0
        return crossings * rate / (2 * len(chunk))

    def mono_rms_db(t: float, win: int = int(rate * 0.25)) -> float:
        i = int(t * rate)
        chunk = mono[i:i + win]
        if not chunk:
            return -91.0
        rms = (sum(x * x for x in chunk) / len(chunk)) ** 0.5
        return 20 * math.log10(rms / 32768) if rms > 0 else -91.0

    for placement, expected in ((3, 880), (2, 660), (1, 440)):
        seg = tl.segment_for_placement(placement)
        f = dominant_freq((seg.start + seg.end) / 2)
        assert abs(f - expected) < 60, (
            f"clip #{placement} tone expected ~{expected}Hz, got {f:.0f}Hz")
        print(f"  clip #{placement} tone ~{f:.0f}Hz (expected {expected}Hz)")
    print("  clip-audio: distinct per-clip tones ok, no CTA tail")

    print("E2E render test PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
