"""Tests for ElevenLabs branch in ReplicateOrchestrator._generate_single_audio.

All tests use skip_replicate=True or mocked synthesize_elevenlabs — no real API calls.
"""
import asyncio
import os
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock

import pytest

from replicate_orchestrator import ReplicateOrchestrator, ReplicateConfig


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def _make_orch(tmp_path, voice_model="elevenlabs", skip=True) -> ReplicateOrchestrator:
    cfg = ReplicateConfig(
        api_token="x",
        voice_model=voice_model,
        skip_replicate=skip,
    )
    orch = ReplicateOrchestrator(cfg)
    orch.output_dir = tmp_path
    return orch


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


def test_generate_single_audio_routes_to_elevenlabs_branch(tmp_path):
    """With voice_model='elevenlabs', _generate_single_audio calls the elevenlabs method."""
    orch = _make_orch(tmp_path)

    # We verify routing by patching the elevenlabs method and asserting it's called
    with patch.object(
        orch,
        "_generate_single_audio_elevenlabs",
        new=AsyncMock(return_value=str(tmp_path / "audio_1.mp3")),
    ) as mock_el:
        result = _run(orch._generate_single_audio("Texto de escena 1.", 0, {}))

    mock_el.assert_called_once()
    assert result.endswith(".mp3")


def test_generate_single_audio_does_not_route_to_minimax_directly(tmp_path):
    """When elevenlabs branch is used, minimax is NOT called as first choice."""
    orch = _make_orch(tmp_path)

    with patch.object(
        orch,
        "_generate_single_audio_elevenlabs",
        new=AsyncMock(return_value=str(tmp_path / "audio_1.mp3")),
    ), patch.object(
        orch,
        "_generate_single_audio_minimax",
        new=AsyncMock(return_value=str(tmp_path / "audio_1_mm.mp3")),
    ) as mock_mm:
        _run(orch._generate_single_audio("Texto.", 0, {}))

    mock_mm.assert_not_called()


# ---------------------------------------------------------------------------
# skip_replicate path
# ---------------------------------------------------------------------------


def test_elevenlabs_skip_replicate_returns_mock_path(tmp_path):
    """With skip_replicate=True, method returns a mock file path without calling the API."""
    orch = _make_orch(tmp_path, skip=True)

    # Patch env so key lookup doesn't fail
    with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fake", "ELEVENLABS_VOICE_ID": "fake-vid"}):
        result = _run(orch._generate_single_audio_elevenlabs("Texto.", 0, {}))

    p = Path(result)
    assert p.exists()
    assert "audio_1" in p.name


def test_elevenlabs_skip_replicate_does_not_call_synthesize(tmp_path):
    """With skip_replicate=True, synthesize_elevenlabs is never called."""
    orch = _make_orch(tmp_path, skip=True)

    with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fake", "ELEVENLABS_VOICE_ID": "fake-vid"}), \
         patch("replicate_orchestrator.synthesize_elevenlabs") as mock_synth:
        _run(orch._generate_single_audio_elevenlabs("Texto.", 0, {}))

    mock_synth.assert_not_called()


# ---------------------------------------------------------------------------
# Fallback on failure
# ---------------------------------------------------------------------------


def test_elevenlabs_falls_back_to_minimax_on_synthesize_error(tmp_path):
    """If synthesize_elevenlabs raises, method falls back to MiniMax (never breaks pipeline)."""
    orch = _make_orch(tmp_path, skip=False)

    mm_path = str(tmp_path / "audio_1_mm.mp3")

    with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fake", "ELEVENLABS_VOICE_ID": "fake-vid"}), \
         patch("replicate_orchestrator.synthesize_elevenlabs", side_effect=Exception("401: payment_issue")), \
         patch.object(
             orch,
             "_generate_single_audio_minimax",
             new=AsyncMock(return_value=mm_path),
         ) as mock_mm:
        result = _run(orch._generate_single_audio_elevenlabs("Texto.", 0, {}))

    mock_mm.assert_called_once()
    assert result == mm_path


def test_elevenlabs_falls_back_to_minimax_on_missing_api_key(tmp_path):
    """Missing ELEVENLABS_API_KEY → falls back to MiniMax."""
    orch = _make_orch(tmp_path, skip=False)

    mm_path = str(tmp_path / "audio_1_mm.mp3")
    env_without_key = {k: v for k, v in os.environ.items() if k not in ("ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID")}

    with patch.dict(os.environ, env_without_key, clear=True), \
         patch.object(
             orch,
             "_generate_single_audio_minimax",
             new=AsyncMock(return_value=mm_path),
         ) as mock_mm:
        result = _run(orch._generate_single_audio_elevenlabs("Texto.", 0, {}))

    mock_mm.assert_called_once()
    assert result == mm_path


def test_elevenlabs_voice_id_can_be_overridden_via_voice_params(tmp_path):
    """voice_params['voice_id'] overrides the env ELEVENLABS_VOICE_ID."""
    orch = _make_orch(tmp_path, skip=False)

    captured_voice_ids = []

    def fake_synthesize(text, api_key, voice_id, **kwargs) -> bytes:
        captured_voice_ids.append(voice_id)
        return b"\xff\xfb" + b"\x00" * 50

    with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "key", "ELEVENLABS_VOICE_ID": "default-vid"}), \
         patch("replicate_orchestrator.synthesize_elevenlabs", side_effect=fake_synthesize):
        _run(orch._generate_single_audio_elevenlabs("Texto.", 0, {"voice_id": "override-vid"}))

    assert captured_voice_ids == ["override-vid"]


def test_elevenlabs_records_spend(tmp_path):
    """Successful synthesis records spend for 'elevenlabs/multilingual_v2'."""
    orch = _make_orch(tmp_path, skip=False)

    with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "key", "ELEVENLABS_VOICE_ID": "vid"}), \
         patch("replicate_orchestrator.synthesize_elevenlabs", return_value=b"\xff\xfb" + b"\x00" * 50), \
         patch("replicate_orchestrator.record_spend") as mock_spend:
        _run(orch._generate_single_audio_elevenlabs("Texto.", 0, {}))

    mock_spend.assert_called_once()
    call_args = mock_spend.call_args
    assert "elevenlabs" in call_args.args[0]
