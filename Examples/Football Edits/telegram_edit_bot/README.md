# Telegram Ranking Edit Bot

## O'rnatish

```
pip install -r requirements.txt
```

`ffmpeg` va `ffprobe` kompyuteringizda PATH'da bo'lishi kerak (Shotcut o'zi bilan
kelgan `ffmpeg.exe`ni ham ishlatishingiz mumkin - PATH'ga qo'shing).

`.env.example` faylini `.env` deb nusxalab, o'z qiymatlaringizni yozing:
- Telegram API_ID/HASH (my.telegram.org)
- Groq API key (**eski, chatga yuborilgan keyni bekor qilib, yangisini oling!**)
- AudD token (**shu ham bekor qilinib, yangisi olinishi kerak**)
- `.mlt` shablon yo'li, Shotcut papkasi, emoji rasmlar papkasi

Ishga tushirish:
```
python main.py
```

## Xabar formati

Kanalga shu formatda tashlang:
```
https://vt.tiktok.com/xxxxxx 00:02 00:30
```

Yoki qisqa ko'rinish:
```
https://vt.tiktok.com/xxxxxx 00:12
```
Bu holda bot `00:00 -> 00:12` deb qabul qiladi.

## Video dizayni (yangi)

Barcha yozuvlar `overlay_utils.py` da Pillow bilan chiziladi (melt dynamictext
ishlatilmaydi), shuning uchun har bir matnda soya (shadow) bor, matn hech qachon
kesilmaydi va emoji rangli chiqadi.

Kadr (1080x1920):
- Tepada: `Ranking the best` (oq) / temp matni yoki logo (temp rangida) /
  `Edits` (oq) / `(wait for the last one)` (sariq) — hammasi markazda.
- `1.` `2.` `3.` raqamlari doim ko'rinadi (1 — sariq, 2 — ko'k, 3 — qizil),
  placement nomlari esa oq va emoji bilan yozilishi mumkin (masalan `Ronaldo 🇵🇹`).
- Trim qilingan video o'z maydonida (`overlay_utils.VIDEO_AREA`) markazda turadi:
  kenglik bo'yicha kadrga to'liq joylanadi, baland bo'lsa tepasi/pasti markazidan
  qirqiladi. Qolgan bo'sh joy qora emas — videoning o'zidan blur fon qo'yiladi.
- Pastda: `Song:<qo'shiq>` va `CC:@author` (ikkisi ham oq, soyasi bilan).
  Matn qisqa bo'lsa katta, uzun bo'lsa sig'ishi uchun avtomatik kichrayadi.
- `nevinranks` — watermark: har bir klipda videoning **haqiqiy** maydoni
  aniqlanadi (blur fon hisobga olinmaydi) va watermark shu maydonning pastki
  o'rtasiga qo'yiladi.

Intro hook (video boshi):
- 1-o'rin (bo'lmasa 2-o'rin) klipining o'rtasidan qisqa parcha kesib olinadi va
  video boshiga qo'yiladi. Parcha uzunligi = boshidagi audiolarning eng uzuni.
- Parcha payti faqat tepadagi sarlavha ko'rinadi; `1. 2. 3.`, `Song`, `CC` va
  watermark parcha tugagandan keyin, birinchi trim qilingan klipdan chiqadi.
- Parcha ovozi pasaytiriladi (`mlt_builder.HOOK_AUDIO_VOLUME`, default 0.18) —
  ding va sarlavha audiosi ustidan yaxshi eshitilsin.

Audio (`Assets` papkasi):
- `ranking the best football edits.mp3` + `ding-sound-effect_2.mp3` — video
  boshlanishida (intro hook payti) birga yangraydi.
- `subscribe for more.mp3` — video tugashiga o'z uzunligi qolganda yangraydi.

Sozlash kerak bo'lsa qayerga qarash kerak:
- Matn joyi/o'lchami/rangi: `overlay_utils.py` (`TITLE_TOP`, `RANK_ROWS_Y`,
  `SONG_BOX`, `CC_BOX`, `WATERMARK_SIZE`, `RANK_NUMBER_COLOURS`).
- Video maydoni (tepa/past bo'sh joy): `overlay_utils.VIDEO_AREA`.
- Blur kuchi: `video_utils.BACKGROUND_BLUR_SIGMA`.
- Klip oxiridagi ovoz fade-out (chiq etib ochib qolmasligi uchun, 100% dan 0% ga):
  `video_utils.CLIP_AUDIO_FADE_OUT` (default 0.40 sekund).
- Delay (ovoz-tasvir siljishi) oldini olish: har bir klip `video_utils.FRAME_RATE`
  (60 fps), `AUDIO_RATE` (48000) formatiga keltiriladi va ovoz uzunligi video
  uzunligiga aynan tenglashtiriladi.
- Color correction kuchi: `video_utils.COLOR_SATURATION`, `COLOR_CONTRAST`,
  `COLOR_BRIGHTNESS`, `COLOR_GAMMA`, `COLOR_SHARPEN`.
- Boshidagi qirqilgan parcha uzunligi: `mlt_builder.HOOK_MAX_SECONDS` (default **1.20**
  sekund) — faqat shu raqamni o'zgartirsangiz bo'ladi. Parcha ovozi:
  `mlt_builder.HOOK_AUDIO_VOLUME` (default 0.18).
- `1.` bilan nom orasidagi masofa: `overlay_utils.RANK_NUMBER_GAP` (default 14 px).
- Oxirida "subscribe for more" yangraganda videoning o'z ovozi qanchaga tushishi:
  `video_utils.OUTRO_SOURCE_DUCK` (default 0.3).
- Audio balandligi: `video_utils.add_intro_outro_audio(... intro_volume, outro_volume)`.

Telegramsiz tekshirish (test videosi generatsiya qiladi):
```
python test_render.py
```

## Shablon (temp) tanlash

Bot ishga tushganda CMD oynada temp menyusi chiqadi (default `football`, qizil):
```
==============================================
          TEMP (shablon) tanlang
==============================================
  1. football  [text: Football | red]
  2. Add new temp
----------------------------------------------
```
Yangi temp qo'shishda:
1. Temp nomi so'raladi (menyuda shu nom chiqadi).
2. Ko'rinish turi: `1. Text` yoki `2. PNG`.
   - Text: `Type your edits` matni so'raladi (Ranking the best ___ Edits).
   - PNG: bot `logos` papkasidagi PNG fayllarni raqamlab chiqaradi, raqam tanlaysiz.
     PNG'larni oldindan `telegram_edit_bot\logos` papkasiga tashlab qo'ying
     (bg olib tashlangan, ortiqcha bo'sh joysiz PNG bo'lsin).
3. `Add theme` — rang inglizcha (red, blue, gray, purple...) yoki hex `#RRGGBB`.
   Rang faqat sarlavhaning o'rtadagi so'ziga qo'llanadi; qolgan yozuvlar oq.

Sarlavha bloki doim markazda (gorizontal) turadi.
Shablonlar `templates.json` ga saqlanadi. Istalgan payt o'zgartirish uchun CMD oynaga
`temp` deb yozing — menyu qayta chiqadi.

## Musiqa aniqlash tartibi

1. Avval TikTok description/title ichidan `song:`, `sound:`, `audio:` qidiradi.
2. Topilmasa AudD API bilan aniqlashga urinadi.
3. Topilgan bo'lsa ham CMD oynada sizdan tasdiq so'raladi: bo'sh Enter = taklifni
   qabul qilish, o'zingiz yozsangiz = sizniki qo'yiladi.

## Har bir klip uchun effektlar (YouTube detect'dan qochish)

Placement nomidan keyin CMD oynada savollar chiqadi:
1. **Speed**: istalgan qiymat yoziladi (masalan 0.5, 0.95, 1.3), bo'sh Enter = 1.0.
   Audio ham mos o'zgaradi. Oraliq: 0.25 – 4.0.
2. **Mirror**: y = video gorizontal aylantiriladi.
3. **Zoom**: y = kadr 4% ichkariga kesiladi (fingerprint o'zgaradi).
4. **Grain**: y = ozgina donadorlik (noise) qo'shiladi.
5. **Pitch**: 2 = +1 semitone, 3 = -1 semitone (tezlik o'zgarmaydi).
6. **Rotate**: y = video 2° buriladi (qora burchaklar avtomatik kesiladi).

Bo'sh Enter = o'zgarishsiz qoladi.

## Final videoda

1. 2. 3. raqamlar doim ko'rinadi (1 — sariq, 2 — ko'k, 3 — qizil), placement nomi
oq rangda o'z trim segmenti boshlanganda paydo bo'ladi va oxirigacha turadi.
Barcha yozuvlarda soya bor. Tepadagi sarlavha esa doim o'zgarmas turadi.

## Hozircha ma'lum bo'lgan cheklovlar / tekshirish kerak bo'lgan joylar

1. **Rank tartibi** - hozir birinchi yuborilgan clip = 3-o'rin, oxirgisi = 1-o'rin
   deb qabul qilingan (`main_bot.py` -> `finalize_batch`). Agar teskarisi kerak
   bo'lsa, ayting - bir qatorni o'zgartirish yetarli.

4. **Emoji fayl nomlari** - `EMOJI_FOLDER` ichidagi PNG fayllar unicode kod
   nuqtasi bilan nomlangan bo'lishi kerak (masalan `1f525.png` = 🔥).
   Boshqacha nomlangan bo'lsa, `emoji_utils.py` ichidagi
   `EMOJI_NAME_OVERRIDES` lug'atiga qo'shing.

5. Bu kod **hali sinovdan o'tkazilmagan** (men bu yerda Telegram/tarmoqqa
   ulana olmayman). Birinchi marta ishga tushirganingizda xatolar chiqishi
   tabiiy - xato matnini menga (yoki Claude Code'da) tashlang, birga tuzatamiz.
