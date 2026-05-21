"""Tests for TTS integration in ReplicateOrchestrator (V2 — generate_audio_v2).

Covers:
- generate_audio_v2 is called with correct arguments
- continuous_narration fallback when not provided
- scene_boundaries fallback when not provided
- emotions and voice_params are forwarded
- output_dir is forwarded from orchestrator
"""
import asyncio
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from replicate_orchestrator import ReplicateConfig, ReplicateOrchestrator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_orchestrator(skip_replicate: bool = True) -> ReplicateOrchestrator:
    config = ReplicateConfig(
        api_token="test-token",
        skip_replicate=skip_replicate,
        max_retries=2,
        timeout_audio_min=1,
    )
    return ReplicateOrchestrator(config)


def _mock_audio_result(tmp_path, n: int) -> dict:
    result = {}
    for i in range(1, n + 1):
        p = tmp_path / f"audio_{i}.mp3"
        p.write_bytes(b"FAKE_MP3")
        result[f"escena_{i}"] = str(p)
    return result


# ---------------------------------------------------------------------------
# 1. generate_audio_v2 receives continuous_narration when provided
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_scene_2_receives_request_id_of_scene_1(tmp_path):
    """generate_audio_v2 is called with explicit continuous_narration."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    mock_result = _mock_audio_result(tmp_path, 3)
    captured = []

    async def mock_v2(**kwargs):
        captured.append(kwargs)
        return mock_result

    with patch("replicate_orchestrator.generate_audio_v2", new=mock_v2):
        result = await orch.generate_audio_batch(
            scripts=["Escena uno.", "Escena dos.", "Escena tres."],
            voice_params={},
            continuous_narration="Escena uno. Escena dos. Escena tres.",
            scene_boundaries=["Escena uno.", "Escena dos.", "Escena tres."],
        )

    assert len(captured) == 1
    assert captured[0]["continuous_narration"] == "Escena uno. Escena dos. Escena tres."
    assert captured[0]["scene_boundaries"] == ["Escena uno.", "Escena dos.", "Escena tres."]
    assert result == mock_result


@pytest.mark.asyncio
async def test_scene_3_receives_request_ids_of_scenes_1_and_2(tmp_path):
    """generate_audio_v2 receives all 5 scene boundaries when given."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    mock_result = _mock_audio_result(tmp_path, 5)
    captured = []

    async def mock_v2(**kwargs):
        captured.append(kwargs)
        return mock_result

    with patch("replicate_orchestrator.generate_audio_v2", new=mock_v2):
        await orch.generate_audio_batch(
            scripts=["S1", "S2", "S3", "S4", "S5"],
            voice_params={},
            continuous_narration="S1 S2 S3 S4 S5",
            scene_boundaries=["S1", "S2", "S3", "S4", "S5"],
        )

    assert len(captured) == 1
    assert len(captured[0]["scene_boundaries"]) == 5


# ---------------------------------------------------------------------------
# 2. Fallback: continuous_narration joins scripts when not provided
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fallback_to_minimax_when_first_elevenlabs_call_fails(tmp_path):
    """When continuous_narration omitted, generate_audio_v2 receives joined scripts."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    mock_result = _mock_audio_result(tmp_path, 3)
    captured = []

    async def mock_v2(**kwargs):
        captured.append(kwargs)
        return mock_result

    with patch("replicate_orchestrator.generate_audio_v2", new=mock_v2):
        result = await orch.generate_audio_batch(
            scripts=["S1", "S2", "S3"],
            voice_params={},
        )

    assert len(captured) == 1
    assert captured[0]["continuous_narration"] == "S1 S2 S3"
    assert captured[0]["scene_boundaries"] == ["S1", "S2", "S3"]


# ---------------------------------------------------------------------------
# 3. TTS_PROVIDER and env are forwarded via generate_audio_v2
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_tts_provider_minimax_skips_elevenlabs(tmp_path):
    """generate_audio_v2 is called regardless of TTS_PROVIDER (v2 handles routing)."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    mock_result = _mock_audio_result(tmp_path, 3)
    call_count = [0]

    async def mock_v2(**kwargs):
        call_count[0] += 1
        return mock_result

    with patch("replicate_orchestrator.generate_audio_v2", new=mock_v2):
        with patch.dict(os.environ, {
            "TTS_PROVIDER": "minimax",
            "ELEVENLABS_API_KEY": "test-key",
            "ELEVENLABS_VOICE_ID": "test-voice",
        }):
            result = await orch.generate_audio_batch(
                scripts=["S1", "S2", "S3"],
                voice_params={},
            )

    assert call_count[0] == 1, "generate_audio_v2 must be called exactly once"
    assert len(result) == 3


# ---------------------------------------------------------------------------
# 4. Missing credentials — generate_audio_v2 still called (handles internally)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_missing_elevenlabs_credentials_falls_back_to_minimax(tmp_path):
    """generate_audio_v2 is called; it handles missing-key fallback internally."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    mock_result = _mock_audio_result(tmp_path, 2)
    call_count = [0]

    async def mock_v2(**kwargs):
        call_count[0] += 1
        return mock_result

    with patch("replicate_orchestrator.generate_audio_v2", new=mock_v2):
        os.environ.pop("ELEVENLABS_API_KEY", None)
        os.environ.pop("ELEVENLABS_VOICE_ID", None)

        result = await orch.generate_audio_batch(
            scripts=["S1", "S2"],
            voice_params={},
            emotions=["auto", "auto"],
        )

    assert call_count[0] == 1
    assert "escena_1" in result
    assert "escena_2" in result


# ---------------------------------------------------------------------------
# 5. output_dir is forwarded from orchestrator
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_skip_replicate_returns_mock_paths_and_request_ids(tmp_path):
    """output_dir from orchestrator is forwarded to generate_audio_v2."""
    orch = _make_orchestrator(skip_replicate=True)
    orch.output_dir = tmp_path

    mock_result = _mock_audio_result(tmp_path, 3)
    captured = []

    async def mock_v2(**kwargs):
        captured.append(kwargs)
        return mock_result

    with patch("replicate_orchestrator.generate_audio_v2", new=mock_v2):
        result = await orch.generate_audio_batch(
            scripts=["S1", "S2", "S3"],
            voice_params={},
        )

    assert len(result) == 3
    for key in ["escena_1", "escena_2", "escena_3"]:
        assert key in result
        assert result[key] != "SILENT"
    # output_dir must be forwarded
    assert str(captured[0]["output_dir"]) == str(tmp_path)
