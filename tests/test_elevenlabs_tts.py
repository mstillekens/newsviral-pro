"""Tests for elevenlabs_tts.py — pure HTTP wrapper for ElevenLabs TTS.

All tests use mocked HTTP — no real API calls are made.
"""
import pytest
from unittest.mock import MagicMock, patch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_FAKE_MP3_BYTES = b"\xff\xfb\x90\x00" + b"\x00" * 100  # minimal fake mp3


def _make_response(status_code: int, content: bytes = b"") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.content = content
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        resp.raise_for_status.side_effect = Exception(
            f"HTTP {status_code}: payment_issue" if status_code == 401 else f"HTTP {status_code}"
        )
    return resp


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_synthesize_elevenlabs_returns_mp3_bytes():
    """Successful call returns the raw bytes from the response."""
    from elevenlabs_tts import synthesize_elevenlabs

    fake_resp = _make_response(200, _FAKE_MP3_BYTES)

    with patch("elevenlabs_tts.httpx.post", return_value=fake_resp) as mock_post:
        result = synthesize_elevenlabs(
            text="Hola, esto es una prueba.",
            api_key="test-key-123",
            voice_id="voice-abc",
        )

    assert result == _FAKE_MP3_BYTES
    mock_post.assert_called_once()
    call_kwargs = mock_post.call_args
    # URL must contain the voice_id
    assert "voice-abc" in call_kwargs.args[0]
    # xi-api-key header present
    assert call_kwargs.kwargs["headers"]["xi-api-key"] == "test-key-123"


def test_synthesize_elevenlabs_sends_correct_body():
    """Request body contains text, model_id, and voice_settings."""
    from elevenlabs_tts import synthesize_elevenlabs

    fake_resp = _make_response(200, _FAKE_MP3_BYTES)

    with patch("elevenlabs_tts.httpx.post", return_value=fake_resp) as mock_post:
        synthesize_elevenlabs(
            text="Texto de prueba",
            api_key="key",
            voice_id="vid",
            model_id="eleven_multilingual_v2",
            stability=0.6,
            similarity=0.85,
            style=0.2,
        )

    payload = mock_post.call_args.kwargs["json"]
    assert payload["text"] == "Texto de prueba"
    assert payload["model_id"] == "eleven_multilingual_v2"
    vs = payload["voice_settings"]
    assert vs["stability"] == 0.6
    assert vs["similarity_boost"] == 0.85
    assert vs["style"] == 0.2


def test_synthesize_elevenlabs_accept_header_is_audio_mpeg():
    """Accept header must be audio/mpeg so ElevenLabs returns mp3."""
    from elevenlabs_tts import synthesize_elevenlabs

    fake_resp = _make_response(200, _FAKE_MP3_BYTES)

    with patch("elevenlabs_tts.httpx.post", return_value=fake_resp) as mock_post:
        synthesize_elevenlabs(text="x", api_key="k", voice_id="v")

    headers = mock_post.call_args.kwargs["headers"]
    assert headers["Accept"] == "audio/mpeg"


# ---------------------------------------------------------------------------
# Error paths
# ---------------------------------------------------------------------------


def test_synthesize_elevenlabs_raises_on_401():
    """401 payment_issue → raises an exception (caller can fall back)."""
    from elevenlabs_tts import synthesize_elevenlabs

    fake_resp = _make_response(401)

    with patch("elevenlabs_tts.httpx.post", return_value=fake_resp):
        with pytest.raises(Exception):
            synthesize_elevenlabs(text="x", api_key="bad-key", voice_id="v")


def test_synthesize_elevenlabs_raises_on_500():
    """5xx server error → raises an exception."""
    from elevenlabs_tts import synthesize_elevenlabs

    fake_resp = _make_response(500)

    with patch("elevenlabs_tts.httpx.post", return_value=fake_resp):
        with pytest.raises(Exception):
            synthesize_elevenlabs(text="x", api_key="k", voice_id="v")


def test_synthesize_elevenlabs_default_model_is_multilingual_v2():
    """Default model_id is eleven_multilingual_v2 (good for Spanish)."""
    from elevenlabs_tts import synthesize_elevenlabs

    fake_resp = _make_response(200, _FAKE_MP3_BYTES)

    with patch("elevenlabs_tts.httpx.post", return_value=fake_resp) as mock_post:
        synthesize_elevenlabs(text="x", api_key="k", voice_id="v")

    payload = mock_post.call_args.kwargs["json"]
    assert payload["model_id"] == "eleven_multilingual_v2"
