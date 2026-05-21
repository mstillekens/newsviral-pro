# tts/minimax_adapter.py
"""MiniMax TTS adapter — thin wrapper for N-per-scene calls.

Used as fallback when TTS_PROVIDER != 'elevenlabs' or when ElevenLabs API key missing.
Delegates to the existing ReplicateOrchestrator._generate_single_audio() method.

Contrato:
    generate_minimax_audio_batch(scripts, voice_params, emotions, output_dir)
        -> Dict[str, str]  e.g. {"escena_1": "/path/audio.mp3", ...}
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


async def generate_minimax_audio_batch(
    scripts: List[str],
    voice_params: Dict,
    emotions: Optional[List[str]] = None,
    output_dir: Optional[str] = None,
) -> Dict[str, str]:
    """Genera audio por MiniMax — N llamadas paralelas, una por escena.

    Wrapper compatible con el retorno Dict[scene_key, path] que consume generate_audio_v2.
    Delega a ReplicateOrchestrator._generate_single_audio() para reutilizar
    la implementación existente sin duplicar código.

    Args:
        scripts: Lista de textos por escena.
        voice_params: Parámetros de voz MiniMax (voice_id, etc.).
        emotions: Lista de emociones por escena (default: "auto").
        output_dir: Directorio de salida para los archivos de audio.

    Returns:
        Dict como {"escena_1": "/path/audio.mp3", ...}
        "SILENT" como valor si esa escena falló.
    """
    from replicate_orchestrator import ReplicateOrchestrator, ReplicateConfig

    effective_output_dir = output_dir or "/tmp/tts_minimax"
    os.makedirs(effective_output_dir, exist_ok=True)

    api_token = os.environ.get("REPLICATE_API_TOKEN", "")
    skip = not api_token or os.environ.get("SKIP_REPLICATE", "false").lower() == "true"

    config = ReplicateConfig(
        api_token=api_token,
        skip_replicate=skip,
        voice_model="minimax",
    )
    orch = ReplicateOrchestrator(config)
    # Override output_dir to the caller-specified directory
    orch.output_dir = Path(effective_output_dir)
    orch.output_dir.mkdir(parents=True, exist_ok=True)

    emotions = emotions or ["auto"] * len(scripts)
    tasks = [
        orch._generate_single_audio(
            s, i, voice_params, emotions[i] if i < len(emotions) else "auto"
        )
        for i, s in enumerate(scripts)
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    out: Dict[str, str] = {}
    for i, r in enumerate(results):
        if isinstance(r, Exception):
            logger.error(f"❌ MiniMax audio escena_{i+1}: {r}")
            out[f"escena_{i+1}"] = "SILENT"
        else:
            out[f"escena_{i+1}"] = r

    n_ok = sum(1 for v in out.values() if v != "SILENT")
    logger.info(f"✅ MiniMax audio: {n_ok}/{len(scripts)} escenas OK")
    return out
