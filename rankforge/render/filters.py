"""FFmpeg filter graph construction for clip processing and master assembly.

Filter strings are built here and executed by ``pipeline.py``. All layout values
(the PIP box, overlay positions, timings) come from the channel config JSON;
nothing is hardcoded in code.

Each processed clip is framed FULL-CANVAS (1080x1920) like the reference
template: the video itself, heavily blurred and darkened, fills the whole frame
as the background; the sharp color-graded video sits in the PIP area (the
video box), scaled to full PIP width and cropped to the PIP height when taller,
centered.

Master video layer order (fixed, bottom -> top):
    Background -> full-canvas clips (#3 -> #2 -> #1) -> Header ->
    Progressive Ranking List (reveal states) -> Comments -> Watermark ->
    Footer (per segment).

The ranking sequence starts at t=0; the intro is AUDIO-only (see audio rules).
There is NO CTA video (the reference template has none).

Master audio rules:
- ONE continuous background song across the whole ranking sequence
  (song mode only).
- ONE fade-out: the final ``song_fade_ms`` of the ranking (100% -> 0%).
- A single ding plays EXACTLY ONCE at t=0 (the intro ding), at a lower volume.
- The ding + the "ranking the best ... edits" mp3 (``intro_audio``) play from
  t=0 over the very beginning of clip #3. In clip-audio mode, clip #3's own
  audio is SILENT while they play; once the mp3 ends (``intro_end``) it ramps
  smoothly back up to full volume over ``intro_duck_ramp_ms``.
- The "subscribe for more" outro audio (when present) plays over the very end
  of the ranking; the ranking audio (song or the last clip) is ducked to
  ``outro_duck_volume`` (0.3) while it plays, exactly like the reference.
- Master audio is 48 kHz stereo AAC.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..user_processing import ClipSettings
from .timing import Timeline, Segment

FPS = 60

# Reference template constants (see Examples/template_code/video_utils.py).
BACKGROUND_BLUR_SIGMA = 45
BACKGROUND_BRIGHTNESS = -0.05
COLOR_SATURATION = 1.18
COLOR_CONTRAST = 1.06
COLOR_BRIGHTNESS = 0.01
COLOR_GAMMA = 0.98
COLOR_SHARPEN = 0.6
CLIP_AUDIO_FADE_OUT = 0.40
OUTRO_SOURCE_DUCK = 0.3


def atempo_chain(factor: float) -> str:
    """Return a chain of atempo filters for an arbitrary speed factor."""
    chain: list[str] = []
    while factor > 2.0:
        chain.append("atempo=2.0")
        factor /= 2.0
    while factor < 0.5:
        chain.append("atempo=0.5")
        factor /= 0.5
    chain.append(f"atempo={factor:.6f}")
    return ",".join(chain)


def build_clip_video_filters(cs: ClipSettings, pip_w: int, pip_h: int,
                             canvas_w: int = 1080, canvas_h: int = 1920,
                             pip_x: int = 0, pip_y: int = 470,
                             fps: int = FPS) -> str:
    """Framing filter for ONE processed clip: full-canvas blur background.

    Mirrors the reference template's ``fit_into_frame``:
    - the (effect-processed) video is split; one copy fills the whole canvas,
      blurred and slightly darkened, as the background;
    - the other copy is scaled to full PIP width, cropped to the PIP height
      when taller, color-graded (saturation/contrast/brightness/gamma) and
      sharpened, and centered in the PIP area.

    Output: a raw filter chain (no trailing output label) ending with the
    overlay; the caller wraps it as ``[0:v]{chain}[vout]``. Size: canvas_w x canvas_h.
    """
    chains: list[str] = []
    chains.append(f"trim=start={cs.trim_start:.3f}:end={cs.trim_end:.3f},setpts=PTS-STARTPTS")
    if cs.speed != 1.0:
        chains.append(f"setpts={1.0 / cs.speed:.4f}*PTS")
    if cs.mirror:
        chains.append("hflip")
    if cs.rotate == 90:
        chains.append("transpose=1")
    elif cs.rotate == 270:
        chains.append("transpose=2")
    elif cs.rotate == 180:
        chains.append("vflip,hflip")
    if cs.color_correction:
        chains.append(f"eq={cs.color_correction}")
    if cs.grain > 0:
        chains.append(f"noise=alls={cs.grain:.2f}:allf=t")
    if cs.crop:
        x1, y1, x2, y2 = (float(v) for v in cs.crop.split(":"))
        width, height = x2 - x1, y2 - y1
        chains.append(
            f"crop=iw*{width:.4f}:ih*{height:.4f}:iw*{x1:.4f}:ih*{y1:.4f}"
        )
    if cs.zoom > 1.0:
        chains.append(
            f"scale=trunc(iw*{cs.zoom:.4f}/2)*2:trunc(ih*{cs.zoom:.4f}/2)*2,"
            f"crop=iw/{cs.zoom:.4f}:ih/{cs.zoom:.4f}"
        )
    chains.append(f"fps={fps}")
    pre = ",".join(chains)

    grade = (
        f"eq=saturation={COLOR_SATURATION}:contrast={COLOR_CONTRAST}"
        f":brightness={COLOR_BRIGHTNESS}:gamma={COLOR_GAMMA},"
        f"unsharp=5:5:{COLOR_SHARPEN}:5:5:0.0,"
    )
    return (
        f"{pre},split=2[bg][fg];"
        f"[bg]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
        f"crop={canvas_w}:{canvas_h},gblur=sigma={BACKGROUND_BLUR_SIGMA},"
        f"eq=brightness={BACKGROUND_BRIGHTNESS},setsar=1[bgout];"
        f"[fg]scale={pip_w}:-2,crop=w={pip_w}:h='min(ih,{pip_h})',"
        f"{grade}setsar=1[fgout];"
        f"[bgout][fgout]overlay=x={pip_x}:y='{pip_y}+({pip_h}-h)/2':format=auto"
    )


def build_clip_audio_filters(cs: ClipSettings, sample_rate: int = 44100) -> str:
    chains: list[str] = []
    chains.append(
        f"atrim=start={cs.trim_start:.3f}:end={cs.trim_end:.3f},asetpts=PTS-STARTPTS"
    )
    if cs.speed != 1.0:
        chains.append(atempo_chain(cs.speed))
    if cs.pitch != 0.0:
        factor = 2.0 ** (cs.pitch / 12.0)
        chains.append(
            f"asetrate={sample_rate}*{factor:.6f},aresample={sample_rate},"
            f"atempo={1.0 / factor:.6f}"
        )
    chains.append("aresample=44100")
    return ",".join(chains)


# ---------------------------------------------------------------------------
# Master video pass
# ---------------------------------------------------------------------------


@dataclass
class MasterVideoInput:
    path: str
    flags: list[str] = field(default_factory=list)


@dataclass
class MasterVideoAssets:
    background: str
    clips: list[Segment]            # ordered #3, #2, #1
    header: str | None = None       # 4-line "Ranking the best ... Edits" PNG
    ranking: dict[int, str] = field(default_factory=dict)   # placement -> PNG
    footer: dict[int, str] = field(default_factory=dict)    # placement -> PNG
    watermark: str | None = None    # rendered branding text PNG
    comments: list[dict] = field(default_factory=list)  # {path, start, end}
    intro: str | None = None


def _cover(canvas_w: int, canvas_h: int) -> str:
    return (
        f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease,"
        f"pad={canvas_w}:{canvas_h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    )


def build_master_video_graph(cfg: dict, timeline: Timeline,
                             assets: MasterVideoAssets) -> tuple[list[MasterVideoInput], str]:
    """Return (inputs, filter_complex) for the master video pass.

    Layer order (fixed, bottom -> top):
    Background -> full-canvas clips (#3 -> #2 -> #1) -> Header ->
    Progressive Ranking List -> Comments -> Watermark -> Footer.
    No CTA video (the reference template has none).
    """
    timing = cfg["timing"]
    canvas_w = int(timing["canvas_w"])
    canvas_h = int(timing["canvas_h"])
    fps = int(timing.get("fps", FPS))
    transition_s = timing.get("transition_ms", 250) / 1000.0
    overlays = cfg["overlays"]
    total = timeline.total

    inputs: list[MasterVideoInput] = []
    lines: list[str] = []
    out_counter = 0

    def add_input(path: str, flags: list[str] | None = None) -> int:
        inputs.append(MasterVideoInput(path, flags or []))
        return len(inputs) - 1

    def next_label() -> str:
        nonlocal out_counter
        out_counter += 1
        return f"[v{out_counter}]"

    # 0. Background / template (loop for the whole master)
    bg_in = add_input(assets.background, ["-loop", "1", "-t", f"{total:.3f}"])
    lines.append(f"[{bg_in}:v]{_cover(canvas_w, canvas_h)}[bg]")
    current = "[bg]"

    # Full-canvas clips (#3 -> #2 -> #1). Each processed clip is already a
    # complete 1080x1920 frame (blur background + graded video), so the master
    # simply overlays them full-canvas at 0:0.
    for i, segment in enumerate(assets.clips):
        clip_in = add_input(segment.clip_path, ["-t", f"{segment.clip_duration:.3f}"])
        fade_out_st = max(0.0, segment.clip_duration - transition_s)
        lines.append(
            f"[{clip_in}:v]fps={fps},format=rgba,"
            f"fade=t=in:st=0:d={transition_s:.3f},"
            f"fade=t=out:st={fade_out_st:.3f}:d={transition_s:.3f},"
            # Shift the clip's frames to master time so the overlay enable
            # window (segment.start..segment.end) actually shows them.
            f"setpts=PTS-STARTPTS+{segment.start:.3f}/TB[clip{i}]"
        )
        label = next_label()
        lines.append(
            f"{current}[clip{i}]overlay=0:0:"
            f"enable='between(t,{segment.start:.3f},{segment.end:.3f})'{label}"
        )
        current = label

    # Header overlay 'Ranking the best / <THEME> / Edits / (wait...)'
    # Visible from the very start through the whole ranking sequence.
    if assets.header:
        header_in = add_input(assets.header, ["-loop", "1", "-t", f"{total:.3f}"])
        hpos = overlays.get("header", {})
        hx, hy = int(hpos.get("x", 0)), int(hpos.get("y", 35))
        lines.append(
            f"[{header_in}:v]format=rgba,"
            f"fade=t=in:st=0:d=0.2[header]"
        )
        label = next_label()
        lines.append(
            f"{current}[header]overlay=x={hx}:y={hy}:"
            f"enable='between(t,0,{timeline.ranking_end:.3f})'{label}"
        )
        current = label

    # Progressive ranking list: each reveal state (3 -> 2 -> 1) is one PNG.
    for placement in (3, 2, 1):
        state_path = assets.ranking.get(placement)
        if not state_path:
            continue
        start, end = timeline.ranking_state_windows().get(placement, (0.0, 0.0))
        if end <= start:
            continue
        state_in = add_input(state_path, ["-loop", "1", "-t", f"{total:.3f}"])
        rpos = overlays.get("ranking", {})
        rx, ry = int(rpos.get("x", 50)), int(rpos.get("y", 420))
        lines.append(
            f"[{state_in}:v]format=rgba,"
            f"fade=t=in:st={start:.3f}:d=0.15[rank{placement}]"
        )
        label = next_label()
        lines.append(
            f"{current}[rank{placement}]overlay=x={rx}:y={ry}:"
            f"enable='between(t,{start:.3f},{end:.3f})'{label}"
        )
        current = label

    # Comments (when enabled). Two comments must NEVER be fully visible at the
    # same time: when the next comment starts before the current one ends, the
    # current one fades out 100%->0% and the next one fades in 0%->100% across
    # the shared window (~0.5s max). Non-overlapping comments keep their own
    # plain fades.
    comments_sorted = sorted(
        (c for c in assets.comments
         if float(c.get("end", 0)) > float(c.get("start", 0))),
        key=lambda c: float(c.get("start", 0)),
    )
    for index, comment in enumerate(comments_sorted):
        start = max(0.0, float(comment["start"]))
        end = min(total, float(comment["end"]))
        if end <= start:
            continue
        comment_in = add_input(comment["path"], ["-loop", "1", "-t", f"{total:.3f}"])
        pos = overlays.get("comments", {})
        mx, my = int(pos.get("x", 0)), int(pos.get("y", 0))
        span = end - start
        prev_end = (max(0.0, float(comments_sorted[index - 1]["end"]))
                    if index > 0 else None)
        next_start = (min(total, float(comments_sorted[index + 1]["start"]))
                      if index + 1 < len(comments_sorted) else None)

        # Fade in: overlap with the previous comment -> ramp up across the
        # shared window so both are never fully visible together.
        if prev_end is not None and prev_end > start:
            fade_in = min(0.5, max(0.05, prev_end - start))
        else:
            fade_in = min(0.15, span)

        # Fade out: overlap with the next comment -> ramp down across the
        # shared window; otherwise a plain ~0.5s fade at the end.
        if next_start is not None and next_start < end:
            fade_out = min(0.5, max(0.05, end - next_start))
        else:
            fade_out = min(0.5, span)
        fade_out_st = max(start, end - fade_out)

        lines.append(
            f"[{comment_in}:v]format=rgba,fade=t=in:st={start:.3f}:d={fade_in:.3f},"
            f"fade=t=out:st={fade_out_st:.3f}:d={fade_out:.3f}[cmt{index}]"
        )
        label = next_label()
        lines.append(
            f"{current}[cmt{index}]overlay=x={mx}:y={my}:"
            f"enable='between(t,{start:.3f},{end:.3f})'{label}"
        )
        current = label

    # Watermark (persistent, under the PIP box)
    if assets.watermark:
        wm_in = add_input(assets.watermark, ["-loop", "1", "-t", f"{total:.3f}"])
        wpos = overlays.get("watermark", {})
        wx, wy = int(wpos.get("x", 0)), int(wpos.get("y", 1640))
        lines.append(f"[{wm_in}:v]format=rgba[wm]")
        label = next_label()
        lines.append(
            f"{current}[wm]overlay=x={wx}:y={wy}:enable='between(t,0,{total:.3f})'{label}"
        )
        current = label

    # Footer per segment (Song + CC). One PNG per placement, shown only while
    # that clip is on screen.
    for placement in (1, 2, 3):
        footer_path = assets.footer.get(placement)
        if not footer_path:
            continue
        segment = timeline.segment_for_placement(placement)
        if segment is None:
            continue
        footer_in = add_input(footer_path, ["-loop", "1", "-t", f"{total:.3f}"])
        fpos = overlays.get("footer", {})
        fx, fy = int(fpos.get("x", 40)), int(fpos.get("y", 1700))
        lines.append(
            f"[{footer_in}:v]format=rgba,"
            f"fade=t=in:st={segment.start:.3f}:d=0.15[footer{placement}]"
        )
        label = next_label()
        lines.append(
            f"{current}[footer{placement}]overlay=x={fx}:y={fy}:"
            f"enable='between(t,{segment.start:.3f},{segment.end:.3f})'{label}"
        )
        current = label

    lines.append(f"{current}format=yuv420p[vout]")
    return inputs, ";".join(lines)


# ---------------------------------------------------------------------------
# Master audio pass
# ---------------------------------------------------------------------------


@dataclass
class MasterAudioInput:
    path: str
    flags: list[str] = field(default_factory=list)


def build_master_audio_graph(cfg: dict, timeline: Timeline, song: str,
                             ding: str | None,
                             intro_audio: str | None,
                             outro_audio: str | None,
                             clip_audio: list[dict] | None = None) -> tuple[list[MasterAudioInput], str]:
    """Return (inputs, filter_complex) for the master audio track.

    Two mutually exclusive ranking-audio modes:
    - ``clip_audio`` provided (TikTok original sound): each processed clip keeps
      its own audio, back-to-back across the ranking sequence. No song fade.
      Clip #3's audio is SILENT while the ding + ranking mp3 play over its
      start (``intro_end``); once the mp3 ends it ramps smoothly back up to
      full volume over ``intro_duck_ramp_ms``.
    - otherwise: ONE continuous background song across the whole ranking
      sequence, faded out once over the final ``song_fade_ms``.

    In both modes there is exactly ONE ding, at t=0 (the intro ding), played at
    a lower volume (``ding_volume``). It is NOT split / NOT repeated on every
    reveal. Intro audio is mixed in when provided. When ``outro_audio`` (the
    "subscribe for more" mp3) is provided it plays over the very end of the
    ranking sequence and the ranking source (song or the last clip's audio) is
    ducked to ``outro_duck_volume`` (0.3) while it plays, exactly like the
    reference template. Output is 48kHz stereo.
    """
    timing = cfg["timing"]
    fade_s = timing.get("song_fade_ms", 500) / 1000.0
    outro_duck = float(timing.get("outro_duck_volume", OUTRO_SOURCE_DUCK))
    ranking_duration = max(0.0, timeline.ranking_end - timeline.ranking_start)
    song_delay_ms = int(round(timeline.ranking_start * 1000))

    inputs: list[MasterAudioInput] = []
    lines: list[str] = []

    def add_input(path: str, flags: list[str] | None = None) -> int:
        inputs.append(MasterAudioInput(path, flags or []))
        return len(inputs) - 1

    if clip_audio:
        # TikTok original sound: each clip's own audio, trimmed to its segment
        # and placed at its segment start. Segments are back-to-back so only
        # one clip is audible at a time; no fade is applied.
        #
        # Intro window: while the ding + ranking mp3 play over the start of
        # clip #3, its own audio is SILENT; once the mp3 ends (intro_end) it
        # ramps smoothly (no abrupt jump) back up to full volume.
        #
        # Outro window: the last clip's own audio is ducked to outro_duck
        # while the "subscribe for more" mp3 plays over the end.
        duck = float(timing.get("intro_duck_volume", 0.0))
        duck_ramp_s = max(0.05, timing.get("intro_duck_ramp_ms", 500) / 1000.0)
        clip_labels: list[str] = []
        for index, item in enumerate(clip_audio):
            clip_in = add_input(item["path"])
            delay_ms = int(round(item["start"] * 1000))
            chain = (
                f"[{clip_in}:a]atrim=0:{float(item['duration']):.3f},"
                f"asetpts=PTS-STARTPTS"
            )
            if (abs(item["start"] - timeline.ranking_start) < 1e-6
                    and timeline.intro_end > 0):
                ramp_end = timeline.intro_end + duck_ramp_s
                chain += (
                    f",volume=volume='if(lt(t,{timeline.intro_end:.3f}),{duck:.4f},"
                    f"if(lt(t,{ramp_end:.3f}),{duck:.4f}+{1.0 - duck:.4f}"
                    f"*(t-{timeline.intro_end:.3f})/{duck_ramp_s:.4f},1))':eval=frame"
                )
            # Outro duck: the clip that is playing at outro_start is ducked
            # to outro_duck from the outro's start (in this clip's own time).
            if (timeline.outro_end > timeline.outro_start
                    and item["start"] <= timeline.outro_start < item["start"] + float(item["duration"])):
                duck_start_local = timeline.outro_start - item["start"]
                chain += (
                    f",volume=volume='if(lt(t,{duck_start_local:.3f}),1,{outro_duck:.4f})':eval=frame"
                )
            chain += (
                f",aformat=sample_rates=48000:channel_layouts=stereo,"
                f"adelay={delay_ms}:all=1[clipa{index}]"
            )
            lines.append(chain)
            clip_labels.append(f"[clipa{index}]")
        lines.append(
            f"{''.join(clip_labels)}amix=inputs={len(clip_labels)}:normalize=0[clips]"
        )
    else:
        # Song: loop forever, trim to the ranking duration, start at
        # ranking_start (NOT at master 0), duck to outro_duck during the outro
        # window, and fade out once over the final song_fade_ms.
        song_in = add_input(song, ["-stream_loop", "-1"])
        song_chain = (
            f"[{song_in}:a]atrim=0:{ranking_duration:.3f},asetpts=PTS-STARTPTS"
        )
        if timeline.outro_end > timeline.outro_start:
            song_chain += (
                f",volume=volume='if(lt(t,{timeline.outro_start - timeline.ranking_start:.3f}),"
                f"1,{outro_duck:.4f})':eval=frame"
            )
        song_chain += (
            f",afade=t=out:st={max(0.0, ranking_duration - fade_s):.3f}:d={fade_s:.3f},"
            f"adelay={song_delay_ms}:all=1,"
            f"aformat=sample_rates=48000:channel_layouts=stereo[song]"
        )
        lines.append(song_chain)

    # Single ding at t=0 (the intro ding). The input is NOT looped and NOT
    # split: it must play exactly once. It plays at a lower volume so it
    # announces the intro without drowning out the ranking mp3.
    ding_labels: list[str] = []
    if ding:
        ding_in = add_input(ding)
        ding_delay_ms = int(round(timeline.ranking_start * 1000))
        ding_volume = float(timing.get("ding_volume", 0.6))
        lines.append(
            f"[{ding_in}:a]volume={ding_volume:.3f},"
            f"adelay={ding_delay_ms}:all=1,"
            f"aformat=sample_rates=48000:channel_layouts=stereo[ding0]"
        )
        ding_labels.append("[ding0]")

    # Intro audio
    if intro_audio:
        intro_in = add_input(intro_audio)
        lines.append(
            f"[{intro_in}:a]adelay=0:all=1,atrim=0:{timeline.intro_end:.3f},"
            f"aformat=sample_rates=48000:channel_layouts=stereo[introa]"
        )
    else:
        lines.append("anullsrc=channel_layout=stereo:sample_rate=48000[introa]")

    # Outro audio (subscribe for more), over the very end of the ranking.
    if outro_audio:
        outro_in = add_input(outro_audio)
        outro_delay_ms = int(round(timeline.outro_start * 1000))
        outro_dur = max(0.0, timeline.outro_end - timeline.outro_start)
        lines.append(
            f"[{outro_in}:a]atrim=0:{outro_dur:.3f},"
            f"adelay={outro_delay_ms}:all=1,"
            f"aformat=sample_rates=48000:channel_layouts=stereo[outroa]"
        )
    else:
        lines.append("anullsrc=channel_layout=stereo:sample_rate=48000[outroa]")

    ranking_source = "[clips]" if clip_audio else "[song]"
    mix_inputs = f"{ranking_source}[introa]" + "".join(ding_labels) + "[outroa]"
    lines.append(
        f"{mix_inputs}amix=inputs={2 + len(ding_labels) + 1}:normalize=0,"
        "alimiter=limit=0.95,"
        "aformat=sample_rates=48000:channel_layouts=stereo[aout]"
    )
    return inputs, ";".join(lines)