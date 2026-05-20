"""Tests for ElevenLabs TTS integration in ReplicateOrchestrator.

Covers:
- previous_request_ids chaining between scenes
- Fallback to MiniMax when first ElevenLabs call fails
- TTS_PROVIDER=minimax skips ElevenLabs completely
- Missing credentials fall back to MiniMax
- skip_replicate mock mode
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


def _fake_el_response(request_id: str, audio_bytes: bytes = b"FAKE_MP3") -> MagicMock:
    """Build a mock httpx.Response for an ElevenLabs TTS call."""
    resp = MagicMock()
    resp.content = audio_bytes
    resp.headers = {"request-id": request_id}
    resp.raise_for_status = MagicMock()
    return resp


# ---------------------------------------------------------------------------
# 1. previous_request_ids chaining
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_scene_2_receives_request_id_of_scene_1(tmp_path):
    """Escena 2 debe recibir el request_id de escena 1 en previous_request_ids."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    captured_payloads = []

    async def fake_post(url, json=None, headers=None):
        scene_num = len(captured_payloads) + 1
        captured_payloads.append(json or {})
        return _fake_el_response(request_id=f"req-{scene_num:04d}")

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(side_effect=fake_post)

    with patch("replicate_orchestrator.httpx.AsyncClient", return_value=mock_client):
        with patch.dict(os.environ, {
            "TTS_PROVIDER": "elevenlabs",
            "ELEVENLABS_API_KEY": "test-key",
            "ELEVENLABS_VOICE_ID": "test-voice",
        }):
            result = await orch.generate_audio_batch(
                scripts=["Escena uno.", "Escena dos.", "Escena tres."],
                voice_params={},
            )

    assert len(captured_payloads) == 3

    # Scene 1: no previous_request_ids
    assert "previous_request_ids" not in captured_payloads[0]

    # Scene 2: receives req-0001 from scene 1
    assert captured_payloads[1].get("previous_request_ids") == ["req-0001"]

    # Scene 3: receives req-0001 and req-0002
    assert captured_payloads[2].get("previous_request_ids") == ["req-0001", "req-0002"]


@pytest.mark.asyncio
async def test_scene_3_receives_request_ids_of_scenes_1_and_2(tmp_path):
    """Escena 3 con 5 escenas debe recibir los 3 IDs más recientes (max 3)."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    captured_prev_ids = []

    async def fake_post(url, json=None, headers=None):
        idx = len(captured_prev_ids)
        captured_prev_ids.append(json.get("previous_request_ids", []))
        return _fake_el_response(request_id=f"req-{idx:04d}")

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(side_effect=fake_post)

    with patch("replicate_orchestrator.httpx.AsyncClient", return_value=mock_client):
        with patch.dict(os.environ, {
            "TTS_PROVIDER": "elevenlabs",
            "ELEVENLABS_API_KEY": "test-key",
            "ELEVENLABS_VOICE_ID": "test-voice",
        }):
            await orch.generate_audio_batch(
                scripts=["S1", "S2", "S3", "S4", "S5"],
                voice_params={},
            )

    # Scene 4 (index 3): should have last 3 IDs = req-0000, req-0001, req-0002
    assert captured_prev_ids[3] == ["req-0000", "req-0001", "req-0002"]
    # Scene 5 (index 4): should have last 3 IDs = req-0001, req-0002, req-0003
    assert captured_prev_ids[4] == ["req-0001", "req-0002", "req-0003"]


# ---------------------------------------------------------------------------
# 2. Fallback to MiniMax when first ElevenLabs call fails
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fallback_to_minimax_when_first_elevenlabs_call_fails(tmp_path):
    """Si ElevenLabs falla en la primera escena, debe caer a MiniMax para todo."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    async def fake_post_fail(url, json=None, headers=None):
        raise Exception("ElevenLabs 500 Internal Server Error")

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(side_effect=fake_post_fail)

    minimax_calls = []

    async def fake_minimax(script, index, voice_params, emotion="auto"):
        minimax_calls.append(index)
        p = tmp_path / f"audio_{index+1}.mp3"
        p.write_bytes(b"MINIMAX_AUDIO")
        return str(p)

    with patch("replicate_orchestrator.httpx.AsyncClient", return_value=mock_client):
        with patch.object(orch, "_generate_single_audio", side_effect=fake_minimax):
            with patch.dict(os.environ, {
                "TTS_PROVIDER": "elevenlabs",
                "ELEVENLABS_API_KEY": "test-key",
                "ELEVENLABS_VOICE_ID": "test-voice",
            }):
                result = await orch.generate_audio_batch(
                    scripts=["S1", "S2", "S3"],
                    voice_params={},
                )

    # MiniMax should have been called for all 3 scenes
    assert sorted(minimax_calls) == [0, 1, 2]
    # All scenes present in result
    for key in ["escena_1", "escena_2", "escena_3"]:
        assert key in result
        assert result[key] != "SILENT"


# ---------------------------------------------------------------------------
# 3. TTS_PROVIDER=minimax skips ElevenLabs completely
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_tts_provider_minimax_skips_elevenlabs(tmp_path):
    """TTS_PROVIDER=minimax debe saltarse ElevenLabs y usar asyncio.gather."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    elevenlabs_called = []

    async def fake_post(url, json=None, headers=None):
        elevenlabs_called.append(url)
        return _fake_el_response("should-not-be-called")

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(side_effect=fake_post)

    minimax_calls = []

    async def fake_minimax(script, index, voice_params, emotion="auto"):
        minimax_calls.append(index)
        p = tmp_path / f"audio_{index+1}.mp3"
        p.write_bytes(b"MINIMAX")
        return str(p)

    with patch("replicate_orchestrator.httpx.AsyncClient", return_value=mock_client):
        with patch.object(orch, "_generate_single_audio", side_effect=fake_minimax):
            with patch.dict(os.environ, {
                "TTS_PROVIDER": "minimax",
                "ELEVENLABS_API_KEY": "test-key",
                "ELEVENLABS_VOICE_ID": "test-voice",
            }):
                result = await orch.generate_audio_batch(
                    scripts=["S1", "S2", "S3"],
                    voice_params={},
                )

    assert elevenlabs_called == [], "ElevenLabs should NOT be called when TTS_PROVIDER=minimax"
    assert sorted(minimax_calls) == [0, 1, 2]


# ---------------------------------------------------------------------------
# 4. Missing credentials fall back to MiniMax with warning
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_missing_elevenlabs_credentials_falls_back_to_minimax(tmp_path):
    """Sin ELEVENLABS_API_KEY o ELEVENLABS_VOICE_ID, debe caer a MiniMax."""
    orch = _make_orchestrator(skip_replicate=False)
    orch.output_dir = tmp_path

    minimax_calls = []

    async def fake_minimax(script, index, voice_params, emotion="auto"):
        minimax_calls.append(index)
        p = tmp_path / f"audio_{index+1}.mp3"
        p.write_bytes(b"MINIMAX")
        return str(p)

    with patch.object(orch, "_generate_single_audio", side_effect=fake_minimax):
        # TTS_PROVIDER=elevenlabs but no API key or voice ID
        env = {"TTS_PROVIDER": "elevenlabs"}
        env.pop("ELEVENLABS_API_KEY", None)
        env.pop("ELEVENLABS_VOICE_ID", None)

        with patch.dict(os.environ, env, clear=False):
            # Remove keys if set in environment
            os.environ.pop("ELEVENLABS_API_KEY", None)
            os.environ.pop("ELEVENLABS_VOICE_ID", None)

            result = await orch.generate_audio_batch(
                scripts=["S1", "S2"],
                voice_params={},
                emotions=["auto", "auto"],
            )

    assert sorted(minimax_calls) == [0, 1], "MiniMax must handle all scenes on missing creds"
    assert "escena_1" in result
    assert "escena_2" in result


# ---------------------------------------------------------------------------
# 5. skip_replicate mock mode returns mock paths and fake request IDs
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_skip_replicate_returns_mock_paths_and_request_ids(tmp_path):
    """skip_replicate=True debe devolver paths de mock y request IDs sintéticos."""
    orch = _make_orchestrator(skip_replicate=True)
    orch.output_dir = tmp_path

    with patch.dict(os.environ, {
        "TTS_PROVIDER": "elevenlabs",
        "ELEVENLABS_API_KEY": "test-key",
        "ELEVENLABS_VOICE_ID": "test-voice",
    }):
        result = await orch.generate_audio_batch(
            scripts=["S1", "S2", "S3"],
            voice_params={},
        )

    assert len(result) == 3
    for key in ["escena_1", "escena_2", "escena_3"]:
        assert key in result
        assert result[key] != "SILENT"
        assert "audio_" in result[key]
