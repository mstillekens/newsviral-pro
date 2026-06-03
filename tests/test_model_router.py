"""Tests for ModelRouter registry, cost estimation and model resolution."""
import pytest

from model_router import (
    VIDEO_MODELS,
    AUDIO_MODELS,
    IMAGE_MODELS,
    estimate_cost,
    resolve_replicate_video_id,
)


# ---------- Registry presence ----------

def test_seedance_1_pro_in_registry():
    assert "seedance-1-pro" in VIDEO_MODELS
    assert VIDEO_MODELS["seedance-1-pro"].replicate_id


def test_disabled_in_registry():
    assert "disabled" in VIDEO_MODELS
    assert VIDEO_MODELS["disabled"].replicate_id == ""


def test_minimax_in_registry():
    assert "minimax" in AUDIO_MODELS
    assert AUDIO_MODELS["minimax"].replicate_id


def test_flux_pro_in_registry():
    assert "flux-pro" in IMAGE_MODELS
    assert IMAGE_MODELS["flux-pro"].replicate_id


# ---------- resolve_replicate_video_id ----------

def test_resolve_seedance_1_pro_returns_id():
    rid = resolve_replicate_video_id("seedance-1-pro")
    assert rid == "bytedance/seedance-1-pro"


def test_resolve_disabled_raises():
    with pytest.raises(ValueError, match="disabled"):
        resolve_replicate_video_id("disabled")


def test_resolve_unknown_model_raises():
    with pytest.raises((ValueError, KeyError)):
        resolve_replicate_video_id("nonexistent-model-xyz")


# ---------- estimate_cost ----------

def test_estimate_cost_zero_video_for_disabled():
    cost = estimate_cost(scene_count=3, video_model="disabled")
    assert cost["video_clips"] == 0.0


def test_estimate_cost_zero_lipsync_when_disabled():
    cost = estimate_cost(scene_count=3, enable_lip_sync=False)
    assert cost["lip_sync"] == 0.0


def test_estimate_cost_nonzero_lipsync_when_enabled():
    cost = estimate_cost(scene_count=3, enable_lip_sync=True)
    assert cost["lip_sync"] > 0.0


def test_estimate_cost_scales_with_scene_count():
    cost_3 = estimate_cost(scene_count=3, video_model="seedance-1-pro")
    cost_6 = estimate_cost(scene_count=6, video_model="seedance-1-pro")
    assert cost_6["video_clips"] > cost_3["video_clips"]
    assert cost_6["total_usd"] > cost_3["total_usd"]


def test_estimate_cost_no_cover_when_disabled():
    cost = estimate_cost(scene_count=3, generate_cover=False)
    assert cost["cover"] == 0.0


def test_estimate_cost_returns_all_keys():
    cost = estimate_cost(scene_count=3)
    for key in ("flux_images", "video_clips", "audio_tts", "lip_sync", "cover", "total_usd"):
        assert key in cost


def test_estimate_cost_total_is_sum_of_parts():
    cost = estimate_cost(scene_count=4, enable_lip_sync=True, generate_cover=True)
    parts = cost["flux_images"] + cost["video_clips"] + cost["audio_tts"] + cost["lip_sync"] + cost["cover"]
    assert abs(parts - cost["total_usd"]) < 0.001


def test_estimate_cost_seedance_2_more_expensive_than_1():
    if "seedance-2-pro" not in VIDEO_MODELS:
        pytest.skip("seedance-2-pro not in registry")
    cost_1 = estimate_cost(scene_count=3, video_model="seedance-1-pro")
    cost_2 = estimate_cost(scene_count=3, video_model="seedance-2-pro")
    assert cost_2["video_clips"] > cost_1["video_clips"]


# ---------- Provider routing ----------

def test_provider_routing():
    from model_router import resolve_video_provider, resolve_higgsfield_jst
    assert resolve_video_provider("higgsfield-seedance-2") == "higgsfield"
    assert resolve_video_provider("seedance-2-pro") == "replicate"
    assert resolve_video_provider("seedance-1-pro") == "replicate"
    assert resolve_higgsfield_jst("higgsfield-seedance-2") == "seedance_2_0"
