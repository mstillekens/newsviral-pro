"""Tests for model constraints — VideoModelSpec fields and cross-model validators."""
import pytest

from model_router import VIDEO_MODELS, VideoModelSpec
from video_config import VideoConfig, validate_and_fix, ValidationError


# ---------- VideoModelSpec new fields ----------

def test_seedance_1_pro_has_no_experimental_flag():
    assert VIDEO_MODELS["seedance-1-pro"].experimental is False


def test_seedance_2_pro_is_not_experimental():
    # Seedance 2.0 is Official on Replicate (293k runs) — no longer experimental
    assert VIDEO_MODELS["seedance-2-pro"].experimental is False


def test_seedance_1_pro_supports_negative_prompt():
    assert VIDEO_MODELS["seedance-1-pro"].supports_negative_prompt is True


def test_disabled_has_no_replicate_id():
    assert VIDEO_MODELS["disabled"].replicate_id == ""


def test_seedance_1_pro_max_duration_8():
    assert VIDEO_MODELS["seedance-1-pro"].max_duration_secs == 8


def test_seedance_2_pro_max_duration_15():
    # Seedance 2.0 API supports duration -1 to 15 seconds
    assert VIDEO_MODELS["seedance-2-pro"].max_duration_secs == 15


def test_all_models_have_supports_9_16_flag():
    for key, spec in VIDEO_MODELS.items():
        assert hasattr(spec, "supports_9_16"), f"{key} missing supports_9_16"


# ---------- Cross-model duration validator ----------

def test_scene_duration_auto_fixed_to_model_max():
    """scene_duration_secs > model max → auto-fix to model max."""
    cfg = VideoConfig(video_model="seedance-1-pro", scene_duration_secs=15)
    validate_and_fix(cfg)
    assert cfg.scene_duration_secs == VIDEO_MODELS["seedance-1-pro"].max_duration_secs


def test_scene_duration_within_model_max_unchanged():
    cfg = VideoConfig(video_model="seedance-1-pro", scene_duration_secs=8)
    validate_and_fix(cfg)
    assert cfg.scene_duration_secs == 8


def test_scene_duration_auto_fixed_for_seedance1_from_seedance2():
    """Seedance 1 max is 8s — requesting 10 with seedance-1-pro should clamp to 8."""
    cfg = VideoConfig(video_model="seedance-1-pro", scene_duration_secs=10)
    validate_and_fix(cfg)
    assert cfg.scene_duration_secs == VIDEO_MODELS["seedance-1-pro"].max_duration_secs  # 8


def test_experimental_model_emits_warning(caplog):
    """Using veo-3-lite (experimental) logs a warning."""
    import logging
    cfg = VideoConfig(video_model="veo-3-lite", scene_duration_secs=8)
    with caplog.at_level(logging.WARNING, logger="video_config"):
        validate_and_fix(cfg)
    assert any("experimental" in r.message.lower() for r in caplog.records)


def test_non_experimental_model_no_experimental_warning(caplog):
    import logging
    cfg = VideoConfig(video_model="seedance-1-pro", scene_duration_secs=8)
    with caplog.at_level(logging.WARNING, logger="video_config"):
        validate_and_fix(cfg)
    assert not any("experimental" in r.message.lower() for r in caplog.records)


def test_disabled_model_duration_not_checked():
    """disabled model has no Seedance call — duration validator should not fire."""
    cfg = VideoConfig(video_model="disabled", scene_duration_secs=15, enable_video=False)
    validate_and_fix(cfg)
    # No exception; duration may be reset by scene_duration_range rule but not by model check
    assert cfg.video_model == "disabled"
