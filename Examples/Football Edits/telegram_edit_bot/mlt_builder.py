"""
MLT builder.

Ishlash tartibi:
1. Har bir trim qilingan klip ffmpeg bilan 1080x1920 kadrga joylanadi
   (fon — blur qilingan videoning o'zi, ustida asl video markazda).
2. Har bir klip uchun bitta to'liq kadr overlay PNG chiziladi (sarlavha,
   1-2-3 ranklar, Song va nevinranks yozuvlari — hammasi soya bilan).
3. MLT faqat kliplarni ketma-ket qo'yadi va overlay PNG ni ustiga qo'yadi
   (dynamictext ishlatilmaydi — shuning uchun hech qanday matn kesilmaydi).
"""
import os
import time
import subprocess
import xml.etree.ElementTree as ET

import config
import video_utils
import overlay_utils

PROFILE_ATTRS = {
    "description": "Vertical 1080x1920",
    "width": "1080",
    "height": "1920",
    "progressive": "1",
    "sample_aspect_num": "1",
    "sample_aspect_den": "1",
    "display_aspect_num": "9",
    "display_aspect_den": "16",
    "frame_rate_num": "60",
    "frame_rate_den": "1",
    "colorspace": "709",
}

# Videoning pastki o'rtasidagi watermark.
WATERMARK_TEXT = "nevinranks"

# Intro hook: eng yaxshi (1-o'rin) klipdan olingan qisqa parcha video boshida
# ding + sarlavha audiosi bilan birga ketadi. Parcha ovozi pasaytiriladi.
HOOK_AUDIO_VOLUME = 0.18
HOOK_MIN_SECONDS = 0.30
# ====== BOSHIDAGI QIRQILGAN PARCHA UZUNLIGI (sekund) ======
# Faqat shu raqamni o'zgartirsangiz bo'ladi (masalan 0.50 yoki 1.20).
HOOK_MAX_SECONDS = 1.20
HOOK_FALLBACK_SECONDS = 1.20


def _format_timecode(seconds: float) -> str:
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours:02d}:{minutes:02d}:{secs:06.3f}"


def _add_overlay_filter(parent: ET.Element, filter_id: str, out_time: str, png_path: str) -> None:
    """To'liq kadr (1080x1920) overlay PNG ni video ustiga qo'yadi."""
    filter_elem = ET.SubElement(
        parent,
        "filter",
        {
            "id": filter_id,
            "in": "00:00:00.000",
            "out": out_time,
        },
    )
    ET.SubElement(filter_elem, "property", name="mlt_service").text = "watermark"
    ET.SubElement(filter_elem, "property", name="shotcut:filter").text = "watermark"
    ET.SubElement(filter_elem, "property", name="resource").text = os.path.abspath(png_path)
    ET.SubElement(filter_elem, "property", name="composite.geometry").text = "0=0/0:100%x100%:100"
    ET.SubElement(filter_elem, "property", name="composite.fill").text = "1"
    ET.SubElement(filter_elem, "property", name="composite.distort").text = "0"
    ET.SubElement(filter_elem, "property", name="composite.halign").text = "centre"
    ET.SubElement(filter_elem, "property", name="composite.valign").text = "middle"
    ET.SubElement(filter_elem, "property", name="composite.progressive").text = "1"
    ET.SubElement(filter_elem, "property", name="producer.mlt_image_format").text = "rgba"
    # PNG faqat bitta kadr — butun klip davomida ushlab turish uchun.
    ET.SubElement(filter_elem, "property", name="producer.eof").text = "loop"
    ET.SubElement(filter_elem, "property", name="producer.length").text = "1"
    ET.SubElement(filter_elem, "property", name="producer.ttl").text = "1"


def _safe_text(value: str, fallback: str) -> str:
    text = (value or "").strip()
    return text or fallback


def _title_spec(template: dict) -> dict:
    """Sarlavhaning o'rtadagi qismi: temp matni yoki logo PNG."""
    if template.get("mode") == "png" and template.get("logo"):
        return {
            "mode": "png",
            "logo_path": os.path.join(config.LOGOS_FOLDER, template["logo"]),
        }
    return {
        "mode": "text",
        "text": _safe_text(template.get("text") or template.get("name"), "Football"),
        "colour": template.get("colour") or "#ffe3242b",
    }


def _hook_duration() -> float:
    """Intro parchasi uzunligi: boshidagi audiolarning eng uzuni, HOOK_MAX_SECONDS gacha."""
    durations = []
    for audio in (config.INTRO_TITLE_AUDIO, config.INTRO_DING_AUDIO):
        if audio and os.path.exists(audio):
            try:
                durations.append(video_utils.get_duration_seconds(audio))
            except Exception as exc:
                print(f"  [Intro] audio uzunligi o'qilmadi ({audio}): {exc}")
    if not durations:
        return HOOK_FALLBACK_SECONDS
    return min(HOOK_MAX_SECONDS, max(HOOK_MIN_SECONDS, max(durations)))


def _hook_source(clips: list[dict]) -> str | None:
    """Intro parchasi olinadigan klip: 1-o'rin, bo'lmasa 2-o'rin."""
    ranked_map = {clip.get("rank"): clip for clip in clips}
    for rank in (1, 2):
        clip = ranked_map.get(rank)
        if clip and clip.get("trimmed_video_path"):
            return clip["trimmed_video_path"]
    return clips[0].get("trimmed_video_path")


def _visible_ranks(clips: list[dict], clip_index: int) -> list[tuple[int, str]]:
    """Shu segmentda ko'rinadigan rank qatorlari.

    Raqamlar (1. 2. 3.) doim ko'rinadi; nom esa o'z segmenti boshlanganda
    chiqadi va oxirigacha turadi. Tartib: 3 -> 2 -> 1.
    """
    ranked_map = {clip.get("rank"): clip for clip in clips}
    rows: list[tuple[int, str]] = []
    for rank in (1, 2, 3):
        reveal_order = 3 - rank  # rank3 -> 0, rank2 -> 1, rank1 -> 2
        name = ""
        if reveal_order <= clip_index:
            name = _safe_text((ranked_map.get(rank) or {}).get("name"), "")
        rows.append((rank, name))
    return rows


def build_final_mlt(clips: list[dict], output_mlt_path: str, template: dict | None = None) -> str:
    if not clips:
        raise ValueError("Kliplar bo'sh, MLT qurib bo'lmaydi.")

    output_mlt_path = os.path.abspath(output_mlt_path)
    work_dir = os.path.dirname(output_mlt_path)
    prefix = os.path.splitext(os.path.basename(output_mlt_path))[0]
    os.makedirs(work_dir, exist_ok=True)

    root = ET.Element(
        "mlt",
        {
            "LC_NUMERIC": "C",
            "version": "7.41.0",
            "title": "Shotcut version 26.8.1",
        },
    )
    ET.SubElement(root, "profile", PROFILE_ATTRS)

    template = template or {"name": "football", "mode": "text", "text": "Football", "colour": "#ffe3242b"}
    title = _title_spec(template)

    producers_info = []

    def add_producer(producer_id: str, video_path: str, overlay_png: str) -> None:
        duration_seconds = video_utils.get_duration_seconds(video_path)
        out_time = _format_timecode(duration_seconds)
        producer = ET.SubElement(
            root,
            "producer",
            {
                "id": producer_id,
                "in": "00:00:00.000",
                "out": out_time,
            },
        )
        ET.SubElement(producer, "property", name="resource").text = os.path.abspath(video_path)
        ET.SubElement(producer, "property", name="mlt_service").text = "avformat-novalidate"
        ET.SubElement(producer, "property", name="length").text = out_time
        _add_overlay_filter(producer, f"filter_overlay_{producer_id}", out_time, overlay_png)
        producers_info.append({"id": producer_id, "out_time": out_time})

    # 0. Intro hook: 1-o'rin klipidan olingan parcha (faqat sarlavha ko'rinadi,
    #    ranklar/Song/CC hali chiqmaydi), ovozi past — ding va sarlavha audiosi
    #    ustidan yaxshi eshitiladi.
    hook_source = _hook_source(clips)
    if hook_source:
        try:
            snippet_path = video_utils.cut_snippet(
                hook_source,
                os.path.join(work_dir, f"{prefix}_hook_src.mp4"),
                _hook_duration(),
                volume=HOOK_AUDIO_VOLUME,
            )
            hook_framed = video_utils.fit_into_frame(
                snippet_path,
                os.path.join(work_dir, f"{prefix}_hook.mp4"),
                overlay_utils.VIDEO_AREA,
            )
            hook_overlay = overlay_utils.render_frame_overlay(
                os.path.join(work_dir, f"{prefix}_overlay_hook.png"),
                title=title,
            )
            add_producer("producer_hook", hook_framed, hook_overlay)
        except Exception as exc:
            print(f"  [Intro] hook parcha qo'shilmadi: {exc}")

    for idx, clip in enumerate(clips):
        source_path = os.path.abspath(clip["trimmed_video_path"])

        # 1. Videoni kadrga joylash (blur fon + markazdagi video).
        framed_path = os.path.join(work_dir, f"{prefix}_framed_{idx}.mp4")
        video_path = video_utils.fit_into_frame(
            source_path, framed_path, overlay_utils.VIDEO_AREA
        )

        # 2. Barcha yozuvlar bitta overlay PNG sifatida (soya, emoji, autofit).
        #    Watermark videoning haqiqiy maydonining pastki o'rtasida turadi.
        song_text = f"Song:{_safe_text(clip.get('song'), 'Original Sound')}"
        cc_name = _safe_text(clip.get("cc"), "@editor")
        if not cc_name.startswith("@"):
            cc_name = f"@{cc_name}"
        overlay_png = os.path.join(work_dir, f"{prefix}_overlay_{idx}.png")
        overlay_utils.render_frame_overlay(
            overlay_png,
            title=title,
            ranks=_visible_ranks(clips, idx),
            song_text=song_text,
            cc_text=f"CC:{cc_name}",
            watermark_text=WATERMARK_TEXT,
            video_rect=video_utils.video_rect_in_frame(source_path, overlay_utils.VIDEO_AREA),
        )

        add_producer(f"producer_clip_{idx}", video_path, overlay_png)

    playlist = ET.SubElement(root, "playlist", id="playlist0")
    ET.SubElement(playlist, "property", name="shotcut:video").text = "1"
    ET.SubElement(playlist, "property", name="shotcut:name").text = "V1"

    for p_info in producers_info:
        ET.SubElement(
            playlist,
            "entry",
            {
                "producer": p_info["id"],
                "in": "00:00:00.000",
                "out": p_info["out_time"],
            },
        )

    tractor = ET.SubElement(root, "tractor", id="tractor0", title="Shotcut version 26.8.1")
    multitrack = ET.SubElement(tractor, "multitrack")
    ET.SubElement(multitrack, "track", producer="playlist0")

    tree = ET.ElementTree(root)
    tree.write(output_mlt_path, encoding="utf-8", xml_declaration=True)
    return output_mlt_path


def render_mlt_to_video(mlt_path: str, output_mp4_path: str) -> str:
    melt_exe = os.path.abspath(config.MELT_EXE)
    if not os.path.exists(melt_exe):
        raise FileNotFoundError(f"Melt render dasturi topilmadi: {melt_exe}")

    mlt_path = os.path.abspath(mlt_path)
    output_mp4_path = os.path.abspath(output_mp4_path)

    cmd = [
        melt_exe,
        mlt_path,
        "-consumer",
        f"avformat:{output_mp4_path}",
        "vcodec=libx264",
        "acodec=aac",
        "crf=18",
        "preset=fast",
        # Barcha pleyerlar ochishi uchun standart piksel formati va faststart.
        "pix_fmt=yuv420p",
        "movflags=+faststart",
        "realtime=-1",
        "progress=1",
    ]

    print("  [Render] melt buyrug'i ishga tushmoqda...")
    start_time = time.time()

    process = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    log_lines = []
    for line in process.stdout:
        line = line.strip()
        if line:
            log_lines.append(line)

    process.wait()
    elapsed = time.time() - start_time

    if process.returncode != 0:
        tail = "\n".join(log_lines[-20:])
        raise RuntimeError(f"melt render xatosi (kod {process.returncode}):\n{tail}")

    if not os.path.exists(output_mp4_path):
        raise RuntimeError(f"Render muvaffaqiyatli tugadi, lekin fayl topilmadi: {output_mp4_path}")

    # melt ba'zida "OK" qaytarib, ochilmaydigan/bo'sh MP4 yozadi.
    # Shu holatni jimgina o'tkazib yubormaslik uchun faylni tekshiramiz.
    tail = "\n".join(log_lines[-20:])
    size_bytes = os.path.getsize(output_mp4_path)
    if size_bytes < 100 * 1024:
        raise RuntimeError(
            f"Render fayli juda kichik ({size_bytes} bayt) — video buzilgan:\n{tail}"
        )
    try:
        duration = video_utils.get_duration_seconds(output_mp4_path)
    except Exception as e:
        raise RuntimeError(f"Render fayli o'qilmadi ({e}):\n{tail}") from e
    if duration < 1.0:
        raise RuntimeError(f"Render fayli davomiyligi juda qisqa ({duration:.2f}s):\n{tail}")

    print(f"  [Render] OK ({elapsed:.1f} soniyada, {duration:.1f}s video)")
    return output_mp4_path
