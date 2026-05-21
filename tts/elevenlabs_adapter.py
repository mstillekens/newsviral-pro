"""ElevenLabs TTS adapter — V2 Fase 1: UNA sola llamada por job.

Contrato público:
    ElevenLabsAdapter(api_key, output_dir)
    .generate_full_narration(text, voice_config) -> AudioTrack

La llamada usa el endpoint /v1/text-to-speech/{voice_id} con output_format
en la URL (no en el body). El audio se guarda en output_dir/narration_full.mp3.
"""
from __future__ import annotations

import os
import logging
from typing import Optional

import httpx

from .models import VoiceConfig, AudioTrack

logger = logging.getLogger(__name__)

_ELEVENLABS_API_BASE = "https://api.elevenlabs.io/v1"
_TIMEOUT_S = 120  # eleven_multilingual_v2 puede tardar hasta 30s para textos largos


class ElevenLabsAdapter:
    def __init__(self, api_key: str, output_dir: str):
        self._api_key = api_key
        self._output_dir = output_dir
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(_TIMEOUT_S),
            headers={
                "xi-api-key": api_key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg",
            },
        )

    def _build_url(self, voice_id: str, output_format: str = "mp3_44100_192") -> str:
        return (
            f"{_ELEVENLABS_API_BASE}/text-to-speech/{voice_id}"
            f"?output_format={output_format}"
            f"&with-timestamps=false"
        )

    def _build_payload(self, text: str, voice_config: VoiceConfig) -> dict:
        return {
            "text": text,
            "model_id": voice_config.model_id,
            "voice_settings": {
                "stability": voice_config.stability,
                "similarity_boost": voice_config.similarity_boost,
                "style": voice_config.style,
                "use_speaker_boost": voice_config.use_speaker_boost,
            },
        }

    async def generate_full_narration(
        self,
        text: str,
        voice_config: VoiceConfig,
        filename: Optional[str] = None,
    ) -> AudioTrack:
        """Genera audio continuo para toda la narración del job.

        Una sola llamada HTTP. Guarda el audio en output_dir.
        Lanza httpx.HTTPStatusError si ElevenLabs devuelve error HTTP.
        """
        if not filename:
            filename = "narration_full.mp3"

        os.makedirs(self._output_dir, exist_ok=True)
        output_path = os.path.join(self._output_dir, filename)

        url = self._build_url(voice_config.voice_id, voice_config.output_format)
        payload = self._build_payload(text, voice_config)

        logger.info(
            f"🎤 ElevenLabs TTS — 1 llamada — "
            f"model={voice_config.model_id} voice={voice_config.voice_id} "
            f"chars={len(text)}"
        )

        response = await self._client.post(url, json=payload)
        response.raise_for_status()

        audio_bytes = response.content
        with open(output_path, "wb") as f:
            f.write(audio_bytes)

        request_id = response.headers.get("request-id", "")
        # Estimate duration: ~150 words/min for Spanish narration → ~0.4s/word
        word_count = len(text.split())
        estimated_duration = word_count * 0.4

        logger.info(
            f"✅ ElevenLabs OK — {len(audio_bytes)/1024:.1f}KB — "
            f"~{estimated_duration:.1f}s — request_id={request_id}"
        )

        return AudioTrack(
            path=output_path,
            duration_s=estimated_duration,
            request_id=request_id,
        )

    async def close(self):
        await self._client.aclose()
