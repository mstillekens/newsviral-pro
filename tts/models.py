# tts/models.py
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Optional


@dataclass
class VoiceConfig:
    voice_id: str
    model_id: str
    stability: float
    similarity_boost: float
    style: float
    use_speaker_boost: bool
    output_format: str

    def to_api_dict(self) -> dict:
        return {
            "model_id": self.model_id,
            "voice_settings": {
                "stability": self.stability,
                "similarity_boost": self.similarity_boost,
                "style": self.style,
                "use_speaker_boost": self.use_speaker_boost,
            },
        }


@dataclass
class AudioTrack:
    path: str
    duration_s: float
    request_id: str = ""


@dataclass
class WordTimestamp:
    word: str
    start_s: float
    end_s: float
    confidence: float = 1.0


@dataclass
class SceneSegment:
    scene_idx: int
    start_s: float
    end_s: float
    confidence: float = 1.0


def load_voice_config(config_path: str) -> VoiceConfig:
    """Load VoiceConfig from JSON; env vars override individual fields."""
    with open(config_path) as f:
        cfg = json.load(f)

    el = cfg.get("elevenlabs", {})
    vs = el.get("voice_settings", {})

    return VoiceConfig(
        voice_id=os.environ.get("ELEVENLABS_VOICE_ID") or el.get("voice_id", ""),
        model_id=os.environ.get("ELEVENLABS_MODEL_ID") or el.get("model_id", "eleven_multilingual_v2"),
        output_format=os.environ.get("ELEVENLABS_OUTPUT_FORMAT") or el.get("output_format", "mp3_44100_192"),
        stability=vs.get("stability", 0.65),
        similarity_boost=vs.get("similarity_boost", 0.80),
        style=vs.get("style", 0.20),
        use_speaker_boost=vs.get("use_speaker_boost", True),
    )
