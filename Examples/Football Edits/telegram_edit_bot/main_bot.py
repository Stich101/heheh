"""
Asosiy Telegram Bot.
Xabarlarni tinglaydi, 3 ta clip yig'ilganda avtomatik ravishda:
 1. Videolarni yuklaydi va kesadi
 2. AI va Musiqa servislaridan ma'lumot oladi
 3. Shotcut XML shablonini yangilab, melt.exe orqali MP4 render qiladi
 4. Barcha bosqichlarni log/bot.log fayliga yozadi
 5. Yakunlangach vaqtinchalik kliplarni tozalaydi
"""
import os
import re
import time
import shutil
import asyncio
import logging
import traceback
from datetime import datetime
from telethon import TelegramClient, events
from telethon.tl.functions.messages import ImportChatInviteRequest, CheckChatInviteRequest
from telethon.tl.types import ChatInviteAlready

import config
import state
import video_utils
import groq_helper
import audd_utils
import emoji_utils
import mlt_builder
import console
import templates_store

# --- LOGGING SOZLAMALARI ---
log_file_path = os.path.join(config.LOGS_FOLDER, "bot.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(log_file_path, encoding="utf-8"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("TikTokBot")

TIKTOK_URL_REGEX = re.compile(r"(https?://(?:[A-Za-z0-9-]+\.)?tiktok\.com/\S+)")
TIMESTAMP_REGEX = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")

# Kelgan linklar navbati: siz ketma-ket tashlayverasiz, bot bittalab ishlaydi.
clip_queue: asyncio.Queue = asyncio.Queue()

# Ikki marta ishlanishning oldini olish: ko'rilgan xabar IDlari va yaqinda
# qabul qilingan (url, start, end) kombinatsiyalari.
_seen_message_ids: set[int] = set()
_recent_jobs: dict[tuple[str, str, str], float] = {}
DUPLICATE_WINDOW_SECONDS = 600


def cleanup_temp_files():
    """Render tugagach vaqtinchalik fayllar va Downloads papkasini tozalaydi."""
    logger.info("🧹 Vaqtinchalik fayllar tozalanmoqda...")

    # Downloads papkasi ichidagilarni o'chirish
    if os.path.exists(config.DOWNLOAD_FOLDER):
        for item in os.listdir(config.DOWNLOAD_FOLDER):
            item_path = os.path.join(config.DOWNLOAD_FOLDER, item)
            try:
                if os.path.isfile(item_path):
                    os.remove(item_path)
                elif os.path.isdir(item_path):
                    shutil.rmtree(item_path)
            except Exception as e:
                logger.warning(f"⚠️ Tozalashda xatolik ({item}): {e}")

    # Temp papkasidagi vaqtinchalik .mlt fayllarni o'chirish
    if os.path.exists(config.TEMP_FOLDER):
        for item in os.listdir(config.TEMP_FOLDER):
            item_path = os.path.join(config.TEMP_FOLDER, item)
            try:
                if os.path.isfile(item_path):
                    os.remove(item_path)
            except Exception as e:
                logger.warning(f"⚠️ Temp tozalashda xatolik ({item}): {e}")

    logger.info("🧹 Tozalash yakunlandi!")


def parse_clip_message(text: str) -> tuple[str, str, str] | None:
    url_match = TIKTOK_URL_REGEX.search(text or "")
    if not url_match:
        return None

    timestamps = TIMESTAMP_REGEX.findall(text or "")
    if len(timestamps) >= 2:
        return url_match.group(1), timestamps[0], timestamps[1]
    if len(timestamps) == 1:
        return url_match.group(1), "00:00", timestamps[0]
    return None


def process_single_clip(tiktok_url: str, start_ts: str, end_ts: str, clip_index: int) -> dict | None:
    """Bitta klipni to'liq qayta ishlash va har bir bosqich loglarini yozish."""
    logger.info(f"--- Klip #{clip_index} ishlov berilmoqda: {tiktok_url} [{start_ts} -> {end_ts}] ---")

    clip_dir = os.path.join(config.DOWNLOAD_FOLDER, f"clip_{clip_index}")
    os.makedirs(clip_dir, exist_ok=True)

    # 1. Metadata yuklash
    try:
        info = video_utils.extract_info(tiktok_url)
        caption = info.get("description") or info.get("title") or ""
        title = info.get("title") or ""
        metadata_text = "\n".join(part for part in [caption, title] if part)
        uploader = info.get("uploader") or info.get("uploader_id") or "unknown"
        if not uploader.startswith("@"):
            uploader = f"@{uploader}"
        views = info.get("view_count") or info.get("play_count") or info.get("like_count") or 0
        logger.info("[Metadata] OK")
    except Exception as e:
        logger.error(f"[Metadata] FAIL: {e}")
        return None

    # 2. To'liq videoni yuklab olish
    raw_path_no_ext = os.path.join(clip_dir, "raw")
    try:
        full_video_path = video_utils.download_raw(tiktok_url, raw_path_no_ext)
        logger.info("[Download] OK")
    except Exception as e:
        logger.error(f"[Download] FAIL: {e}")
        return None

    # 3. Trim (Kesish)
    try:
        start_sec = video_utils.parse_timestamp(start_ts)
        end_sec = video_utils.parse_timestamp(end_ts)
        trimmed_path = os.path.join(clip_dir, "trimmed.mp4")
        video_utils.trim_video(full_video_path, trimmed_path, start_sec, end_sec)
        logger.info("[Trim] OK")
    except Exception as e:
        logger.error(f"[Trim] FAIL: {e}")
        return None

    # 4. Musiqa aniqlash
    try:
        song = audd_utils.resolve_track_or_ask(trimmed_path, tiktok_url, caption, title)
        logger.info("[Song] OK")
    except Exception as e:
        logger.warning(f"[Song] FAIL: {e}. Default ishlatiladi.")
        song = "Original Sound"

    # 5. Placement nomi (Groq taklifi cmd oynadan so'raladi)
    try:
        suggested_name = groq_helper.extract_rank_name(caption, uploader, metadata_text)
        logger.info(f"[Groq Rank] OK: {suggested_name}")
    except groq_helper.GroqConnectionError as e:
        logger.warning(f"[Groq Rank] network issue, fallback ishlatilmoqda: {e}")
        suggested_name = uploader.lstrip("@")
    except Exception as e:
        logger.warning(f"[Groq Rank] FAIL: {e}")
        suggested_name = uploader.lstrip("@")

    placement_prompt = (
        f"\n[{clip_index}. Placement]\n"
        f"Groq taklifi: ({suggested_name})\n"
        "Placement nomini kiriting (emoji ham yozsa bo'ladi, masalan: Ronaldo \U0001F1F5\U0001F1F9).\n"
        "Groq taklifini qabul qilish uchun bo'sh qoldirib Enter bosing: "
    )
    typed_name = console.ask(placement_prompt)
    rank_name = emoji_utils.normalize_comment_spaces(
        emoji_utils.normalize_emoji_aliases(typed_name)
    ) if typed_name else suggested_name

    # 6. Speed (istalgan qiymat, YouTube detect qilmasligi uchun)
    speed_prompt = (
        f"\n[{clip_index}. Speed]\n"
        "Speed qiymatini kiriting (masalan: 0.5, 0.95, 1.3, 1.5).\n"
        "Bo'sh Enter = 1.0 (normal): "
    )
    speed = 1.0
    while True:
        speed_answer = console.ask(speed_prompt).lower().replace("x", "").replace(",", ".")
        if not speed_answer:
            break
        try:
            value = float(speed_answer)
            if 0.25 <= value <= 4.0:
                speed = value
                break
            print("⚠️ Speed 0.25 dan 4.0 gacha bo'lsin.")
        except ValueError:
            print("⚠️ Raqam kiriting (masalan 0.95 yoki 1.3).")

    # 7. Mirror
    mirror_answer = console.ask(
        f"\n[{clip_index}. Mirror]\nVideoni mirror qilaymi? (y = ha, bo'sh Enter yoki n = yo'q): "
    )
    mirror = mirror_answer.lower() in ("y", "yes", "ha", "1")

    # 8. Zoom (kadr 4% ichkariga kesiladi - fingerprint o'zgaradi)
    zoom_answer = console.ask(
        f"\n[{clip_index}. Zoom]\nOzgina zoom/crop qilaymi (4%)? (y = ha, bo'sh Enter = yo'q): "
    )
    zoom = zoom_answer.lower() in ("y", "yes", "ha", "1")

    # 9. Grain (donadorlik)
    grain_answer = console.ask(
        f"\n[{clip_index}. Grain]\nOzgina grain/noise qo'shaymi? (y = ha, bo'sh Enter = yo'q): "
    )
    grain = grain_answer.lower() in ("y", "yes", "ha", "1")

    # 10. Audio pitch (±1 semitone, tezlik o'zgarmaydi)
    pitch_prompt = (
        f"\n[{clip_index}. Pitch]\n"
        "1. Yo'q (o'zgarmaydi)\n"
        "2. Pitch up (+1 semitone)\n"
        "3. Pitch down (-1 semitone)\n"
        "Raqamni kiriting (bo'sh Enter = Yo'q): "
    )
    pitch_answer = console.ask(pitch_prompt)
    pitch = {"2": "up", "3": "down"}.get(pitch_answer)

    # 11. Rotate (2° burish, qora burchaklar avtomatik kesiladi)
    rotate_answer = console.ask(
        f"\n[{clip_index}. Rotate]\n2° burish qilaymi? (y = ha, bo'sh Enter = yo'q): "
    )
    rotate = rotate_answer.lower() in ("y", "yes", "ha", "1")

    final_clip_path = trimmed_path
    if abs(speed - 1.0) > 1e-3 or mirror or zoom or grain or pitch or rotate:
        try:
            processed_path = os.path.join(clip_dir, "processed.mp4")
            video_utils.apply_effects(
                trimmed_path, processed_path,
                speed=speed, mirror=mirror,
                zoom=zoom, grain=grain, pitch=pitch, rotate=rotate,
            )
            final_clip_path = processed_path
            logger.info(
                f"[Effects] OK (speed={speed}, mirror={mirror}, "
                f"zoom={zoom}, grain={grain}, pitch={pitch}, rotate={rotate})"
            )
        except Exception as e:
            logger.error(f"[Effects] FAIL: {e}. Effektsiz davom etiladi.")

    return {
        "name": rank_name,
        "cc": uploader,
        "song": song,
        "views": views,
        "trimmed_video_path": final_clip_path,
        "source_url": tiktok_url,
    }


def finalize_batch(clips: list[dict]) -> str:
    """3 ta klip yig'ilgach render qilish (Countdown: 3 -> 2 -> 1)."""
    countdown = []
    for clip, rank in zip(clips, [3, 2, 1]):
        clip["rank"] = rank
        countdown.append(clip)

    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_mlt = os.path.join(config.TEMP_FOLDER, f"project_{timestamp_str}.mlt")
    output_mp4 = os.path.join(config.OUTPUT_FOLDER, f"final_video_{timestamp_str}.mp4")

    template = templates_store.get_current()
    logger.info(f"[MLT] Shablon tayyorlanmoqda... (temp: {template['name']})")
    mlt_builder.build_final_mlt(countdown, output_mlt, template=template)
    logger.info("[MLT] OK")

    logger.info("[Render] Render boshlanmoqda...")
    rendered_mp4 = os.path.join(config.TEMP_FOLDER, f"rendered_{timestamp_str}.mp4")
    mlt_builder.render_mlt_to_video(output_mlt, rendered_mp4)
    logger.info("[Render] OK")

    # Boshida sarlavha ovozi + ding, oxirida "subscribe for more" audiosi.
    intro_paths = [p for p in (config.INTRO_TITLE_AUDIO, config.INTRO_DING_AUDIO) if p]
    for label, path in (
        ("title", config.INTRO_TITLE_AUDIO),
        ("ding", config.INTRO_DING_AUDIO),
        ("subscribe", config.OUTRO_AUDIO),
    ):
        logger.info(f"[Audio] {label}: {path or 'TOPILMADI (Assets papkasini tekshiring)'}")
    if intro_paths or config.OUTRO_AUDIO:
        logger.info("[Audio] Intro/outro audiolar qo'shilmoqda...")
        video_utils.add_intro_outro_audio(
            rendered_mp4, output_mp4, intro_paths, config.OUTRO_AUDIO
        )
        logger.info("[Audio] OK")
    else:
        logger.warning("[Audio] Assets papkasida audio topilmadi — audio qo'shilmadi.")
        shutil.copyfile(rendered_mp4, output_mp4)

    return output_mp4


async def get_target_entity(client, target_link):
    try:
        return await client.get_entity(target_link)
    except Exception:
        pass
    if "t.me/+" in target_link or "joinchat" in target_link:
        invite_hash = target_link.split("+")[-1] if "+" in target_link else target_link.split("/")[-1]
        try:
            return (await client(ImportChatInviteRequest(invite_hash))).chats[0]
        except Exception:
            pass
        try:
            check = await client(CheckChatInviteRequest(invite_hash))
            if isinstance(check, ChatInviteAlready):
                return check.chat
        except Exception:
            pass
    dialogs = await client.get_dialogs()
    for d in dialogs:
        if d.is_group or d.is_channel:
            return d.entity
    raise ValueError("Nishon guruh/kanal topilmadi.")


def _is_duplicate(message_id: int | None, url: str, start_ts: str, end_ts: str) -> bool:
    if message_id is not None:
        if message_id in _seen_message_ids:
            return True
        _seen_message_ids.add(message_id)

    now = time.time()
    key = (url, start_ts, end_ts)
    last = _recent_jobs.get(key)
    _recent_jobs[key] = now
    # Eski yozuvlarni tozalab turamiz
    for k in [k for k, t in _recent_jobs.items() if now - t > DUPLICATE_WINDOW_SECONDS]:
        if k != key:
            _recent_jobs.pop(k, None)
    return last is not None and (now - last) < DUPLICATE_WINDOW_SECONDS


async def enqueue_message(text: str, message_id: int | None = None):
    parsed = parse_clip_message(text)
    if not parsed:
        return
    url, start_ts, end_ts = parsed

    if _is_duplicate(message_id, url, start_ts, end_ts):
        logger.info(f"⏭️ Takroriy xabar o'tkazib yuborildi: {url} [{start_ts} -> {end_ts}]")
        return

    await clip_queue.put((url, start_ts, end_ts))
    logger.info(f"📥 Navbatga qo'shildi ({clip_queue.qsize()} ta kutmoqda): {url} [{start_ts} -> {end_ts}]")


async def queue_worker():
    """Navbatdagi linklarni bittalab ishlaydi — siz kutib turishingiz shart emas."""
    loop = asyncio.get_running_loop()
    while True:
        url, start_ts, end_ts = await clip_queue.get()
        try:
            pending = state.load_pending()
            clip_index = len(pending) + 1

            clip_info = await loop.run_in_executor(
                None, process_single_clip, url, start_ts, end_ts, clip_index
            )

            if not clip_info:
                logger.error(f"❌ Klip #{clip_index} ni qayta ishlab bo'lmadi.")
                continue

            pending = state.add_clip(clip_info)
            logger.info(f"✅ Klip saqlandi ({len(pending)}/{config.CLIPS_PER_BATCH}).")

            if len(pending) >= config.CLIPS_PER_BATCH:
                logger.info("🎯 3 ta klip yig'ildi! Yakuniy render boshlanmoqda...")
                try:
                    final_path = await loop.run_in_executor(None, finalize_batch, pending)
                    logger.info(f"🎉 MUVAFFAQIYATLI YAKUNLANDI: {final_path}")
                except Exception as e:
                    logger.error(f"❌ Render qilishda xatolik: {e}")
                    logger.error(traceback.format_exc())
                finally:
                    state.clear_pending()
                    # Render tugagach, diskni avtomatik tozalash
                    await loop.run_in_executor(None, cleanup_temp_files)
        except Exception as e:
            logger.error(f"❌ Navbat ishchisida xatolik: {e}")
            logger.error(traceback.format_exc())
        finally:
            clip_queue.task_done()


def _handle_console_command(line: str):
    """Prompt kutilmayotgan paytda cmd oynaga yozilgan buyruqlar."""
    if line.lower() in ("temp", "type", "template"):
        templates_store.choose_template()
    elif line:
        print("ℹ️ Shablonni o'zgartirish uchun 'temp' deb yozing.")


async def main():
    print("=" * 50)
    print("   Ranking the best ... Edits — Generator Bot")
    print("=" * 50)

    console.start(idle_handler=_handle_console_command)
    templates_store.choose_template()

    client = TelegramClient("user_session", config.API_ID, config.API_HASH)
    logger.info("Telegram client ishga tushmoqda...")
    await client.start(
        phone=lambda: console.ask(
            "\n📱 Telegram akkauntingiz telefon raqamini kiriting (masalan +998901234567): "
        ),
        code_callback=lambda: console.ask(
            "\n🔑 Telegram'dan kelgan tasdiqlash kodini kiriting: "
        ),
        password=lambda: console.ask(
            "\n🔒 Ikki bosqichli (2FA) parolingizni kiriting: "
        ),
    )
    logger.info("✅ Telegram'ga muvaffaqiyatli ulandi!")

    try:
        entity = await get_target_entity(client, config.TARGET_GROUP)
        logger.info(f"🚀 Kuzatuvdagi chat/kanal: [{getattr(entity, 'title', 'Chat')}]")
    except Exception as e:
        logger.error(f"❌ Kuzatuv chatini topishda xatolik: {e}")
        return

    worker_task = asyncio.create_task(queue_worker())

    @client.on(events.NewMessage(chats=entity))
    async def handler(event):
        if event.message and event.message.text:
            await enqueue_message(event.message.text, message_id=event.message.id)

    logger.info("⏳ Xabarlar kutilmoqda... (linklarni ketma-ket tashlayverishingiz mumkin)")
    try:
        await client.run_until_disconnected()
    finally:
        worker_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 Dastur to'xtatildi.")
