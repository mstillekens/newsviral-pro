"""Verifies orchestrate_parallel uses generate_audio_v2 (1 ElevenLabs call per job)."""
import asyncio
import os
import pytest
from unittest.mock import AsyncMock, patch

from replicate_orchestrator import ReplicateConfig, ReplicateOrchestrator


def _make_orchestrator(tmp_path) -> ReplicateOrchestrator:
    config = ReplicateConfig(api_token="test-token", skip_replicate=True)
    orch = ReplicateOrchestrator(config)
    orch.output_dir = tmp_path
    return orch


@pytest.mark.asyncio
async def test_orchestrator_calls_generate_audio_v2_with_continuous_narration(
    monkeypatch, tmp_path
):
    """generate_audio_v2 is called with continuous_narration when ElevenLabs configured."""
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test_key")
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "test_voice")
    monkeypatch.setenv("SKIP_REPLICATE", "true")

    mock_audio_result = {
        "escena_1": str(tmp_path / "escena_1.mp3"),
        "escena_2": str(tmp_path / "escena_2.mp3"),
    }
    for path in mock_audio_result.values():
        open(path, "wb").close()

    captured_calls = []

    async def mock_generate_v2(**kwargs):
        captured_calls.append(kwargs)
        return mock_audio_result

    with patch("replicate_orchestrator.generate_audio_v2", new=mock_generate_v2):
        orch = _make_orchestrator(tmp_path)
        result = await orch.generate_audio_batch(
            scripts=["texto escena uno", "texto escena dos"],
            voice_params={},
            emotions=["neutral", "neutral"],
            continuous_narration="texto escena uno texto escena dos",
            scene_boundaries=["texto escena uno", "texto escena dos"],
        )

    assert len(captured_calls) == 1
    assert captured_calls[0]["continuous_narration"] == "texto escena uno texto escena dos"
    assert captured_calls[0]["scene_boundaries"] == ["texto escena uno", "texto escena dos"]
    assert result == mock_audio_result


@pytest.mark.asyncio
async def test_tts_call_count_invariant_is_1(monkeypatch, tmp_path):
    """The tts_call_count invariant: exactly 1 call to generate_audio_v2 per job."""
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test_key")

    mock_result = {"escena_1": str(tmp_path / "e1.mp3")}
    open(mock_result["escena_1"], "wb").close()

    call_count = [0]

    async def counting_generate(**kwargs):
        call_count[0] += 1
        return mock_result

    with patch("replicate_orchestrator.generate_audio_v2", new=counting_generate):
        orch = _make_orchestrator(tmp_path)
        await orch.generate_audio_batch(
            scripts=["texto"],
            voice_params={},
            continuous_narration="texto",
            scene_boundaries=["texto"],
        )

    assert call_count[0] == 1, f"Expected 1 TTS call, got {call_count[0]}"
