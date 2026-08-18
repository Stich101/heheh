"""RankForge smoke tests (no network, no real assets required).

Run:  python -m tests.smoke_test
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PIL import Image

from rankforge.config import load_channel_config
from rankforge import urls as urlutil
from rankforge import classify
from rankforge import placement as placement_mod
from rankforge import emoji as emoji_mod
from rankforge import gemini
from rankforge.db import Database
from rankforge.render import timing as timing_mod
from rankforge.render import filters as filters_mod
from rankforge.render.overlays import (
    render_ranking_badge,
    render_cc,
    render_comment,
    render_title,
    render_header,
    render_ranking_list,
    render_footer,
    render_watermark,
)
from rankforge.tiktok import DownloadResult
from rankforge.creator import normalize_creator, cc_label

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name} {detail}")


def test_channel_configs() -> None:
    print("== channel configs ==")
    for channel in ("football", "invincible", "bluelock", "jjk"):
        cfg = load_channel_config(channel)
        check(f"{channel} loads", cfg["channel"] == channel)
        check(f"{channel} has pip", cfg["pip"]["w"] > 0 and cfg["pip"]["h"] > 0)
        check(f"{channel} pip = VIDEO_AREA (1080x1210)",
              cfg["pip"] == {"x": 0, "y": 470, "w": 1080, "h": 1210})
        check(f"{channel} cc prefix renders CC:@",
              cfg["overlays"]["footer"]["cc_prefix"] == "CC:@")
        check(f"{channel} outro audio key", cfg["assets"].get("outro_audio") is not None)
        check(f"{channel} has comment font caps",
              cfg["overlays"]["comment_font_max"] == 58
              and cfg["overlays"]["comment_font_min"] == 30
              and cfg["overlays"]["comment_max_lines"] == 2)


def test_urls() -> None:
    print("== urls ==")
    check("canonical id", urlutil.extract_video_id(
        "https://www.tiktok.com/@user/video/1234567890123456789") == "1234567890123456789")
    check("normalize canonical", urlutil.normalize_url(
        "https://www.tiktok.com/@user/video/1234567890123456789?is_from_webapp=1")
        == "https://www.tiktok.com/video/1234567890123456789")
    check("short link kept", urlutil.normalize_url(
        "https://vm.tiktok.com/AbC123/?x=1") == "https://vm.tiktok.com/AbC123")
    check("photo rejected", urlutil.normalize_url(
        "https://www.tiktok.com/@user/photo/1234567890123456789") is None)
    check("extract from text", urlutil.extract_tiktok_url(
        "check this https://www.tiktok.com/@u/video/9999999999999999999 bro")
        == "https://www.tiktok.com/@u/video/9999999999999999999")


def test_dedup_db() -> None:
    print("== dedup ==")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "t.db"
        db = Database(path)
        r1 = DownloadResult(
            video_id="111", normalized_url="https://www.tiktok.com/video/111",
            creator="a", title="t", description="d", hashtags=["x"],
            duration_seconds=5.0, local_path="", file_sha256="abc")
        from rankforge.dedup import check_dedup, register_source
        sid = register_source(db, r1)
        check("register returns id", sid > 0)
        r2 = DownloadResult(
            video_id="111", normalized_url="https://www.tiktok.com/video/111",
            creator="a", title="t", description="d", hashtags=["x"],
            duration_seconds=5.0, local_path="", file_sha256="zzz")
        hit = check_dedup(db, r2)
        check("video_id dup caught", hit.is_duplicate and hit.rule == "video_id")
        r3 = DownloadResult(
            video_id="222", normalized_url="https://www.tiktok.com/video/111",
            creator="a", title="t", description="d", hashtags=["x"],
            duration_seconds=5.0, local_path="", file_sha256="zzz")
        hit3 = check_dedup(db, r3)
        check("url dup caught", hit3.is_duplicate and hit3.rule == "normalized_url")
        r4 = DownloadResult(
            video_id="333", normalized_url="https://www.tiktok.com/video/333",
            creator="a", title="t", description="d", hashtags=["x"],
            duration_seconds=5.0, local_path="", file_sha256="abc")
        hit4 = check_dedup(db, r4)
        check("sha256 dup caught", hit4.is_duplicate and hit4.rule == "sha256")
        db.close()


def test_placement() -> None:
    print("== placement ==")
    check("valid", placement_mod.check_placement([], 2) is None)
    check("invalid value", placement_mod.check_placement([], 4) is not None)
    check("dup rejected", placement_mod.check_placement([2], 2) is not None)
    check("full set ok", placement_mod.validate_full_set([3, 1, 2]) == [])
    errors = placement_mod.validate_full_set([1, 1, 2])
    check("full set detects dup", any("once" in e for e in errors))


def test_classify() -> None:
    print("== classify ==")
    check("hashtag bluelock", classify.classify_hashtags(["bluelock", "football"]) == "bluelock")
    check("title jjk", classify.classify_title("GOJO domain expansion edit") == "jjk")
    check("desc invincible", classify.classify_description(
        "Omni-Man vs Mark") == "invincible")
    check("football weak", classify.classify_title("best golazos of the week") == "football")
    check("strong metadata weak-only resolves None", classify.classify_strong_metadata(
        "", "crazy goals", "soccer edit #football", ["football"]) is None)
    check("strong metadata jjk char", classify.classify_strong_metadata(
        "", "sukuna vs gojo", "", []) == "jjk")
    check("tie unresolved", classify.classify_title("jjk vs bluelock") is None)


def test_timeline() -> None:
    print("== timeline ==")
    cfg = load_channel_config("football")
    clips = [
        {"placement": 3, "processed_path": "c3.mp4", "creator": "x", "clip_duration": 4.0},
        {"placement": 2, "processed_path": "c2.mp4", "creator": "y", "clip_duration": 5.0},
        {"placement": 1, "processed_path": "c1.mp4", "creator": "z", "clip_duration": 6.0},
    ]
    tl = timing_mod.build_timeline(clips, cfg, has_intro=True)
    check("no intro window without intro audio", tl.intro_end == 0.0)
    check("ranking starts at 0", abs(tl.ranking_start) < 1e-6)
    check("ranking end", abs(tl.ranking_end - 15.0) < 1e-6)
    check("song fade start", abs(tl.song_fade_start - 14.5) < 1e-6)
    check("no outro without outro audio", abs(tl.outro_start - 15.0) < 1e-6
          and abs(tl.outro_end - 15.0) < 1e-6)
    check("total is ranking end (no CTA video)", abs(tl.total - 15.0) < 1e-6)
    tl2 = timing_mod.build_timeline(clips, cfg, has_intro=True, intro_audio_duration=1.7)
    check("intro window follows ranking mp3", abs(tl2.intro_end - 1.7) < 1e-6)
    check("ranking still starts at 0", abs(tl2.ranking_start) < 1e-6)
    check("ranking end unchanged", abs(tl2.ranking_end - 15.0) < 1e-6)
    tl3 = timing_mod.build_timeline(clips, cfg, intro_audio_duration=0.4)
    check("intro window caps to ranking mp3", abs(tl3.intro_end - 0.4) < 1e-6)
    tl4 = timing_mod.build_timeline(clips, cfg, outro_audio_duration=1.2)
    check("outro window from ranking end", abs(tl4.outro_start - 13.8) < 1e-6
          and abs(tl4.outro_end - 15.0) < 1e-6)
    check("outro clamps to ranking length",
          abs(timing_mod.build_timeline(clips, cfg, outro_audio_duration=99.0).outro_start) < 1e-6)
    ordered = tl.ordered_segments()
    check("order 3,2,1", [s.placement for s in ordered] == [3, 2, 1])
    windows = tl.ranking_state_windows()
    check("ranking state windows ordered",
          windows[3][0] < windows[2][0] < windows[1][0]
          and windows[1][1] == tl.ranking_end)


def test_song_name_format() -> None:
    print("== song name format ==")
    from rankforge.render.pipeline import format_song_name
    check("stem title cased", format_song_name("night drive.mp3") == "Night Drive")
    check("separators cleaned", format_song_name("the-best_of_week.mp3") == "The Best Of Week")
    check("song fallback", format_song_name("") == "Original Sound")


def test_filters() -> None:
    print("== filters ==")
    from rankforge.user_processing import ClipSettings
    cs = ClipSettings(trim_start=1.0, trim_end=5.0, placement=2, speed=1.5,
                      mirror=True, zoom=1.2, grain=8.0, pitch=2.0,
                      color_correction="brightness=1.05:saturation=1.2", rotate=90)
    vf = filters_mod.build_clip_video_filters(cs, 960, 1180)
    check("clip video filter", "trim=start=1.000:end=5.000" in vf
          and "hflip" in vf and "transpose=1" in vf
          and "noise=alls=8.00" in vf
          and "setpts=0.6667*PTS" in vf)
    check("blur background framing", "split=2[bg][fg]" in vf
          and "gblur=sigma=45" in vf and "eq=brightness=-0.05" in vf
          and "scale=1080:1920:force_original_aspect_ratio=increase" in vf
          and "scale=960:-2" in vf
          and "crop=w=960:h='min(ih,1180)'" in vf
          and "overlay=x=0:y='470+(1180-h)/2'" in vf)
    check("color grade applied", "eq=saturation=1.18:contrast=1.06" in vf
          and "unsharp=5:5:0.6" in vf)
    af = filters_mod.build_clip_audio_filters(cs)
    check("clip audio filter", "atempo" in af and "asetrate" in af)
    check("atempo chain", filters_mod.atempo_chain(3.0) == "atempo=2.0,atempo=1.500000")


def _make_dummy_files(tmp: Path) -> None:
    (tmp / "bg.png").write_bytes(b"")
    (tmp / "badge.png").write_bytes(b"")
    (tmp / "cc.png").write_bytes(b"")
    (tmp / "comment.png").write_bytes(b"")
    (tmp / "wm.png").write_bytes(b"")


def test_master_video_graph() -> None:
    print("== master video graph ==")
    cfg = load_channel_config("football")
    clips = [
        {"placement": 3, "processed_path": "c3.mp4", "creator": "x", "clip_duration": 4.0},
        {"placement": 2, "processed_path": "c2.mp4", "creator": "y", "clip_duration": 5.0},
        {"placement": 1, "processed_path": "c1.mp4", "creator": "z", "clip_duration": 6.0},
    ]
    tl = timing_mod.build_timeline(clips, cfg, has_intro=False)
    assets = filters_mod.MasterVideoAssets(
        background="bg.png",
        clips=tl.ordered_segments(),
        header="header.png",
        ranking={1: "ranking_1.png", 2: "ranking_2.png", 3: "ranking_3.png"},
        footer={1: "footer_1.png", 2: "footer_2.png", 3: "footer_3.png"},
        watermark="watermark.png",
        comments=[{"path": "comment.png", "start": 3.0, "end": 5.0}],
    )
    inputs, graph = filters_mod.build_master_video_graph(cfg, tl, assets)
    check("graph has vout", graph.endswith("format=yuv420p[vout]"))
    check("graph has overlay", "overlay=" in graph)
    check("clips full-canvas at 0:0", "overlay=0:0:" in graph)
    check("no CTA block", "cta" not in graph.lower())
    check("header composited", "header.png" in [i.path for i in inputs]
          and "[header]" in graph)
    check("ranking states composited",
          all(f"[rank{p}]" in graph for p in (1, 2, 3)))
    check("footer per segment",
          all(f"[footer{p}]" in graph for p in (1, 2, 3)))
    check("watermark composited", "watermark.png" in [i.path for i in inputs])
    check("comment fade out ~0.5s", "fade=t=out:st=4.500:d=0.500" in graph)
    check("comment fade in", "fade=t=in" in graph)
    check("inputs declared", len(inputs) >= 10)
    # label balance: every [x] label referenced should be defined (rough check)
    check("no stray commas", ",," not in graph)


def test_master_audio_graph() -> None:
    print("== master audio graph ==")
    cfg = load_channel_config("invincible")
    clips = [
        {"placement": 3, "processed_path": "c3.mp4", "creator": "x", "clip_duration": 4.0},
        {"placement": 2, "processed_path": "c2.mp4", "creator": "y", "clip_duration": 5.0},
        {"placement": 1, "processed_path": "c1.mp4", "creator": "z", "clip_duration": 6.0},
    ]
    tl = timing_mod.build_timeline(clips, cfg, has_intro=True)
    inputs, graph = filters_mod.build_master_audio_graph(
        cfg, tl, song="song.mp3", ding="ding.mp3", intro_audio=None, outro_audio=None)
    check("audio graph has one fade", graph.count("afade=") == 1)
    check("audio graph song at 0", "adelay=0" in graph)
    check("audio graph 48kHz", "sample_rates=48000" in graph)
    check("ding exactly once (no asplit)", "asplit=" not in graph)
    check("ding exactly once (single label)", "[ding0]" in graph
          and "[ding1]" not in graph and "[ding2]" not in graph and "[ding3]" not in graph)
    check("ding volume applied", "volume=0.600" in graph)
    check("audio graph amix", "amix=inputs=" in graph)
    check("audio limiter on mix", "alimiter=limit=0.95" in graph)
    check("audio vout", graph.endswith("[aout]"))

    # Song mode WITH outro audio: the "subscribe for more" mp3 plays over the
    # end of the ranking and the song is ducked to 0.3 while it plays.
    tl_o = timing_mod.build_timeline(clips, cfg, outro_audio_duration=1.2)
    inputs_o, graph_o = filters_mod.build_master_audio_graph(
        cfg, tl_o, song="song.mp3", ding="ding.mp3", intro_audio=None,
        outro_audio="outro.mp3")
    check("outro placed at ranking end", "adelay=13800" in graph_o)
    check("outro trimmed to window", "atrim=0:1.200" in graph_o)
    check("song ducked to 0.3 during outro", "if(lt(t,13.800),1,0.3000)" in graph_o)
    check("outro mixed", "[outroa]" in graph_o)

    # TikTok original sound mode with a real ranking mp3: clip #3's own audio is
    # SILENT while the mp3 plays, then ramps smoothly back up to full volume
    # AFTER the mp3 ends.
    tl2 = timing_mod.build_timeline(clips, cfg, has_intro=True, intro_audio_duration=1.7)
    clip_audio = [
        {"path": seg.clip_path, "start": seg.start, "duration": seg.clip_duration}
        for seg in tl2.ordered_segments()
    ]
    inputs2, graph2 = filters_mod.build_master_audio_graph(
        cfg, tl2, song="song.mp3", ding="ding.mp3", intro_audio="intro.mp3",
        outro_audio=None, clip_audio=clip_audio)
    check("clip audio no song label", "[song]" not in graph2)
    check("clip audio 3 inputs + ding + intro", len(inputs2) == 5)
    check("clip audio clips mixed", "[clipa0][clipa1][clipa2]amix=inputs=3" in graph2)
    check("clip audio no fade", "afade=" not in graph2)
    check("clip audio per-segment delay", "adelay=0" in graph2
          and "adelay=4000" in graph2 and "adelay=9000" in graph2)
    check("clip audio still 48kHz", "sample_rates=48000" in graph2)
    check("clip #3 silent during intro", "if(lt(t,1.700),0.0000," in graph2)
    check("audio ramps up after mp3 ends", "if(lt(t,2.200),0.0000+1.0000" in graph2)
    check("intro mp3 trimmed to intro window", "atrim=0:1.700" in graph2)
    check("intro mp3 delayed at 0", "adelay=0" in graph2)

    # Clip audio mode WITH outro: the last clip's own audio is ducked to 0.3
    # while the subscribe mp3 plays over the end.
    tl2_o = timing_mod.build_timeline(clips, cfg, outro_audio_duration=1.2)
    clip_audio_o = [
        {"path": seg.clip_path, "start": seg.start, "duration": seg.clip_duration}
        for seg in tl2_o.ordered_segments()
    ]
    inputs3, graph3 = filters_mod.build_master_audio_graph(
        cfg, tl2_o, song="song.mp3", ding="ding.mp3", intro_audio=None,
        outro_audio="outro.mp3", clip_audio=clip_audio_o)
    check("clip outro input added", len(inputs3) == 5)
    check("clip outro trimmed", "atrim=0:1.200" in graph3)
    check("clip #1 ducked during outro",
          "if(lt(t,4.800),1,0.3000)" in graph3)


def test_overlays() -> None:
    print("== overlays ==")
    cfg = load_channel_config("jjk")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        badge = render_ranking_badge("jjk", cfg, 1, out)
        check("badge rendered", badge.exists())
        cc = render_cc("jjk", cfg, "some.creator", out)
        check("cc rendered", cc is not None and cc.exists())
        check("cc blocked when empty", render_cc("jjk", cfg, "", out) is None)
        title = render_title("jjk", cfg, "Fights", out)
        check("title rendered", title.exists())
        comment = render_comment("jjk", cfg, "mark is cooking 😭🙏", out)
        check("comment rendered", comment.exists())

        # New template overlays
        header = render_header("jjk", cfg, "JJK", out)
        check("header rendered", header.exists())
        with Image.open(header) as im:
            check("header RGBA", im.mode == "RGBA" and im.width == 1080)

        clips_meta = [
            {"placement": 3, "name": "yuji beats mahito"},
            {"placement": 2, "name": "gojo vs sukuna"},
            {"placement": 1, "name": "mahoraga adaptation"},
        ]
        r1 = render_ranking_list("jjk", cfg, clips_meta, 1, out)
        r2 = render_ranking_list("jjk", cfg, clips_meta, 2, out)
        r3 = render_ranking_list("jjk", cfg, clips_meta, 3, out)
        check("ranking states rendered", r1.exists() and r2.exists() and r3.exists())

        footer = render_footer("jjk", cfg, "Night Drive", "creator.user", out)
        check("footer rendered", footer is not None and footer.exists())
        check("footer blocked when empty", render_footer("jjk", cfg, "Song", "", out) is None)
        wm = render_watermark("jjk", cfg, out)
        check("watermark rendered", wm.exists())


def test_creator() -> None:
    print("== creator ==")
    check("cc prefix", normalize_creator("CC: @username") == "username")
    check("creator prefix", normalize_creator("Creator: some edit") == "some edit")
    check("by prefix", normalize_creator("By: name") == "name")
    check("edit by prefix", normalize_creator("Edit by: foo") == "foo")
    check("unknown rejected", normalize_creator("unknown") == "")
    check("blank rejected", normalize_creator("   ") == "")
    check("none rejected", normalize_creator(None) == "")
    check("cc label", cc_label("username") == "CC: @username")
    check("cc label blank", cc_label("") == "")


def test_classify_expanded() -> None:
    print("== classify expanded ==")
    check("thragg strong", classify.classify_title("thragg solos") == "invincible")
    check("battlebeast strong", classify.classify_title("battlebeast vs mark") == "invincible")
    check("ego strong", classify.classify_title("ego jingi edit") == "bluelock")
    check("mahoraga strong", classify.classify_title("mahoraga fight") == "jjk")
    check("sukuna vs mahoraga", classify.classify_title("Sukuna VS Mahoraga") == "jjk")
    check("club weak", classify.classify_title("arsenal are winning") == "football")
    check("premierleague weak", classify.classify_title("#premierleague #arsenal") == "football")


def test_emoji() -> None:
    print("== emoji ==")
    check("key single", emoji_mod.emoji_key("😭") == "1f62d")
    check("key strips fe0f", emoji_mod.emoji_key("❤️") == "2764")
    check("runs split", emoji_mod.emoji_runs("hi 😭🙏") == [("hi ", False), ("😭🙏", True)])
    with tempfile.TemporaryDirectory() as tmp:
        edir = Path(tmp) / "emoji"
        edir.mkdir()
        orig = (emoji_mod.EMOJI_DIR, emoji_mod.MAPPING_FILE, emoji_mod.OPEN_SOURCE_DIR)
        emoji_mod.EMOJI_DIR = edir
        emoji_mod.MAPPING_FILE = edir / "mapping.json"
        emoji_mod.OPEN_SOURCE_DIR = edir / "_open_source"
        try:
            check("missing returns None", emoji_mod.resolve_emoji("😭") is None)
            (edir / "1f62d.png").write_bytes(b"pngdata")
            emoji_mod._save_mapping({"1f62d": "1f62d.png"})
            check("mapped resolves", emoji_mod.resolve_emoji("😭") is not None)
            check("missing_emojis empty", emoji_mod.missing_emojis("hi 😭") == [])
            check("missing_emojis finds", emoji_mod.missing_emojis("hi 🙏") == ["🙏"])
        finally:
            emoji_mod.EMOJI_DIR, emoji_mod.MAPPING_FILE, emoji_mod.OPEN_SOURCE_DIR = orig


def test_comment_missing_emoji_raises() -> None:
    print("== comment missing emoji raises ==")
    cfg = load_channel_config("jjk")
    with tempfile.TemporaryDirectory() as tmp:
        edir = Path(tmp) / "emoji"
        edir.mkdir()
        orig = (emoji_mod.EMOJI_DIR, emoji_mod.MAPPING_FILE, emoji_mod.OPEN_SOURCE_DIR)
        emoji_mod.EMOJI_DIR = edir
        emoji_mod.MAPPING_FILE = edir / "mapping.json"
        emoji_mod.OPEN_SOURCE_DIR = edir / "_open_source"
        try:
            try:
                render_comment("jjk", cfg, "cooked 😭", Path(tmp))
                check("missing emoji raises", False)
            except emoji_mod.MissingEmojiError:
                check("missing emoji raises", True)
        finally:
            emoji_mod.EMOJI_DIR, emoji_mod.MAPPING_FILE, emoji_mod.OPEN_SOURCE_DIR = orig


def test_gemini_error_taxonomy() -> None:
    print("== gemini error taxonomy ==")
    class FakeExc(Exception):
        def __init__(self, code):
            super().__init__()
            self.code = code

    auth = gemini._classify_error(FakeExc(401), 0, "gemini-3.5-flash")
    check("401 auth", isinstance(auth, gemini.GeminiAuthError))
    forbidden = gemini._classify_error(FakeExc(403), 0, "gemini-3.5-flash")
    check("403 auth", isinstance(forbidden, gemini.GeminiAuthError))
    too_many = gemini._classify_error(FakeExc(429), 1, "gemini-3.5-flash")
    check("429 transient", isinstance(too_many, gemini.GeminiTransientError))
    server = gemini._classify_error(FakeExc(503), 1, "gemini-3.5-flash")
    check("503 transient", isinstance(server, gemini.GeminiTransientError))
    bad = gemini._classify_error(FakeExc(400), 0, "gemini-3.5-flash")
    check("400 output error", isinstance(bad, gemini.GeminiOutputError))
    missing_model = gemini._classify_error(FakeExc(404), 0, "gemini-3.5-flash")
    check("404 model", isinstance(missing_model, gemini.GeminiModelUnavailableError))
    # Unclassified / programming-style errors must NOT rotate (no code, no known
    # transient marker): they fail loudly instead.
    unclassified = gemini._classify_error(FakeExc(None), 0, "gemini-3.5-flash")
    check("unclassified not transient",
          not isinstance(unclassified, gemini.GeminiTransientError))


def test_mock_engine() -> None:
    print("== mock comments engine ==")
    eng = gemini.MockCommentsEngine()
    comments = eng.generate_for_clip("jjk", "x.mp4", 8.0)
    check("mock model tag", eng.model == "mock")
    check("mock 1-2 comments", 1 <= len(comments) <= 2)
    try:
        eng.generate_for_clip("football", "x.mp4", 8.0)
        check("mock channel gate", False)
    except gemini.GeminiError:
        check("mock channel gate", True)


def test_config_key_acceptance() -> None:
    print("== config key acceptance ==")
    import os
    from rankforge.config import load_settings
    keys = ("GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEY_2",
            "GEMINI_API_KEY_3", "GEMINI_API_KEY_4", "CHANNEL",
            "USE_SHORTS_ENGINE", "COLLECT_SOURCES")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        for k in keys:
            os.environ.pop(k, None)
        os.environ["CHANNEL"] = "football"
        os.environ["GEMINI_API_KEY"] = "AQ-placeholder-any-format"
        s = load_settings()
        check("AQ key accepted", s.gemini_api_keys == ["AQ-placeholder-any-format"])
        for k in ("GEMINI_API_KEY_1", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
            os.environ[k] = f"key{k}"
        s2 = load_settings()
        check("4-key rotation list", s2.gemini_api_keys == [
            "AQ-placeholder-any-format", "keyGEMINI_API_KEY_1",
            "keyGEMINI_API_KEY_2", "keyGEMINI_API_KEY_3"])
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_lock() -> None:
    print("== production lock ==")
    from rankforge.lock import ProductionLock, ProductionLockError
    with tempfile.TemporaryDirectory() as tmp:
        lock_path = Path(tmp) / "production.lock"
        first = ProductionLock(lock_path)
        second = ProductionLock(lock_path)
        first.acquire()
        try:
            second.acquire()
            check("second acquire blocked", False)
            second.release()
        except ProductionLockError:
            check("second acquire blocked", True)
        first.release()
        second.acquire()
        second.release()
        check("reacquire after release", True)


def test_collection_classification() -> None:
    print("== collection: classification picks channel ==")
    import rankforge.batch as batch_mod
    from rankforge.config import Settings
    from rankforge.batch import collect_batch_sources, CollectionAborted, RetryRequested

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "c.db")
        settings = Settings()
        settings.downloads_dir = Path(tmp) / "dl"

        urls = iter([
            "https://www.tiktok.com/video/1234567890123456789",
            "https://www.tiktok.com/video/2234567890123456789",
            "https://www.tiktok.com/video/3234567890123456789",
            "",
        ])

        def fake_ingest(url, db, settings, forced_channel=None):
            vid = urlutil.extract_video_id(url)
            return (int(vid), "jjk")

        orig = batch_mod.ingest_url
        batch_mod.ingest_url = fake_ingest
        try:
            channel, ids = collect_batch_sources(
                db, settings, lambda: next(urls, ""), interactive=True)
            check("classification picks channel", channel == "jjk")
            check("three ids collected", ids == [1234567890123456789,
                                                 2234567890123456789,
                                                 3234567890123456789])
        finally:
            batch_mod.ingest_url = orig

        # /retry signal
        urls2 = iter(["/retry 42", ""])
        try:
            collect_batch_sources(db, settings, lambda: next(urls2, ""), interactive=True)
            check("retry signal raised", False)
        except RetryRequested as req:
            check("retry signal raised", req.batch_id == 42)

        # stop with <3 clips aborts instead of infinite loop.
        # The "Keep collecting?" prompt reads stdin; a closed/empty stdin
        # raises EOFError, which production treats as "no" -> CollectionAborted.
        import builtins
        urls3 = iter([""])
        real_input = builtins.input
        builtins.input = lambda *a, **k: (_ for _ in ()).throw(EOFError())
        try:
            try:
                collect_batch_sources(db, settings, lambda: next(urls3, ""), interactive=True)
                check("stop with <3 aborts", False)
            except CollectionAborted:
                check("stop with <3 aborts", True)
        finally:
            builtins.input = real_input
        db.close()


def test_retry_batch() -> None:
    print("== retry batch ==")
    import rankforge.main as main_mod
    from rankforge.config import Settings
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "r.db")
        settings = Settings()
        settings.data_dir = Path(tmp)
        bid = db.create_batch("jjk", "T")
        for placement in (3, 2, 1):
            db.add_clip(bid, source_id=1, channel="jjk", source_url="u",
                        local_path="", creator="c", placement=placement,
                        status="pending")
        db.set_batch_status(bid, "failed")
        calls: list[int] = []

        def fake_pipeline(db, settings, cfg, batch_id, channel, **kwargs):
            calls.append(batch_id)
            db.set_batch_status(batch_id, "finalized")

        orig = main_mod.run_batch_pipeline
        main_mod.run_batch_pipeline = fake_pipeline
        try:
            ok = main_mod.retry_batch(db, settings, bid)
            check("retry ran pipeline", ok and calls == [bid])
            check("retry finalized", db.batch(bid)["status"] == "finalized")
            check("retry missing batch", main_mod.retry_batch(db, settings, 999) is False)
        finally:
            main_mod.run_batch_pipeline = orig
            db.close()


def test_gemini_parse() -> None:
    print("== gemini parse ==")
    parsed = gemini._parse_comments(
        '```json\n[ { "text": "mark is cooking", "start_s": 0.8, "end_s": 2.5 } ]\n```',
        clip_duration=10.0)
    check("parsed 1 comment", len(parsed) == 1 and parsed[0]["text"] == "mark is cooking")
    check("clamped", parsed[0]["end_s"] == 2.5)
    clamped = gemini._parse_comments(
        '[{"text":"x","start_s":999,"end_s":1000}]', clip_duration=8.0)
    check("timestamp clamped", clamped[0]["start_s"] == 8.0 and clamped[0]["end_s"] == 8.0)
    try:
        gemini._parse_comments("not json at all", clip_duration=5.0)
        check("bad output raises", False)
    except gemini.GeminiOutputError:
        check("bad output raises", True)


def test_song(tmp_assets: Path) -> None:
    print("== song ==")
    import rankforge.song as song_mod
    (tmp_assets / "_shared" / "songs").mkdir(parents=True, exist_ok=True)
    (tmp_assets / "football" / "songs").mkdir(parents=True, exist_ok=True)
    song_file = tmp_assets / "football" / "songs" / "night drive.mp3"
    song_file.write_bytes(b"\x00")
    song_mod.ASSETS_ROOT = tmp_assets
    song_mod.SHARED_ASSET_DIR = tmp_assets / "_shared"
    resolved = song_mod.resolve_song("football", "night drive.mp3")
    check("resolve exact", resolved == song_file)
    check("resolve no ext", song_mod.resolve_song("football", "night drive") == song_file)
    check("resolve missing rejects", song_mod.resolve_song("football", "nope") is None)
    cands = song_mod.metadata_song_candidates(
        "football", "caption says #night drive is the song")
    check("metadata candidate", any(p == song_file for p in cands))
    try:
        song_mod.validate_song_path("football", Path("C:/outside.mp3"))
        check("validate rejects outside", False)
    except ValueError:
        check("validate rejects outside", True)

    # No songs available -> original sound auto-selected (no interactive input).
    empty_root = tmp_assets / "empty"
    empty_root.mkdir(exist_ok=True)
    song_mod.ASSETS_ROOT = empty_root
    song_mod.SHARED_ASSET_DIR = empty_root / "_shared"
    check("no songs -> clip audio sentinel",
          song_mod.select_song("football", "", None) == song_mod.CLIP_AUDIO_SENTINEL)
    song_mod.ASSETS_ROOT = tmp_assets
    song_mod.SHARED_ASSET_DIR = tmp_assets / "_shared"


def test_is_transient() -> None:
    print("== tiktok _is_transient ==")
    from rankforge.tiktok import _is_transient

    class FakeExc(Exception):
        pass

    # A bare "5" anywhere in the message must NEVER be treated as transient.
    check("bare 5 not transient", not _is_transient(FakeExc("video id 5 is unavailable")))
    check("bare 5 in url not transient", not _is_transient(FakeExc("https://x/5/abc")))
    check("bare 5 in seconds not transient", not _is_transient(FakeExc("clip is 5 seconds")))
    # Real transient markers still work.
    check("timeout transient", _is_transient(FakeExc("timed out")))
    check("429 transient", _is_transient(FakeExc("HTTP Error 429")))
    check("503 transient", _is_transient(FakeExc("download returned code 503")))
    check("connection transient", _is_transient(FakeExc("connection reset")))
    check("ssl transient", _is_transient(FakeExc("SSL error")))
    # Non-transient errors are NOT transient.
    check("404 not transient", not _is_transient(FakeExc("HTTP Error 404")))
    check("not found not transient", not _is_transient(FakeExc("video not found")))


def test_telegram_persistent_loop() -> None:
    print("== telegram persistent loop ==")
    from rankforge.telegram.client import TelegramWatcher
    from rankforge.config import Settings

    settings = Settings()
    settings.telegram_api_id = "12345"
    settings.telegram_api_hash = "abc"
    settings.telegram_target_group = "test"
    settings.sessions_dir = Path(tempfile.mkdtemp(prefix="rf_sess_"))

    watcher = TelegramWatcher(settings)
    # The persistent loop must be created lazily and reused.
    loop1 = watcher._ensure_loop()
    loop2 = watcher._ensure_loop()
    check("same loop reused", loop1 is loop2)
    check("loop not closed", not loop1.is_closed())
    # Submitting a trivial coroutine must work on the persistent loop.
    future = watcher._submit(_trivial_coro())
    check("coroutine runs on loop", future.result(timeout=5) == 42)
    # Cleanup: stop the loop thread.
    loop1.call_soon_threadsafe(loop1.stop)
    watcher._loop_thread.join(timeout=5)
    check("loop thread stopped", not watcher._loop_thread.is_alive())


async def _trivial_coro():
    return 42


def test_comment_channel_exclusion() -> None:
    print("== comment channel exclusion ==")
    from rankforge.config import GEMINI_CHANNELS
    from rankforge.gemini import MockCommentsEngine, GeminiError

    # Football and Blue Lock must NEVER generate comments.
    for channel in ("football", "bluelock"):
        check(f"{channel} not in GEMINI_CHANNELS", channel not in GEMINI_CHANNELS)
        eng = MockCommentsEngine()
        try:
            eng.generate_for_clip(channel, "x.mp4", 8.0)
            check(f"{channel} mock engine rejects", False)
        except GeminiError:
            check(f"{channel} mock engine rejects", True)

    # JJK and Invincible ARE comment channels.
    for channel in ("jjk", "invincible"):
        check(f"{channel} in GEMINI_CHANNELS", channel in GEMINI_CHANNELS)


def test_strict_validation() -> None:
    print("== strict final MP4 validation ==")
    from rankforge.validation import validate_final, ValidationError
    from rankforge.validation import ffmpeg_available, ffprobe_available, FFMPEG

    if not ffprobe_available():
        print("  skip: ffprobe not available")
        return

    import subprocess
    ffmpeg = FFMPEG
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # Create a valid 1080x1920 H.264 yuv420p CFR AAC 48k MP4.
        good = tmp / "good.mp4"
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i",
             "testsrc=duration=1:size=1080x1920:rate=30",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
             "-c:a", "aac", "-ar", "48000", str(good)],
            capture_output=True, check=True,
        )
        media = validate_final(good, expected_duration=1.0, width=1080, height=1920)
        check("valid mp4 passes", media.video() is not None and media.audio() is not None)

        # Wrong resolution must fail.
        bad = tmp / "bad.mp4"
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i",
             "testsrc=duration=1:size=640x480:rate=30",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
             "-c:a", "aac", "-ar", "48000", str(bad)],
            capture_output=True, check=True,
        )
        try:
            validate_final(bad, expected_duration=1.0, width=1080, height=1920)
            check("wrong resolution rejected", False)
        except ValidationError:
            check("wrong resolution rejected", True)


def test_batch_helpers(tmp_assets: Path) -> None:
    print("== batch/ingest helpers ==")
    from rankforge.batch import ingest_url
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "b.db")
        try:
            # No network: simulate a duplicate via pre-populated row.
            # Video ID must be a realistic 9-25 digit TikTok ID so that
            # pre-download dedup actually matches.
            from rankforge.dedup import register_source
            vid = "1234567890123456789"
            r = DownloadResult(
                video_id=vid, normalized_url=f"https://www.tiktok.com/video/{vid}",
                creator="c", title="t", description="d", hashtags=["x"],
                duration_seconds=5.0, local_path="", file_sha256="h")
            register_source(db, r)
            from rankforge.config import Settings
            settings = Settings()
            settings.downloads_dir = Path(tmp) / "dl"
            # Monkeypatch download_tiktok to fail loudly if it is ever reached:
            # a pre-download duplicate must be detected BEFORE any download attempt.
            import rankforge.batch as batch_mod
            orig_download = batch_mod.download_tiktok
            def _no_download(*args, **kwargs):
                raise AssertionError(
                    "download_tiktok must not be called for a pre-download duplicate")
            batch_mod.download_tiktok = _no_download
            try:
                result = ingest_url(f"https://www.tiktok.com/@u/video/{vid}", db, settings)
                check("duplicate pre-download skipped", result is None)
            finally:
                batch_mod.download_tiktok = orig_download
        finally:
            db.close()


def main() -> None:
    test_channel_configs()
    test_urls()
    test_dedup_db()
    test_placement()
    test_creator()
    test_classify()
    test_classify_expanded()
    test_timeline()
    test_song_name_format()
    test_filters()
    test_master_video_graph()
    test_master_audio_graph()
    test_overlays()
    test_emoji()
    test_comment_missing_emoji_raises()
    test_gemini_parse()
    test_gemini_error_taxonomy()
    test_mock_engine()
    test_config_key_acceptance()
    test_lock()
    test_collection_classification()
    test_retry_batch()
    test_is_transient()
    test_telegram_persistent_loop()
    test_comment_channel_exclusion()
    test_strict_validation()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_assets = Path(tmp) / "assets"
        (tmp_assets / "_shared").mkdir(parents=True, exist_ok=True)
        (tmp_assets / "football").mkdir(parents=True, exist_ok=True)
        (tmp_assets / "invincible").mkdir(parents=True, exist_ok=True)
        (tmp_assets / "bluelock").mkdir(parents=True, exist_ok=True)
        (tmp_assets / "jjk").mkdir(parents=True, exist_ok=True)
        test_song(tmp_assets)
        test_batch_helpers(tmp_assets)
    print(f"\n==== {PASS} passed, {FAIL} failed ====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
