# Channel config schema

Every channel (`football`, `invincible`, `bluelock`, `jjk`) uses the **same core
template** (pacing, timing, layout, ranking timing, transitions, outro timing,
render structure). Only the config values differ. Nothing layout-related is
hardcoded in `rankforge/`.

```jsonc
{
  "channel": "football",            // must match the file name
  "display_name": "Football",
  "ranking_prefix": "TOP 3",        // the ONLY ranking format
  "default_subject": "Football Goals",
  "assets": {
    "background": "backgrounds/background.png",  // required template
    "header": "header/header.png",
    "logo": "header/logo.png",
    "intro_audio": "intro/intro.mp3",   // optional "ranking the best ..." mp3
    "ding": "ding/ding.mp3",            // intro ding (plays once at t=0)
    "outro_audio": "cta/cta.mp3",       // optional "subscribe for more" mp3
    "watermark": "watermark/watermark.png",  // optional
    "font": "fonts/main.ttf"            // required for dynamic text
  },
  "timing": {
    "canvas_w": 1080, "canvas_h": 1920, "fps": 60,
    "clip_min_s": 4.0, "clip_max_s": 10.0,
    "rank_reveal_ms": 450,              // badge reveal delay after clip start
    "transition_ms": 250,               // clip fade in/out
    "song_fade_ms": 500,                // the single final fade (100% -> 0%)
    "intro_duck_volume": 0.0,           // clip-3 volume while intro mp3 plays
    "intro_duck_ramp_ms": 500,          // smooth rise back up to full AFTER the mp3
    "ding_volume": 0.6,                 // intro ding volume
    "outro_duck_volume": 0.3            // ranking audio while outro plays
  },
  "pip": { "x": 0, "y": 470, "w": 1080, "h": 1210 },  // source footage band
  "overlays": {
    "header":   { "x": 0, "y": 64, "w": 1080, "line_gap": 6,
      "lines": [
        { "text": "Ranking the best",  "size": 64, "color": "#FFFFFF" },
        { "text": "$SUBJECT",          "size": 92, "color": "#E3242B" },
        { "text": "Edits",             "size": 76, "color": "#FFFFFF" },
        { "text": "(wait for the last one)", "size": 48, "color": "#F5D20B" }
      ]},
    "ranking":  { "x": 44, "y": 500, "w": 1080,
      "row_height": 64, "row_gap": 6,
      "number_width": 90, "number_gap": 14, "number_size": 66, "name_size": 58,
      "colors": { "1": "#FFD93B", "2": "#2B9BFF", "3": "#FF3B3B" },
      "name_color": "#FFFFFF" },
    "footer":   { "x": 40, "y": 1652, "w": 1000,
      "song_size": 72, "song_color": "#FFFFFF", "song_prefix": "Song:",
      "cc_size": 62, "cc_color": "#FFFFFF", "cc_prefix": "CC:@",
      "line_gap": 14 },
    "watermark": { "x": 0, "y": 1560, "w": 1080, "h": 60,
      "text": "nevinranks", "size": 44, "color": "#FFFFFF" },
    "comments":  { "x": 60, "y": 1480, "w": 960, "h": 150 },
    "comment_box": "_shared/comment_box/comment_box.png",
    "comment_font_max": 58,   // comments start at 58px
    "comment_font_min": 30,   // never below 30px
    "comment_max_lines": 2    // max 2 lines, shrink until fit
  }
}
```

Notes:

- The ranking sequence ALWAYS starts at t=0. There is no intro-video window and
  NO CTA video (the reference template has none).
- The intro is an AUDIO window: the ding + "ranking the best ... edits" mp3
  (`assets/<channel>/intro/intro.mp3`) play from t=0 over the start of clip #3.
  Its real duration defines `intro_end` (capped at 4.0s and at clip #3's own
  length). While it plays, clip #3's own audio is SILENT (`intro_duck_volume`),
  then ramps smoothly back up to full volume over `intro_duck_ramp_ms` AFTER
  the mp3 ends. A single ding fires once at t=0 at `ding_volume`.
- The outro is an AUDIO window at the very end of the ranking sequence: the
  "subscribe for more" mp3 (`assets/<channel>/cta/cta.mp3`, key `outro_audio`)
  plays over the last `song_fade_ms` region and the ranking audio (the song, or
  the last clip's own sound) is ducked to `outro_duck_volume` (0.3) while it
  plays. The video ends exactly at `ranking_end`.
- `pip` defines where the sharp source footage is placed. The processed clip is
  FRAMED FULL-CANVAS like the reference template: the video itself (heavily
  blurred + darkened) fills the whole frame as the background, and the
  color-graded sharp video sits centered inside `pip` (scaled to full pip width,
  cropped to the pip height when taller).
- Overlay layer order is fixed in code: background/template -> full-canvas
  clips (#3 -> #2 -> #1) -> header -> progressive ranking list -> comments
  (when enabled) -> watermark -> footer.
- `comments` overlays are only rendered for `jjk` and `invincible`, and are
  currently TEMPORARILY disabled (toggle in `main.py`).
- Timings are milliseconds where the name ends in `_ms`, seconds otherwise.