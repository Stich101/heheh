"""
TikTok video yuklab olish, vaqt bo'yicha kesish va ko'rishlar sonini formatlash.
"""
import os
import re
import shutil
import subprocess
import yt_dlp
import imageio_ffmpeg

FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()
FFPROBE_PATH = shutil.which("ffprobe") or os.path.join(os.path.dirname(FFMPEG_PATH), "ffprobe.exe")
if not os.path.exists(FFPROBE_PATH):
    FFPROBE_PATH = None

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
}


def parse_timestamp(ts: str) -> float:
    parts = ts.strip().split(":")
    parts = [float(p) for p in parts]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    elif len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    raise ValueError(f"Vaqt formati noto'g'ri: {ts}")


def extract_info(tiktok_url: str) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 5,
        "ffmpeg_location": FFMPEG_PATH,
        "http_headers": HTTP_HEADERS,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(tiktok_url, download=False)


def download_raw(tiktok_url: str, out_path_no_ext: str) -> str:
    final_path = os.path.abspath(out_path_no_ext + ".mp4")
    part_path = os.path.abspath(out_path_no_ext + ".mp4.part")

    for f in [final_path, part_path]:
        if os.path.exists(f):
            try:
                os.remove(f)
            except Exception:
                pass

    opts = {
        "format": "bestvideo+bestaudio/best",
        "outtmpl": os.path.abspath(out_path_no_ext) + ".%(ext)s",
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 60,
        "retries": 5,
        "continuedl": False,
        "nopart": True,
        "ffmpeg_location": FFMPEG_PATH,
        "postprocessors": [{"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}],
        "postprocessor_args": {
            "ffmpeg": ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]
        },
        "http_headers": HTTP_HEADERS,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([tiktok_url])

    if not os.path.exists(final_path):
        raise FileNotFoundError(f"Yuklab olingan fayl topilmadi: {final_path}")
    return final_path


def trim_video(src_path: str, dst_path: str, start_sec: float, end_sec: float) -> str:
    src_path = os.path.abspath(src_path)
    dst_path = os.path.abspath(dst_path)
    if end_sec <= start_sec:
        raise ValueError(f"Trim vaqtlari noto'g'ri: start={start_sec}, end={end_sec}")
    duration = end_sec - start_sec

    cmd = [
        FFMPEG_PATH, "-y",
        "-ss", f"{start_sec:.3f}",
        "-i", src_path,
        "-t", f"{duration:.3f}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-movflags", "+faststart",
        dst_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.exists(dst_path):
        raise RuntimeError(f"ffmpeg trim xatosi:\n{result.stderr[-1000:]}")
    return dst_path


# Anti-detect qiymatlari
ZOOM_FACTOR = 0.96        # kadr 4% ichkariga kesiladi
ROTATE_DEGREES = 2        # ozgina burish
ROTATE_CROP = 0.94        # burishdan keyin qora burchaklarni yashirish uchun kesish
GRAIN_STRENGTH = 6        # donadorlik kuchi
PITCH_RATIO = 1.05946     # 1 semitone (2^(1/12))


def _atempo_chain(speed: float) -> str:
    """atempo faqat 0.5..2.0 oralig'ini qo'llaydi — kerak bo'lsa zanjir qilamiz."""
    parts = []
    remaining = speed
    while remaining < 0.5:
        parts.append("atempo=0.5")
        remaining /= 0.5
    while remaining > 2.0:
        parts.append("atempo=2.0")
        remaining /= 2.0
    parts.append(f"atempo={remaining:.5f}")
    return ",".join(parts)


def apply_effects(
    src_path: str,
    dst_path: str,
    speed: float = 1.0,
    mirror: bool = False,
    zoom: bool = False,
    grain: bool = False,
    pitch: str | None = None,
    rotate: bool = False,
) -> str:
    """Klipga speed / mirror / anti-detect effektlarini qo'llaydi.

    speed: istalgan koeffitsient (masalan 0.5, 0.95, 1.3) — audio ham mos o'zgaradi.
    mirror: True bo'lsa video gorizontal aylantiriladi (hflip).
    zoom: True bo'lsa kadr 4% ichkariga kesiladi (fingerprint o'zgaradi).
    grain: True bo'lsa ozgina donadorlik (noise) qo'shiladi.
    pitch: "up" | "down" — audio ohangi ±1 semitone o'zgaradi, tezlik o'zgarmaydi.
    rotate: True bo'lsa video 2° buriladi (qora burchaklar avtomatik kesiladi).
    """
    src_path = os.path.abspath(src_path)
    dst_path = os.path.abspath(dst_path)

    vf_parts = []
    af_parts = []

    if speed and abs(speed - 1.0) > 1e-3:
        if not 0.25 <= speed <= 4.0:
            raise ValueError(f"Speed 0.25x dan 4x gacha bo'lishi kerak: {speed}")
        vf_parts.append(f"setpts={1 / speed:.5f}*PTS")
        af_parts.append(_atempo_chain(speed))

    if rotate:
        vf_parts.append(f"rotate={ROTATE_DEGREES}*PI/180")
        vf_parts.append(
            f"crop=iw*{ROTATE_CROP}:ih*{ROTATE_CROP},"
            f"scale=trunc(iw/{ROTATE_CROP}/2)*2:trunc(ih/{ROTATE_CROP}/2)*2"
        )

    if zoom:
        vf_parts.append(
            f"crop=iw*{ZOOM_FACTOR}:ih*{ZOOM_FACTOR},"
            f"scale=trunc(iw/{ZOOM_FACTOR}/2)*2:trunc(ih/{ZOOM_FACTOR}/2)*2"
        )

    if mirror:
        vf_parts.append("hflip")

    if grain:
        vf_parts.append(f"noise=alls={GRAIN_STRENGTH}:allf=t")

    if pitch in ("up", "down"):
        ratio = PITCH_RATIO if pitch == "up" else 1 / PITCH_RATIO
        af_parts.append(
            f"asetrate=44100*{ratio:.5f},aresample=44100,atempo={1 / ratio:.5f}"
        )

    if not vf_parts and not af_parts:
        shutil.copyfile(src_path, dst_path)
        return dst_path

    cmd = [FFMPEG_PATH, "-y", "-i", src_path]
    if vf_parts:
        cmd += ["-vf", ",".join(vf_parts)]
    if af_parts:
        cmd += ["-af", ",".join(af_parts)]
    cmd += [
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-movflags", "+faststart",
        dst_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.exists(dst_path):
        raise RuntimeError(f"ffmpeg effekt xatosi:\n{result.stderr[-1000:]}")
    return dst_path


# --- Kadr (frame) sozlamalari: 1080x1920 vertikal kadr ---
FRAME_WIDTH = 1080
FRAME_HEIGHT = 1920
# Blur fon kuchi (video chetlaridagi bo'sh joy shu blur bilan to'ldiriladi).
BACKGROUND_BLUR_SIGMA = 45
BACKGROUND_BRIGHTNESS = -0.05

# Oxirida "subscribe for more" yangraganda videoning o'z ovozi shu darajaga tushadi.
OUTRO_SOURCE_DUCK = 0.3

# Har bir trim qilingan klip oxirida ovoz shu vaqt ichida 100% dan 0% ga tushadi
# (klip tugashida "chiq" etib ochib qolmasligi uchun).
CLIP_AUDIO_FADE_OUT = 0.40

# Color correction (edit'larda ko'p ishlatiladigan ko'rinish): ranglar to'yingan,
# kontrast biroz kuchli, ozgina sharpen. Kuchini shu raqamlar bilan sozlanadi.
COLOR_SATURATION = 1.18
COLOR_CONTRAST = 1.06
COLOR_BRIGHTNESS = 0.01
COLOR_GAMMA = 0.98
COLOR_SHARPEN = 0.6

# Kadr tezligi va audio sozlamalari: har bir klip aynan shu formatga keltiriladi,
# shunda melt ulaganda ovoz bilan tasvir orasida sekin-asta "delay" paydo bo'lmaydi.
FRAME_RATE = 60
AUDIO_RATE = 48000
AUDIO_CHANNELS = 2


def get_video_size(video_path: str) -> tuple[int, int]:
    """Video kadr o'lchamini (kenglik, balandlik) qaytaradi."""
    video_path = os.path.abspath(video_path)
    if FFPROBE_PATH:
        cmd = [
            FFPROBE_PATH, "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "csv=p=0:s=x",
            video_path,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        match = re.search(r"(\d+)x(\d+)", result.stdout)
        if match:
            return int(match.group(1)), int(match.group(2))

    result = subprocess.run([FFMPEG_PATH, "-i", video_path], capture_output=True, text=True)
    match = re.search(r",\s(\d{2,5})x(\d{2,5})[,\s]", result.stderr)
    if match:
        return int(match.group(1)), int(match.group(2))
    raise RuntimeError(f"Video o'lchamini aniqlab bo'lmadi: {video_path}")


def video_rect_in_frame(src_path: str, area: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """`fit_into_frame` dan keyin videoning kadrdagi haqiqiy joyi (x, y, w, h).

    Watermark shu maydonning pastki o'rtasiga qo'yiladi (blur fonga emas).
    """
    area_x, area_y, area_w, area_h = area
    src_w, src_h = get_video_size(src_path)
    scaled_h = int(round(src_h * area_w / src_w))
    scaled_h -= scaled_h % 2  # ffmpeg scale=-2 juft balandlik beradi
    placed_h = min(scaled_h, area_h)
    top = area_y + (area_h - placed_h) // 2
    return (area_x, top, area_w, placed_h)


def cut_snippet(src_path: str, dst_path: str, duration: float, volume: float = 1.0) -> str:
    """Klipning o'rtasidan qisqa parcha kesib oladi (intro hook uchun).

    volume: parcha ovozi (ding va sarlavha audiosi yaxshi eshitilishi uchun pasaytiriladi).
    """
    src_path = os.path.abspath(src_path)
    dst_path = os.path.abspath(dst_path)

    source_duration = get_duration_seconds(src_path)
    duration = min(duration, source_duration)
    start = max(0.0, (source_duration - duration) / 2)

    cmd = [
        FFMPEG_PATH, "-y",
        "-ss", f"{start:.3f}",
        "-i", src_path,
        "-t", f"{duration:.3f}",
        "-af", f"volume={volume}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-movflags", "+faststart",
        dst_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.exists(dst_path):
        raise RuntimeError(f"ffmpeg intro parcha xatosi:\n{result.stderr[-1000:]}")
    return dst_path


def fit_into_frame(
    src_path: str,
    dst_path: str,
    area: tuple[int, int, int, int],
    blur_sigma: int = BACKGROUND_BLUR_SIGMA,
    audio_fade_out: float = CLIP_AUDIO_FADE_OUT,
    colour_correct: bool = True,
) -> str:
    """Klipni 1080x1920 kadrga joylaydi: fon — blur qilingan video, ustida asl video.

    area: (x, y, width, height) — video shu maydondan chiqmaydi.
    Video kenglik bo'yicha kadrga to'liq (1080) cho'ziladi, balandligi maydondan
    baland bo'lsa markazidan kesiladi (tepasi/pasti qirqiladi), past bo'lsa
    maydon markazida turadi. Qolgan joy blur fon bilan to'ladi (qora emas).

    audio_fade_out: klip oxirida ovoz shu vaqt ichida 100% dan 0% ga tushadi.
    colour_correct: asl video (fon emas) ozgina color correction oladi.
    """
    src_path = os.path.abspath(src_path)
    dst_path = os.path.abspath(dst_path)
    area_x, area_y, area_w, area_h = area

    grade = ""
    if colour_correct:
        grade = (
            f"eq=saturation={COLOR_SATURATION}:contrast={COLOR_CONTRAST}"
            f":brightness={COLOR_BRIGHTNESS}:gamma={COLOR_GAMMA},"
            f"unsharp=5:5:{COLOR_SHARPEN}:5:5:0.0,"
        )

    filter_complex = (
        "[0:v]split=2[bg][fg];"
        f"[bg]scale={FRAME_WIDTH}:{FRAME_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={FRAME_WIDTH}:{FRAME_HEIGHT},gblur=sigma={blur_sigma},"
        f"eq=brightness={BACKGROUND_BRIGHTNESS},setsar=1[bgout];"
        f"[fg]scale={area_w}:-2,crop=w={area_w}:h='min(ih,{area_h})',{grade}setsar=1[fgout];"
        f"[bgout][fgout]overlay=x={area_x}:y='{area_y}+({area_h}-h)/2':format=auto[vout]"
    )

    # Ovoz: har doim mavjud bo'lsin (bo'lmasa jimlik), video bilan aynan bir xil
    # uzunlikda tugasin — shunda kliplar ulanganda ovoz siljib qolmaydi.
    duration = get_duration_seconds(src_path)
    fade = min(audio_fade_out, duration) if audio_fade_out > 0 else 0.0
    fade_filter = (
        f"afade=t=out:st={max(0.0, duration - fade):.3f}:d={fade:.3f}," if fade > 0 else ""
    )

    audio_inputs: list[str] = []
    if has_audio_stream(src_path):
        audio_chain = (
            f"[0:a]aresample={AUDIO_RATE}:async=1:first_pts=0,"
            f"aformat=channel_layouts=stereo,{fade_filter}"
            f"apad=whole_dur={duration:.3f},atrim=0:{duration:.3f},asetpts=N/SR/TB[aout]"
        )
    else:
        audio_inputs = [
            "-f", "lavfi",
            "-i", f"anullsrc=r={AUDIO_RATE}:cl=stereo",
        ]
        audio_chain = "[1:a]aformat=channel_layouts=stereo[aout]"

    filter_complex = f"{filter_complex};{audio_chain}"

    cmd = [
        FFMPEG_PATH, "-y", "-i", src_path,
        *audio_inputs,
        "-filter_complex", filter_complex,
        "-map", "[vout]",
        "-map", "[aout]",
        "-t", f"{duration:.3f}",
        "-r", str(FRAME_RATE), "-fps_mode", "cfr",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", str(AUDIO_RATE), "-ac", str(AUDIO_CHANNELS),
        "-movflags", "+faststart",
        dst_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.exists(dst_path):
        raise RuntimeError(f"ffmpeg kadrga joylash xatosi:\n{result.stderr[-1500:]}")
    return dst_path


def has_audio_stream(video_path: str) -> bool:
    if not FFPROBE_PATH:
        return True
    cmd = [
        FFPROBE_PATH, "-v", "error",
        "-select_streams", "a",
        "-show_entries", "stream=index",
        "-of", "csv=p=0",
        os.path.abspath(video_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return bool(result.stdout.strip())


def add_intro_outro_audio(
    src_video: str,
    dst_video: str,
    intro_paths: list[str],
    outro_path: str | None,
    intro_volume: float = 1.0,
    outro_volume: float = 1.0,
    outro_duck: float = OUTRO_SOURCE_DUCK,
) -> str:
    """Video boshiga intro audiolarni, oxiriga outro audioni qo'shadi (mix qiladi).

    intro_paths: 0-soniyadan boshlab birga yangraydigan fayllar (masalan sarlavha
    ovozi + ding).
    outro_path: video tugashiga shu audio uzunligi qolganda boshlanadi — shu payt
    videoning o'z ovozi `outro_duck` ga pasayadi, "subscribe for more" aniq
    eshitilishi uchun.
    """
    src_video = os.path.abspath(src_video)
    dst_video = os.path.abspath(dst_video)

    intro_paths = [os.path.abspath(p) for p in intro_paths if p and os.path.exists(p)]
    if outro_path and not os.path.exists(outro_path):
        outro_path = None

    extra: list[tuple[str, float, float]] = []  # (path, volume, delay_seconds)
    for path in intro_paths:
        extra.append((path, intro_volume, 0.0))

    video_duration = get_duration_seconds(src_video)
    outro_start: float | None = None
    if outro_path:
        outro_path = os.path.abspath(outro_path)
        outro_duration = get_duration_seconds(outro_path)
        outro_start = max(0.0, video_duration - outro_duration)
        extra.append((outro_path, outro_volume, outro_start))

    if not extra:
        shutil.copyfile(src_video, dst_video)
        return dst_video

    cmd = [FFMPEG_PATH, "-y", "-i", src_video]
    for path, _volume, _delay in extra:
        cmd += ["-i", path]

    labels = []
    filters = []
    if has_audio_stream(src_video):
        source_filter = "[0:a]aresample=48000,aformat=channel_layouts=stereo"
        if outro_start is not None and outro_duck < 1.0:
            source_filter += (
                f",volume=volume='if(gte(t,{outro_start:.3f}),{outro_duck},1)':eval=frame"
            )
        filters.append(f"{source_filter}[a0]")
        labels.append("[a0]")

    for index, (_path, volume, delay) in enumerate(extra, start=1):
        delay_ms = int(round(delay * 1000))
        label = f"[x{index}]"
        filters.append(
            f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"volume={volume},adelay=delays={delay_ms}:all=1{label}"
        )
        labels.append(label)

    filters.append(
        "".join(labels)
        + f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,"
        "alimiter=limit=0.95[aout]"
    )

    cmd += [
        "-filter_complex", ";".join(filters),
        "-map", "0:v",
        "-map", "[aout]",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        "-movflags", "+faststart",
        dst_video,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.exists(dst_video):
        raise RuntimeError(f"ffmpeg audio mix xatosi:\n{result.stderr[-1500:]}")
    return dst_video


def get_duration_seconds(video_path: str) -> float:
    if FFPROBE_PATH:
        cmd = [
            FFPROBE_PATH,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            os.path.abspath(video_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0:
            try:
                return float(result.stdout.strip())
            except ValueError:
                pass

    cmd = [FFMPEG_PATH, "-i", os.path.abspath(video_path)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
    if match:
        h, m, s = match.groups()
        return float(h) * 3600 + float(m) * 60 + float(s)
    raise RuntimeError(f"Video davomiyligini aniqlab bo'lmadi: {video_path}")


def format_view_count(n) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "0"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}m".replace(".0m", "m")
    if n >= 1_000:
        return f"{n / 1_000:.0f}k"
    return str(n)
