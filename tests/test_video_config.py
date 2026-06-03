"""Tests for VideoConfig schema, serialization and validation rules."""
import pytest

from video_config import (
    VideoConfig,
    ValidationError,
    validate_and_fix,
    validate_style,
    truncate_cover_text,
)


# ---------- Serialization ----------

def test_platform_serializes_round_trip():
    cfg = VideoConfig(platform="youtube", vertical=False)
    restored = VideoConfig.from_options_dict(cfg.to_options_dict())
    assert restored.platform == "youtube"
    assert restored.vertical is False


def test_all_fields_survive_round_trip():
    cfg = VideoConfig(
        narrative_mode="voiceover_only",
        style="retro_noir",
        platform="reels",
        vertical=True,
        scene_count=5,
        scene_duration_secs=10,
        voice_model="minimax",
        voice_id="custom_voice",
        video_model="disabled",
        enable_video=False,
        enable_lip_sync=False,
        generate_cover=False,
    )
    restored = VideoConfig.from_options_dict(cfg.to_options_dict())
    assert restored.narrative_mode == "voiceover_only"
    assert restored.style == "retro_noir"
    assert restored.platform == "reels"
    assert restored.vertical is True
    assert restored.scene_count == 5
    assert restored.scene_duration_secs == 10
    assert restored.voice_id == "custom_voice"
    assert restored.video_model == "disabled"
    assert restored.enable_video is False
    assert restored.generate_cover is False


def test_video_aspect_ratio_derived_from_vertical():
    assert VideoConfig(vertical=True).video_aspect_ratio == "9:16"
    assert VideoConfig(vertical=False).video_aspect_ratio == "16:9"


# ---------- ElevenLabs block ----------

def test_elevenlabs_blocks_validation():
    cfg = VideoConfig(voice_model="elevenlabs")
    with pytest.raises(ValidationError) as exc_info:
        validate_and_fix(cfg)
    assert "ElevenLabs" in str(exc_info.value)
    assert "elevenlabs_not_implemented" in str(exc_info.value)


def test_minimax_passes_validation():
    cfg = VideoConfig(voice_model="minimax")
    result = validate_and_fix(cfg)
    assert result.voice_model == "minimax"


# ---------- Platform / vertical validators ----------

def test_tiktok_auto_fixes_to_vertical():
    cfg = VideoConfig(platform="tiktok", vertical=False)
    validate_and_fix(cfg)
    assert cfg.vertical is True


def test_reels_auto_fixes_to_vertical():
    cfg = VideoConfig(platform="reels", vertical=False)
    validate_and_fix(cfg)
    assert cfg.vertical is True


def test_youtube_auto_fixes_to_horizontal():
    cfg = VideoConfig(platform="youtube", vertical=True)
    validate_and_fix(cfg)
    assert cfg.vertical is False


# ---------- scene_count ----------

def test_scene_count_2_blocks():
    cfg = VideoConfig(scene_count=2)
    with pytest.raises(ValidationError):
        validate_and_fix(cfg)


def test_scene_count_9_blocks():
    cfg = VideoConfig(scene_count=9)
    with pytest.raises(ValidationError):
        validate_and_fix(cfg)


def test_scene_count_3_ok():
    cfg = VideoConfig(scene_count=3)
    validate_and_fix(cfg)
    assert cfg.scene_count == 3


def test_scene_count_8_ok():
    cfg = VideoConfig(scene_count=8)
    validate_and_fix(cfg)
    assert cfg.scene_count == 8


# ---------- scene_duration_secs ----------

def test_scene_duration_range_auto_fixes_too_low():
    cfg = VideoConfig(scene_duration_secs=1)
    validate_and_fix(cfg)
    assert cfg.scene_duration_secs == 8


def test_scene_duration_range_auto_fixes_too_high():
    cfg = VideoConfig(scene_duration_secs=100)
    validate_and_fix(cfg)
    assert cfg.scene_duration_secs == 8


def test_scene_duration_8_ok():
    cfg = VideoConfig(scene_duration_secs=8)
    validate_and_fix(cfg)
    assert cfg.scene_duration_secs == 8


# ---------- disabled video_model ----------

def test_disabled_model_fixes_enable_video():
    cfg = VideoConfig(video_model="disabled", enable_video=True)
    validate_and_fix(cfg)
    assert cfg.enable_video is False


def test_disabled_model_fixes_lipsync():
    cfg = VideoConfig(video_model="disabled", enable_lip_sync=True)
    validate_and_fix(cfg)
    assert cfg.enable_lip_sync is False


# ---------- voiceover_only lipsync ----------

def test_voiceover_only_auto_fixes_lipsync():
    cfg = VideoConfig(narrative_mode="voiceover_only", enable_lip_sync=True)
    validate_and_fix(cfg)
    assert cfg.enable_lip_sync is False


# ---------- unknown model auto-fix ----------

def test_unknown_video_model_auto_fixes():
    cfg = VideoConfig(video_model="nonexistent-model-xyz")
    validate_and_fix(cfg)
    assert cfg.video_model == "seedance-2-pro"


def test_unknown_narrative_mode_auto_fixes():
    cfg = VideoConfig(narrative_mode="documentary_news")
    validate_and_fix(cfg)
    assert cfg.narrative_mode == "anchor_camera"


# ---------- validate_style ----------

def test_validate_style_known_passes():
    for style in ("documentary", "caricature", "comic_book", "retro_noir", "loonytunes"):
        validate_style(style)  # must not raise


def test_validate_style_unknown_raises():
    with pytest.raises(ValidationError):
        validate_style("watercolor_anime")


# ---------- truncate_cover_text ----------

def test_truncate_cover_text_under_limit():
    assert truncate_cover_text("Breaking news today") == "Breaking news today"


def test_truncate_cover_text_exactly_6():
    assert truncate_cover_text("one two three four five six") == "one two three four five six"


def test_truncate_cover_text_over_limit():
    result = truncate_cover_text("one two three four five six seven eight")
    assert result == "one two three four five six"
    assert len(result.split()) == 6


# ---------- VideoCompositor loudnorm helper ----------

def test_scene_duration_from_target():
    from video_config import scene_duration_from_target
    # 25s / 5 escenas = 5s/escena
    assert scene_duration_from_target(25, 5) == 5
    # clamp inferior 3s (escenas <3s degradan Seedance)
    assert scene_duration_from_target(12, 8) == 3
    # clamp superior 15s
    assert scene_duration_from_target(90, 3) == 15


def test_compositor_loudnorm_filter_uses_targets():
    from video_compositor import VideoCompositor
    c = VideoCompositor.__new__(VideoCompositor)  # bypass ffmpeg check
    c._lufs = -14.0
    c._tp = -1.5
    assert c._loudnorm() == "loudnorm=I=-14.0:TP=-1.5:LRA=11"


def test_truncate_cover_text_empty():
    assert truncate_cover_text("") == ""
