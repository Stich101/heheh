"""Master timeline computation for the ranking short.

Structure (seconds):
    [#3 clip] -> [#2 clip] -> [#1 clip]

- The ranking sequence ALWAYS starts at t=0; there is no intro-video window
  and no separate CTA video (the reference template has no CTA).
- Clip order is always #3, #2, #1.
- The intro is now an AUDIO window: the ding + "ranking the best ... edits"
  mp3 play from t=0 over the very beginning of clip #3. While they play, clip
  #3's own audio is SILENT; once the mp3 ends it ramps smoothly back up to
  full volume. The window ends at ``intro_end``.
- A single ding fires once at t=0 (the intro ding).
- The song is one continuous track across #3 -> #2 -> #1 (song mode only).
- There is exactly ONE song fade: the final ``song_fade_ms`` of the ranking
  sequence (100% -> 0%).
- The "subscribe for more" outro audio (when present) plays over the very end
  of the ranking sequence: ``outro_start`` is ``ranking_end`` minus the outro
  audio's own length, and while it plays the ranking audio is ducked to
  ``outro_duck_volume`` (0.3), exactly like the reference template.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Segment:
    placement: int
    clip_path: str
    creator: str
    start: float
    end: float
    reveal_time: float
    clip_duration: float

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass
class Timeline:
    intro_start: float = 0.0
    intro_end: float = 0.0
    ranking_start: float = 0.0
    ranking_end: float = 0.0
    outro_start: float = 0.0
    outro_end: float = 0.0
    song_fade_start: float = 0.0
    total: float = 0.0
    segments: list[Segment] = field(default_factory=list)

    def segment_for_placement(self, placement: int) -> Segment | None:
        for segment in self.segments:
            if segment.placement == placement:
                return segment
        return None

    def ordered_segments(self) -> list[Segment]:
        return sorted(self.segments, key=lambda s: s.placement, reverse=True)

    def ranking_state_windows(self) -> dict[int, tuple[float, float]]:
        """Master-time windows for each progressive ranking-list reveal state.

        The state revealed by ``placement`` is active from that placement's
        segment start until the next placement's segment starts; the #1 state
        runs to the end of the ranking sequence.
        """
        ordered = self.ordered_segments()  # #3 -> #2 -> #1
        windows: dict[int, tuple[float, float]] = {}
        for index, segment in enumerate(ordered):
            start = segment.start
            end = ordered[index + 1].start if index + 1 < len(ordered) else self.ranking_end
            windows[segment.placement] = (start, end)
        return windows


# The audio intro window (during which the ding + "ranking the best ..." mp3
# play over clip #3, and clip #3's own audio is ducked) is driven by the REAL
# ranking-audio length, never trusted from config alone — audio files vary per
# channel and per re-recording. Capped so one oversized file can't stall the
# video, and never longer than clip #3 itself.
INTRO_MAX_SECONDS = 4.0


def build_timeline(clips: list[dict], channel_config: dict,
                   has_intro: bool = True, intro_audio_duration: float | None = None,
                   outro_audio_duration: float | None = None) -> Timeline:
    """Build the master timeline from clip records.

    ``clips`` are dicts with keys: placement, processed_path (or clip_path),
    creator, clip_duration.

    ``intro_audio_duration``: real duration (seconds) of the channel's
    "ranking the best ... edits" mp3, if any. It defines the audio intro
    window ``intro_end`` (capped at ``INTRO_MAX_SECONDS`` and at clip #3's
    own length). ``has_intro`` is kept for backward compatibility but the
    ranking sequence always starts at t=0.

    ``outro_audio_duration``: real length (seconds) of the "subscribe for
    more" mp3, if any. It places the outro window at the very end of the
    ranking sequence. The video ends at ``ranking_end`` (no CTA video).
    """
    timing = channel_config["timing"]
    fade_s = timing.get("song_fade_ms", 500) / 1000.0
    rank_reveal_s = timing.get("rank_reveal_ms", 450) / 1000.0

    # No intro-video window: the ranking sequence starts at t=0.
    timeline = Timeline(intro_start=0.0, intro_end=0.0)

    ordered = sorted(clips, key=lambda c: int(c["placement"]), reverse=True)
    timeline.ranking_start = 0.0

    first_duration = float(ordered[0]["clip_duration"]) if ordered else 0.0
    if intro_audio_duration and intro_audio_duration > 0:
        timeline.intro_end = min(
            float(intro_audio_duration), INTRO_MAX_SECONDS, first_duration
        )

    cursor = 0.0
    for clip in ordered:
        duration = float(clip["clip_duration"])
        reveal = min(rank_reveal_s, duration)
        segment = Segment(
            placement=int(clip["placement"]),
            clip_path=clip["processed_path"] or clip.get("clip_path", ""),
            creator=clip.get("creator", ""),
            start=cursor,
            end=cursor + duration,
            reveal_time=cursor + reveal,
            clip_duration=duration,
        )
        timeline.segments.append(segment)
        cursor += duration

    timeline.ranking_end = cursor
    timeline.song_fade_start = max(timeline.ranking_start, timeline.ranking_end - fade_s)

    # Outro window: the "subscribe for more" audio over the end of the ranking.
    # No CTA video, so the master ends exactly at ranking_end.
    if outro_audio_duration and outro_audio_duration > 0:
        outro_s = min(float(outro_audio_duration), timeline.ranking_end)
        timeline.outro_start = max(timeline.ranking_start, timeline.ranking_end - outro_s)
    else:
        timeline.outro_start = timeline.ranking_end
    timeline.outro_end = timeline.ranking_end
    timeline.total = timeline.ranking_end
    return timeline
