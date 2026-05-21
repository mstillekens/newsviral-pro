"""AudioSplitter — corta audio continuo en clips por escena usando pydub.

Contrato público:
    AudioSplitter(output_dir)
    .split(audio_path, segments) -> List[str]  # paths por escena

Los tiempos de SceneSegment están en segundos; pydub trabaja en milisegundos.
"""
from __future__ import annotations

import logging
import os
from typing import List

from .models import SceneSegment

logger = logging.getLogger(__name__)

try:
    from pydub import AudioSegment
except ImportError:  # pragma: no cover
    AudioSegment = None  # type: ignore


class AudioSplitter:
    def __init__(self, output_dir: str):
        if AudioSegment is None:
            raise RuntimeError(
                "pydub no está instalado. Instalar: pip install pydub"
            )
        self._output_dir = output_dir

    def split(self, audio_path: str, segments: List[SceneSegment]) -> List[str]:
        """Corta audio_path en segmentos y guarda en output_dir.

        Args:
            audio_path: Ruta al MP3 de la narración completa.
            segments: Lista de SceneSegment con start_s/end_s en segundos.

        Returns:
            Lista de rutas a los clips por escena (escena_1.mp3, escena_2.mp3, ...).
        """
        if not segments:
            return []

        os.makedirs(self._output_dir, exist_ok=True)
        audio = AudioSegment.from_mp3(audio_path)
        paths: List[str] = []

        for seg in segments:
            start_ms = int(seg.start_s * 1000)
            end_ms = int(seg.end_s * 1000)
            clip = audio[start_ms:end_ms]
            out_path = os.path.join(
                self._output_dir, f"escena_{seg.scene_idx + 1}.mp3"
            )
            clip.export(out_path, format="mp3", bitrate="192k")
            paths.append(out_path)
            logger.info(
                f"✂️ Escena {seg.scene_idx + 1}: "
                f"{seg.start_s:.2f}s → {seg.end_s:.2f}s "
                f"({end_ms - start_ms}ms) → {out_path}"
            )

        logger.info(f"✅ AudioSplitter: {len(paths)} clips en {self._output_dir}")
        return paths
