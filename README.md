# RankForge

Windows-only, Telegram -> TikTok ranking-shorts engine.

Turns TikTok clips posted in a Telegram group into **TOP 3 [SUBJECT]** shorts for
four ranking-only channels: **Football**, **Invincible**, **Blue Lock**, **JJK**.

```
Telegram (MTProto) -> TikTok (yt-dlp) -> download -> metadata -> classify -> dedup
-> exactly 3 clips -> user trim/effects/placement -> render -> Gemini comments
(JJK / Invincible only, temporarily disabled) -> one song -> CC -> outro -> final
MP4 -> validation
```

Stack: Python, Telethon MTProto user session, yt-dlp, FFmpeg, SQLite, JSON
channel configs, `.env`, `run_bot.bat`. No web/mobile app, no Bot API.

## Requirements

- Windows 10/11
- Python 3.9+
- FFmpeg (+ ffprobe) on `PATH`
- A Telegram **user** account (api_id / api_hash from https://my.telegram.org)

## Setup

1. `python -m venv .venv` then `.venv\Scripts\activate` (or just run `run_bot.bat`,
   it creates the venv and installs requirements).
2. Copy `.env.example` to `.env` and fill in:
   - `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, `TELEGRAM_TARGET_GROUP`
   - `GEMINI_API_KEY` .. `GEMINI_API_KEY_4` (any format accepted, no "AIza"
     requirement; used only for JJK / Invincible comment generation)
   - `CHANNEL=football|invincible|bluelock|jjk`
3. Drop the channel assets in `assets/<channel>/` (see `assets/README.md`) and
   songs into `assets/<channel>/songs/` or `assets/_shared/songs/`.
4. Run `run_bot.bat`.

The first Telegram login asks for your phone number + code (+ 2FA password) and
persists the session in `sessions/`.

## Pipeline (one batch = exactly 3 clips)

1. **Collect** - watch the target Telegram group (MTProto user session). Any
   TikTok short or normal URL is picked up (`COLLECT_SOURCES=1`).
2. **Download** - yt-dlp, bounded retries (max 3), failures preserved in SQLite.
3. **Dedup** - TikTok video ID / normalized URL / SHA-256 of the file.
4. **Classify** - hashtags -> title -> description -> strong metadata -> Gemini
   fallback -> manual picker. Never "unknown".
5. **User processing** - per clip: trim start/end, placement 1/2/3, speed,
   mirror, zoom/crop, grain, pitch, color, rotate. User settings are
   authoritative. Placements are exactly one each of #1/#2/#3; a duplicate is
   rejected for the offending clip only.
6. **Process clips** - FFmpeg trims + effects, one `mp4` per clip.
7. **Gemini comments** - ONLY for **JJK** / **Invincible**. Sequential, one clip
   at a time, analyzed on the **final processed clip**. Four keys rotate only on
   429/503/5xx/transient failures; 401/403 is reported clearly. Model comes from
   `GEMINI_MODEL` and is never silently replaced.
8. **Song** - ONE song for the whole batch. The operator is ALWAYS asked for the
   song (by file name, or pick from the list); it is never auto-resolved from
   TikTok metadata. Enter `c` to keep each TikTok video's own sound. The file
   must exist in `assets/<channel>/songs` or `assets/_shared/songs`, otherwise
   rejected immediately. Never silently substituted. No AudD / fingerprinting /
   internet song search.
9. **Render** - the ranking sequence starts at t=0 (no intro-video window, no
   CTA video). The ding + "ranking the best ... edits" mp3 play over the start
   of clip #3, with clip #3's own audio silent while they play and ramping
   smoothly back up to full volume when the mp3 ends. Then one continuous song
   across #3 -> #2 -> #1, a single fade over the final 0.5s, and the
   "subscribe for more" outro audio over the very end (ranking audio ducked to
   0.3 while it plays). Each processed clip is framed full-canvas like the
   reference template (the video itself, blurred + darkened, fills the whole
   frame; the sharp graded video sits in the `pip` box). Layer order is fixed:
   background/template -> full-canvas clips (#3 -> #2 -> #1) -> header ->
   progressive ranking list -> comments -> watermark -> footer. All
   layout/timing comes from the channel JSON.
10. **Validate** - ffprobe checks duration, resolution, streams.

## Channel configs

`channels/<channel>.json` holds all layout (PIP box, overlay positions), timing
(intro/reveal/transition/song-fade/outro) and asset paths. Layout is never
hardcoded in code. See `channels/README.md` for the schema.

## Layout

```
rankforge/            source package
channels/             per-channel JSON configs (the core template is shared)
assets/<channel>/     header, intro, ding, cta, watermark, fonts, songs
assets/_shared/       shared songs, emoji, comment_box, backgrounds, fonts
data/                 SQLite database (rankforge.db)
downloads/            downloaded TikTok files
output/               processed clips, overlays, master + final MP4s
logs/                 rotating logs (secrets redacted)
sessions/             Telethon MTProto session files
```

## Rules of note

- Secrets are registered with the logger redactor; they never appear in logs.
- `TELEGRAM_BOT_TOKEN` is reserved and unused - RankForge uses the MTProto user
  session only.
- Emoji are rendered from the iOS-style PNG mapping in
  `assets/_shared/emoji/mapping.json`. Missing emoji fall back to a
  legally-reusable open-source asset dropped in
  `assets/_shared/emoji/_open_source/`. Unofficial copyrighted Apple assets are
  never added.
