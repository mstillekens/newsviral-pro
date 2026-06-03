"""Tests for M12: overlays — model, subtitle_generator, safe_zones, overlay_renderer."""
import pytest
from unittest.mock import patch, MagicMock

from overlay_model import (
    OverlayItem,
    overlays_to_dicts,
    overlays_from_dicts,
    overlays_for_scene,
)
from subtitle_generator import (
    segment_text,
    estimate_timings,
    generate_subtitles,
    generate_on_screen_text_overlay,
    generate_cta_overlay,
    generate_source_label,
    generate_overlays_for_job,
)
from safe_zones import get_safe_zone, SafeZone
from overlay_renderer import build_drawtext_filter, OVERLAY_STYLES


# ══════════════════════════════════════════════════════════
# T1 — segment_text splits at ≤ MAX_WORDS_PER_SUBTITLE words
# ══════════════════════════════════════════════════════════

def test_segment_text_short_sentence_stays_whole():
    chunks = segment_text("Hola mundo.", max_words=7)
    assert chunks == ["Hola mundo."]


def test_segment_text_long_sentence_splits():
    text = "Uno dos tres cuatro cinco seis siete ocho nueve diez."
    chunks = segment_text(text, max_words=7)
    for chunk in chunks:
        assert len(chunk.split()) <= 7


def test_segment_text_empty_returns_empty():
    assert segment_text("") == []
    assert segment_text("   ") == []


def test_segment_text_multi_sentence():
    text = "Primera oración corta. Segunda oración también corta."
    chunks = segment_text(text, max_words=7)
    assert len(chunks) == 2


def test_segment_text_no_empty_strings():
    text = "Uno dos tres. Cuatro cinco seis. Siete ocho nueve diez once doce."
    chunks = segment_text(text, max_words=7)
    assert all(c.strip() for c in chunks)


# ══════════════════════════════════════════════════════════
# T2 — estimate_timings fits within total_duration
# ══════════════════════════════════════════════════════════

def test_estimate_timings_within_duration():
    chunks = ["Hola banda", "esto es importante", "no se pierdan"]
    timings = estimate_timings(chunks, total_duration=8.0)
    assert len(timings) == 3
    for start, end in timings:
        assert start >= 0
        assert end <= 8.0 + 0.01  # tiny rounding grace
        assert end > start


def test_estimate_timings_respects_order():
    chunks = ["a b c", "d e f", "g h i"]
    timings = estimate_timings(chunks, total_duration=10.0)
    for i in range(len(timings) - 1):
        _, end_i = timings[i]
        start_next, _ = timings[i + 1]
        assert start_next >= end_i - 0.01  # no overlap


def test_estimate_timings_empty_chunks():
    assert estimate_timings([], total_duration=8.0) == []


def test_estimate_timings_zero_duration():
    assert estimate_timings(["text"], total_duration=0) == []


# ══════════════════════════════════════════════════════════
# T3 — generate_subtitles produces correct OverlayItem list
# ══════════════════════════════════════════════════════════

def test_generate_subtitles_returns_overlay_items():
    items = generate_subtitles(
        "Esto es una prueba de subtítulos para la noticia.",
        scene_id="escena_1",
        scene_index=0,
        duration_secs=8.0,
    )
    assert len(items) >= 1
    for item in items:
        assert isinstance(item, OverlayItem)
        assert item.type == "subtitle"
        assert item.scene_id == "escena_1"
        assert item.scene_index == 0


def test_generate_subtitles_empty_text():
    assert generate_subtitles("", "escena_1", 0, 8.0) == []
    assert generate_subtitles("   ", "escena_1", 0, 8.0) == []


def test_generate_subtitles_timing_within_duration():
    items = generate_subtitles(
        "Noticia importante del día. El gobierno anunció medidas urgentes.",
        scene_id="escena_1",
        scene_index=0,
        duration_secs=8.0,
    )
    for item in items:
        assert item.end_time <= 8.0 + 0.1
        assert item.start_time >= 0


# ══════════════════════════════════════════════════════════
# T4 — generate_on_screen_text_overlay placement
# ══════════════════════════════════════════════════════════

def test_on_screen_text_overlay_top_safe_when_has_subtitles():
    ov = generate_on_screen_text_overlay(
        "EXCLUSIVA",
        scene_id="escena_1",
        scene_index=0,
        duration_secs=8.0,
        has_subtitles=True,
    )
    assert ov is not None
    assert ov.position == "top_safe"
    assert ov.type == "on_screen_text"


def test_on_screen_text_overlay_center_when_no_subtitles():
    ov = generate_on_screen_text_overlay(
        "ALERTA",
        scene_id="escena_1",
        scene_index=0,
        duration_secs=8.0,
        has_subtitles=False,
    )
    assert ov is not None
    assert ov.position == "center"


def test_on_screen_text_overlay_empty_returns_none():
    assert generate_on_screen_text_overlay("", "escena_1", 0, 8.0) is None
    assert generate_on_screen_text_overlay("   ", "escena_1", 0, 8.0) is None


# ══════════════════════════════════════════════════════════
# T5 — generate_cta_overlay appears in last 2s
# ══════════════════════════════════════════════════════════

def test_cta_overlay_in_last_2s():
    ov = generate_cta_overlay(
        "Síguenos en TikTok",
        last_scene_id="escena_3",
        last_scene_index=2,
        last_scene_duration=8.0,
    )
    assert ov is not None
    assert ov.type == "cta"
    assert ov.start_time >= 8.0 - 2.0 - 0.01


def test_cta_overlay_truncates_long_text():
    long_cta = "palabra " * 15
    ov = generate_cta_overlay(long_cta, "escena_3", 2, 8.0)
    assert ov is not None
    assert len(ov.text.split()) <= 10


def test_cta_overlay_empty_returns_none():
    assert generate_cta_overlay("", "escena_3", 2, 8.0) is None


# ══════════════════════════════════════════════════════════
# T6 — generate_source_label prepends "Fuente:" if needed
# ══════════════════════════════════════════════════════════

def test_source_label_prepends_fuente():
    ov = generate_source_label("El Universal", "escena_1", 0)
    assert ov is not None
    assert ov.text.startswith("Fuente:")


def test_source_label_does_not_double_fuente():
    ov = generate_source_label("Fuente: El Universal", "escena_1", 0)
    assert ov is not None
    assert ov.text.lower().count("fuente") == 1


def test_source_label_empty_returns_none():
    assert generate_source_label("", "escena_1", 0) is None


# ══════════════════════════════════════════════════════════
# T7 — generate_overlays_for_job: returns sorted list
# ══════════════════════════════════════════════════════════

def _make_scene_dict(scene_id, index, voiceover="hola mundo prueba texto", on_screen="EXCL"):
    return {
        "scene_id": scene_id,
        "scene_index": index,
        "status": "done",
        "voiceover_text": voiceover,
        "on_screen_text": on_screen,
        "duration_secs_configured": 8,
        "duration_secs_actual": 8.0,
        "video_model": "seedance-1-pro",
    }


def test_generate_overlays_for_job_sorted():
    scenes = {
        "escena_1": _make_scene_dict("escena_1", 0),
        "escena_2": _make_scene_dict("escena_2", 1),
    }
    overlays = generate_overlays_for_job(scenes, cta_text="Síguenos")
    # Must be sorted by (scene_index, start_time)
    pairs = [(o.scene_index, o.start_time) for o in overlays]
    assert pairs == sorted(pairs)


def test_generate_overlays_for_job_no_source_if_empty():
    scenes = {"escena_1": _make_scene_dict("escena_1", 0)}
    overlays = generate_overlays_for_job(
        scenes, show_source_label=True, source_label_text=""
    )
    source_labels = [o for o in overlays if o.type == "source_label"]
    assert len(source_labels) == 0


def test_generate_overlays_for_job_includes_cta():
    scenes = {
        "escena_1": _make_scene_dict("escena_1", 0),
        "escena_2": _make_scene_dict("escena_2", 1),
    }
    overlays = generate_overlays_for_job(scenes, cta_text="Suscríbete ahora")
    ctas = [o for o in overlays if o.type == "cta"]
    assert len(ctas) == 1
    assert ctas[0].scene_index == 1  # last scene


# ══════════════════════════════════════════════════════════
# T8 — safe_zones: TikTok margins are correct
# ══════════════════════════════════════════════════════════

def test_safe_zone_tiktok_margins():
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    # top=12%, bottom=20%, right=17% of canvas
    assert sz.top_margin == int(1920 * 0.12)
    assert sz.bottom_margin == int(1920 * 0.20)
    assert sz.right_margin == int(1080 * 0.17)


def test_safe_zone_usable_dimensions():
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    assert sz.usable_width < 1080
    assert sz.usable_height < 1920


def test_safe_zone_bottom_safe_y_above_ui():
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    y = sz.y_for_position("bottom_safe", font_size=64)
    # Should be below top_margin and above (canvas_height - bottom_margin)
    assert y > sz.top_margin
    assert y < sz.canvas_height - sz.bottom_margin


def test_safe_zone_top_safe_y_below_ui():
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    y = sz.y_for_position("top_safe", font_size=64)
    assert y >= sz.top_margin


def test_safe_zone_unknown_platform_falls_back():
    # Should not raise; falls back to generic
    sz = get_safe_zone("unknown_platform_xyz", "9:16", 1080, 1920)
    assert isinstance(sz, SafeZone)


# ══════════════════════════════════════════════════════════
# T9 — overlay_model: serialization round-trip
# ══════════════════════════════════════════════════════════

def test_overlay_item_roundtrip():
    ov = OverlayItem(
        scene_id="escena_1",
        scene_index=0,
        type="subtitle",
        text="Hola mundo",
        start_time=0.5,
        end_time=2.0,
        position="bottom_safe",
        style="tiktok_bold",
    )
    d = ov.to_dict()
    ov2 = OverlayItem.from_dict(d)
    assert ov2.text == ov.text
    assert ov2.start_time == ov.start_time
    assert ov2.type == ov.type


def test_overlays_to_dicts_and_back():
    items = [
        OverlayItem(scene_id="escena_1", scene_index=0, text="A"),
        OverlayItem(scene_id="escena_2", scene_index=1, text="B"),
    ]
    dicts = overlays_to_dicts(items)
    restored = overlays_from_dicts(dicts)
    assert len(restored) == 2
    assert restored[0].text == "A"
    assert restored[1].text == "B"


def test_overlays_for_scene_filter():
    items = [
        OverlayItem(scene_id="escena_1", scene_index=0, text="A"),
        OverlayItem(scene_id="escena_2", scene_index=1, text="B"),
        OverlayItem(scene_id="escena_1", scene_index=0, text="C"),
    ]
    filtered = overlays_for_scene(items, "escena_1")
    assert len(filtered) == 2
    assert all(o.scene_id == "escena_1" for o in filtered)


def test_overlay_duration_property():
    ov = OverlayItem(start_time=1.0, end_time=3.5)
    assert abs(ov.duration - 2.5) < 0.001


def test_overlay_validate_timing_ok():
    ov = OverlayItem(start_time=0.0, end_time=2.0)
    assert ov.validate_timing(scene_duration=8.0) is None


def test_overlay_validate_timing_exceeds_scene():
    ov = OverlayItem(start_time=0.0, end_time=10.0)
    err = ov.validate_timing(scene_duration=8.0)
    assert err is not None
    assert "exceeds" in err


# ══════════════════════════════════════════════════════════
# T10 — build_drawtext_filter generates valid filter string
# ══════════════════════════════════════════════════════════

def test_build_drawtext_filter_contains_text():
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    ov = OverlayItem(
        scene_id="escena_1",
        scene_index=0,
        text="Hola noticia",
        start_time=0.5,
        end_time=2.5,
        position="bottom_safe",
        style="tiktok_bold",
        font_size=64,
    )
    result = build_drawtext_filter(ov, sz, "/tmp/font.ttf")
    assert "drawtext=" in result
    assert "Hola noticia" in result
    assert "between(t" in result


def test_build_drawtext_filter_empty_text_returns_empty():
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    ov = OverlayItem(text="", start_time=0.0, end_time=2.0)
    assert build_drawtext_filter(ov, sz, "/tmp/font.ttf") == ""


def test_build_drawtext_filter_unknown_style_falls_back():
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    ov = OverlayItem(text="Test", style="unknown_style_xyz", start_time=0.0, end_time=2.0)
    # Should not raise; falls back to tiktok_bold
    result = build_drawtext_filter(ov, sz, "/tmp/font.ttf")
    assert "drawtext=" in result


def test_all_overlay_styles_produce_valid_filter():
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    for style_name in OVERLAY_STYLES:
        ov = OverlayItem(text="Test texto", style=style_name, start_time=0.0, end_time=2.0)
        result = build_drawtext_filter(ov, sz, "/tmp/font.ttf")
        assert "drawtext=" in result, f"Style {style_name!r} produced invalid filter"


# ══════════════════════════════════════════════════════════
# T11 — render_overlays falls back gracefully on FFmpeg failure
# ══════════════════════════════════════════════════════════

def test_render_overlays_fallback_on_ffmpeg_error():
    from overlay_renderer import render_overlays
    import subprocess

    ov = OverlayItem(text="Test", start_time=0.0, end_time=2.0)
    with patch("overlay_renderer.subprocess.run", side_effect=subprocess.CalledProcessError(1, "ffmpeg", stderr="error")):
        result = render_overlays(
            input_path="/fake/input.mp4",
            overlays=[ov],
            output_path="/fake/output.mp4",
            font_path="/tmp/font.ttf",
        )
    # Must return input_path on failure (isolation guarantee)
    assert result == "/fake/input.mp4"


def test_render_overlays_no_overlays_copies_input(tmp_path):
    from overlay_renderer import render_overlays
    import shutil

    src = tmp_path / "input.mp4"
    src.write_bytes(b"fakevideo")
    out = tmp_path / "output.mp4"

    result = render_overlays(
        input_path=str(src),
        overlays=[],
        output_path=str(out),
    )
    # No-op copy when no overlays
    assert result == str(out)
    assert out.exists()


# ══════════════════════════════════════════════════════════
# T12 — VideoConfig overlay fields round-trip via options dict
# ══════════════════════════════════════════════════════════

def test_video_config_overlay_fields_persist():
    from video_config import VideoConfig, validate_and_fix

    cfg = VideoConfig(
        generate_subtitles=False,
        subtitle_style="news_clean",
        show_source_label=True,
        source_label_text="El Universal",
        cta_text="Síguenos",
        render_overlays=True,
    )
    d = cfg.to_options_dict()
    cfg2 = VideoConfig.from_options_dict(d)
    assert cfg2.generate_subtitles is False
    assert cfg2.subtitle_style == "news_clean"
    assert cfg2.source_label_text == "El Universal"
    assert cfg2.cta_text == "Síguenos"
    assert cfg2.render_overlays is True


# ══════════════════════════════════════════════════════════
# T13 — tiktok_kinetic style + alpha fade-in (Task 4)
# ══════════════════════════════════════════════════════════

def test_kinetic_style_adds_alpha_fadein():
    from overlay_renderer import build_drawtext_filter, OVERLAY_STYLES
    from overlay_model import OverlayItem
    from safe_zones import get_safe_zone
    assert "tiktok_kinetic" in OVERLAY_STYLES
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    ov = OverlayItem(scene_id="escena_1", scene_index=0, text="Gancho",
                     start_time=0.0, end_time=2.0, position="center",
                     style="tiktok_kinetic", font_size=72)
    result = build_drawtext_filter(ov, sz, "/tmp/font.ttf")
    assert "alpha=" in result


# ══════════════════════════════════════════════════════════
# T14 — generate_hook_words word-by-word cumulative (Task 5)
# ══════════════════════════════════════════════════════════

def test_generate_hook_words_cumulative():
    from subtitle_generator import generate_hook_words
    items = generate_hook_words("Playa cerrada en Tulum", "escena_1", 0, 6.0)
    # 4 palabras → 4 overlays acumulativos con starts crecientes
    assert len(items) == 4
    assert items[0].text == "PLAYA"
    assert items[-1].text == "PLAYA CERRADA EN TULUM"
    assert items[0].start_time < items[-1].start_time


# ══════════════════════════════════════════════════════════
# T15 — violates_safe_zone helper (Task 7)
# ══════════════════════════════════════════════════════════

def test_violates_safe_zone():
    from safe_zones import get_safe_zone, violates_safe_zone
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    # y dentro de banda segura → False
    assert violates_safe_zone(y=int(1920*0.55), font_size=64, line_count=1, sz=sz) is False
    # y pegado al fondo (zona caption) → True
    assert violates_safe_zone(y=1900, font_size=64, line_count=1, sz=sz) is True
