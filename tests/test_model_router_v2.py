"""Tests para model_router V2 — ElevenLabs costo per-char."""
import pytest
from model_router import estimate_tts_cost, AUDIO_MODELS


def test_elevenlabs_multilingual_cost_per_char():
    """ElevenLabs multilingual_v2 = $0.10/1K chars."""
    cost = estimate_tts_cost("A" * 500, provider="elevenlabs")
    assert cost == pytest.approx(0.05, rel=0.01)  # 500 chars × $0.10/1K = $0.05


def test_elevenlabs_flash_cost_per_char():
    """ElevenLabs flash_v2_5 = $0.05/1K chars."""
    cost = estimate_tts_cost("A" * 1000, provider="elevenlabs", model="eleven_flash_v2_5")
    assert cost == pytest.approx(0.05, rel=0.01)  # 1000 chars × $0.05/1K = $0.05


def test_minimax_cost_per_scene():
    """MiniMax = per scene, not per char."""
    cost = estimate_tts_cost("A" * 500, provider="minimax", scene_count=3)
    assert cost == pytest.approx(0.06, rel=0.01)  # 3 scenes × $0.02/scene = $0.06


def test_elevenlabs_in_audio_models_has_per_char_field():
    """AUDIO_MODELS elevenlabs entry has cost_per_1k_chars_usd populated."""
    el = AUDIO_MODELS.get("elevenlabs")
    assert el is not None
    assert el.cost_per_1k_chars_usd == pytest.approx(0.10)
    assert "STUB" not in el.notes
