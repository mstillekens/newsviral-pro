"""ElevenLabs TTS — pure HTTP wrapper.

No orchestrator dependencies. Use synthesize_elevenlabs() directly or via
the ReplicateOrchestrator when voice_model="elevenlabs".
"""
from __future__ import annotations

import httpx

_API_BASE = "https://api.elevenlabs.io/v1/text-to-speech"


def synthesize_elevenlabs(
    text: str,
    api_key: str,
    voice_id: str,
    model_id: str = "eleven_multilingual_v2",
    stability: float = 0.6,
    similarity: float = 0.85,
    style: float = 0.2,
    timeout: int = 60,
) -> bytes:
    """Synthesize *text* via ElevenLabs and return the raw MP3 bytes.

    Raises on any non-2xx response so the caller can fall back gracefully.

    Args:
        text: Text to synthesize (will be sent as-is; callers should truncate if needed).
        api_key: ElevenLabs API key (``xi-api-key`` header).
        voice_id: ElevenLabs voice ID.
        model_id: ElevenLabs model. Defaults to ``eleven_multilingual_v2`` (best for Spanish).
        stability: Voice stability (0–1). Higher = more consistent, less expressive.
        similarity: Similarity boost (0–1). Higher = closer to reference voice.
        style: Style exaggeration (0–1). Higher = more dramatic delivery.
        timeout: HTTP request timeout in seconds.

    Returns:
        Raw MP3 bytes.

    Raises:
        Exception: On HTTP error (e.g. 401 billing issue, 422 bad params, 5xx).
    """
    url = f"{_API_BASE}/{voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    payload = {
        "text": text,
        "model_id": model_id,
        "voice_settings": {
            "stability": stability,
            "similarity_boost": similarity,
            "style": style,
        },
    }
    response = httpx.post(url, headers=headers, json=payload, timeout=timeout)
    response.raise_for_status()
    return response.content
