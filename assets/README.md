# RankForge assets

Drop channel-specific assets into `assets/<channel>/` and shared assets into
`assets/_shared/`. Paths are referenced from `channels/<channel>.json` and are
resolved channel-first, then against `assets/_shared/`.

## Per channel: `assets/<channel>/`

| Folder      | Files (matched by `assets.*` in the JSON)              |
|-------------|--------------------------------------------------------|
| `header/`   | `header.png`, `logo.png`                               |
| `intro/`    | `intro.mp3` (optional "ranking the best ..." mp3)      |
| `ding/`     | `ding.mp3` (intro ding, optional)                      |
| `cta/`      | `cta.mp3` (optional outro "subscribe for more" mp3)    |
| `songs/`    | `.mp3/.m4a/.wav/.ogg/.aac/.flac` for the batch song    |
| `watermark/`| `watermark.png` (optional)                             |
| `fonts/`    | `main.ttf` (TrueType font for all dynamic text)        |
| `backgrounds/` | `background.png` (the template, required)           |

Each processed clip is framed FULL-CANVAS like the reference template: the
video itself (heavily blurred + darkened) fills the whole 1080x1920 frame as
the background, and the sharp color-graded video sits centered inside the `pip`
box from the channel JSON. There is no separate static background video and no
CTA video.

## Shared: `assets/_shared/`

| Folder         | Contents                                                       |
|----------------|----------------------------------------------------------------|
| `songs/`       | songs usable by every channel                                  |
| `comment_box/` | `comment_box.png` - the COMMENT_BOX for Gemini comments        |
| `emoji/`       | `mapping.json` + iOS-style PNGs; `_open_source/` for legal OSS |
| `fonts/`       | shared fonts (fallback for channel fonts)                      |
| `backgrounds/` | shared background images (fallback for channel backgrounds)    |

## Emoji mapping

`assets/_shared/emoji/mapping.json` maps a normalized unicode key (e.g. `1f62d`)
to a PNG path. Keys are codepoint-hex, joined by `-` for ZWJ sequences. When an
emoji is missing, the renderer searches every existing emoji PNG, then checks
`assets/_shared/emoji/_open_source/` and auto-updates the mapping. Drop
legally-reusable / open-source emoji PNGs (named by key, e.g. `1f62d.png`) into
`_open_source/`. Never add unofficial copyrighted Apple emoji assets.
