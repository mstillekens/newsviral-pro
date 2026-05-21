# tts/__init__.py
"""Premium TTS module — V2 Fase 1.

Public API:
    generate_audio_v2(continuous_narration, scene_boundaries, audio_scripts,
                      output_dir, ...) -> Dict[str, str]

ElevenLabs path: 1 HTTP call → forced alignment → split by scene
MiniMax path: N parallel calls (legacy fallback)
Both return {"escena_1": path, "escena_2": path, ...}
"""
from __future__ import annotations

import json
import logging
import os
from typing import Dict, List, Optional

from .models import VoiceConfig, AudioTrack, WordTimestamp, SceneSegment, load_voice_config

logger = logging.getLogger(__name__)

__all__ = [
    "VoiceConfig", "AudioTrack", "WordTimestamp", "SceneSegment",
    "load_voice_config", "generate_audio_v2",
]

_DEFAULT_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config", "tts_config.json"
)


async def generate_audio_v2(
    continuous_narration: str,
    scene_boundaries: List[str],
    audio_scripts: List[str],
    output_dir: str,
    voice_params: Optional[Dict] = None,
    emotions: Optional[List[str]] = None,
    api_key: Optional[str] = None,
    provider: Optional[str] = None,
    config_path: Optional[str] = None,
) -> Dict[str, str]:
    """Generates TTS audio for a job — unified V2 interface.

    ElevenLabs (TTS_PROVIDER=elevenlabs, ELEVENLABS_API_KEY set):
        1 HTTP call → forced alignment (whisper-timestamped) → split per scene.

    MiniMax (fallback):
        N parallel calls, one per scene (legacy behavior).

    Args:
        continuous_narration: Full joined text for 1-call TTS.
        scene_boundaries: List of per-scene texts (for SceneMapper).
        audio_scripts: List of per-scene texts (for MiniMax fallback).
        output_dir: Directory to save audio files.
        voice_params: MiniMax voice params (ignored in ElevenLabs path).
        emotions: Per-scene emotion list (MiniMax only).
        api_key: ElevenLabs API key. Default: ELEVENLABS_API_KEY env.
        provider: "elevenlabs" or "minimax". Default: TTS_PROVIDER env or "elevenlabs".
        config_path: Path to config/tts_config.json. Default: auto-detected.

    Returns:
        Dict like {"escena_1": "/path/audio.mp3", ...}
        "SILENT" as value means that scene failed.
    """
    effective_provider = (provider or os.environ.get("TTS_PROVIDER", "elevenlabs")).lower()

    if effective_provider == "elevenlabs":
        key = api_key or os.environ.get("ELEVENLABS_API_KEY", "")
        if not key:
            logger.warning(
                "⚠️ TTS_PROVIDER=elevenlabs pero ELEVENLABS_API_KEY no configurado — "
                "fallback a MiniMax"
            )
            effective_provider = "minimax"

    if effective_provider == "elevenlabs":
        return await _generate_elevenlabs_v2(
            continuous_narration=continuous_narration,
            scene_boundaries=scene_boundaries,
            output_dir=output_dir,
            api_key=api_key,
            config_path=config_path or _DEFAULT_CONFIG_PATH,
        )

    from .minimax_adapter import generate_minimax_audio_batch
    return await generate_minimax_audio_batch(
        scripts=audio_scripts,
        voice_params=voice_params or {},
        emotions=emotions,
        output_dir=output_dir,
    )


async def _generate_elevenlabs_v2(
    continuous_narration: str,
    scene_boundaries: List[str],
    output_dir: str,
    api_key: Optional[str],
    config_path: str,
) -> Dict[str, str]:
    """Full ElevenLabs pipeline: 1 call → alignment → split."""
    from .elevenlabs_adapter import ElevenLabsAdapter
    from .forced_aligner import ForcedAligner
    from .scene_mapper import SceneMapper
    from .audio_splitter import AudioSplitter

    # Load VoiceConfig
    cfg_path = config_path if os.path.exists(config_path) else _DEFAULT_CONFIG_PATH
    voice_config = load_voice_config(cfg_path)

    # Load alignment config
    with open(cfg_path) as f:
        raw_cfg = json.load(f)
    align_cfg = raw_cfg.get("alignment", {})
    model_size = align_cfg.get("model_size", "small")
    language = align_cfg.get("language", "es")
    confidence_threshold = float(align_cfg.get("confidence_threshold", 0.60))

    # Step 1: ONE TTS call
    effective_key = api_key or os.environ.get("ELEVENLABS_API_KEY", "")
    adapter = ElevenLabsAdapter(api_key=effective_key, output_dir=output_dir)
    try:
        track = await adapter.generate_full_narration(
            text=continuous_narration,
            voice_config=voice_config,
        )
    finally:
        await adapter.close()

    # Step 2: Forced alignment
    aligner = ForcedAligner(model_size=model_size, language=language)
    timestamps = aligner.align(track.path, continuous_narration)

    # Step 3: Scene mapping
    mapper = SceneMapper(confidence_threshold=confidence_threshold)
    segments = mapper.map_scenes(
        timestamps=timestamps,
        scene_texts=scene_boundaries,
        total_duration_s=track.duration_s,
    )

    # Step 4: Split
    splitter = AudioSplitter(output_dir=output_dir)
    scene_paths = splitter.split(track.path, segments)

    # Build return dict compatible with orchestrator
    result: Dict[str, str] = {}
    for i, path in enumerate(scene_paths):
        result[f"escena_{i + 1}"] = path

    # Fill missing scenes with SILENT
    for i in range(len(scene_boundaries)):
        if f"escena_{i + 1}" not in result:
            result[f"escena_{i + 1}"] = "SILENT"

    logger.info(
        f"✅ generate_audio_v2 (ElevenLabs): "
        f"{len(scene_paths)}/{len(scene_boundaries)} escenas — "
        f"needs_review={mapper.needs_review}"
    )
    return result
