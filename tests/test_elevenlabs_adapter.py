"""Tests para ElevenLabsAdapter — 1 llamada HTTP por job completo."""
import asyncio
import os
import pytest
import httpx
from unittest.mock import AsyncMock, patch, MagicMock
from tts.models import VoiceConfig, AudioTrack
from tts.elevenlabs_adapter import ElevenLabsAdapter


MOCK_VOICE_CONFIG = VoiceConfig(
    voice_id="80lPKtzJMPh1vjYMUgwe",
    model_id="eleven_multilingual_v2",
    stability=0.65,
    similarity_boost=0.80,
    style=0.20,
    use_speaker_boost=True,
    output_format="mp3_44100_192",
)

SAMPLE_TEXT = "Buenos días desde Cancún. Hoy el gobernador anunció nuevas medidas."


def test_adapter_builds_correct_url():
    adapter = ElevenLabsAdapter(api_key="test_key", output_dir="/tmp")
    url = adapter._build_url(MOCK_VOICE_CONFIG.voice_id)
    assert "v1/text-to-speech" in url
    assert MOCK_VOICE_CONFIG.voice_id in url
    assert "with-timestamps" in url


def test_adapter_builds_correct_payload():
    adapter = ElevenLabsAdapter(api_key="test_key", output_dir="/tmp")
    payload = adapter._build_payload(SAMPLE_TEXT, MOCK_VOICE_CONFIG)
    assert payload["text"] == SAMPLE_TEXT
    assert payload["model_id"] == "eleven_multilingual_v2"
    assert payload["voice_settings"]["stability"] == 0.65
    assert "output_format" not in payload  # output_format goes in URL, not body


def test_adapter_output_format_in_url():
    adapter = ElevenLabsAdapter(api_key="test_key", output_dir="/tmp")
    url = adapter._build_url(MOCK_VOICE_CONFIG.voice_id, output_format="mp3_44100_192")
    assert "output_format=mp3_44100_192" in url


@pytest.mark.asyncio
async def test_generate_full_narration_success(tmp_path):
    """Verifica que 1 llamada HTTP retorna AudioTrack con path válido."""
    adapter = ElevenLabsAdapter(api_key="test_key", output_dir=str(tmp_path))

    fake_audio = b"\xff\xfb\x90\x00" * 1000  # fake MP3 bytes

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.content = fake_audio
    mock_response.headers = {"request-id": "req_test_123"}
    mock_response.raise_for_status = MagicMock()

    with patch.object(adapter._client, "post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        track = await adapter.generate_full_narration(SAMPLE_TEXT, MOCK_VOICE_CONFIG)

    assert isinstance(track, AudioTrack)
    assert track.path.endswith(".mp3")
    assert os.path.exists(track.path)
    assert os.path.getsize(track.path) > 0
    assert track.request_id == "req_test_123"
    # Verificar que fue UNA sola llamada
    assert mock_post.call_count == 1


@pytest.mark.asyncio
async def test_generate_full_narration_http_error(tmp_path):
    """HTTPStatusError debe propagarse como excepción."""
    adapter = ElevenLabsAdapter(api_key="test_key", output_dir=str(tmp_path))

    mock_response = MagicMock()
    mock_response.status_code = 429
    mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
        "Rate limited", request=MagicMock(), response=mock_response
    )

    with patch.object(adapter._client, "post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        with pytest.raises(httpx.HTTPStatusError):
            await adapter.generate_full_narration(SAMPLE_TEXT, MOCK_VOICE_CONFIG)
