"""SceneMapper — asigna timestamps word-level a escenas.

Contrato público:
    SceneMapper(confidence_threshold=0.60)
    .map_scenes(timestamps, scene_texts, total_duration_s=None) -> List[SceneSegment]
    .needs_review: bool  — True si alguna escena tiene confianza < threshold

Algoritmo: cuenta palabras por escena (desde scene_texts), asigna los
timestamps correspondientes por índice. Fallback a división igual si
timestamps está vacío o tiene menos del 50% de las palabras esperadas.
"""
from __future__ import annotations

import logging
from typing import List, Optional

from .models import WordTimestamp, SceneSegment

logger = logging.getLogger(__name__)


class SceneMapper:
    def __init__(self, confidence_threshold: float = 0.60):
        self._threshold = confidence_threshold
        self.needs_review: bool = False

    def map_scenes(
        self,
        timestamps: List[WordTimestamp],
        scene_texts: List[str],
        total_duration_s: Optional[float] = None,
    ) -> List[SceneSegment]:
        """Asigna timestamps a escenas según word-count de cada scene_text.

        Args:
            timestamps: List of WordTimestamp from ForcedAligner.
            scene_texts: Text of each scene (same order as job scenes).
            total_duration_s: Total audio duration (used only for equal-split fallback).

        Returns:
            List of SceneSegment (one per scene).
        """
        self.needs_review = False

        n_scenes = len(scene_texts)
        if not n_scenes:
            return []

        # Fallback: equal split if no timestamps
        if not timestamps:
            logger.warning(
                "⚠️ SceneMapper: sin timestamps — usando división igual. "
                "El video puede tener cortes imprecisos."
            )
            return self._equal_split(n_scenes, total_duration_s or 0.0)

        word_counts = [len(t.split()) for t in scene_texts]
        total_expected = sum(word_counts)

        if len(timestamps) < total_expected * 0.5:
            logger.warning(
                f"⚠️ SceneMapper: sólo {len(timestamps)}/{total_expected} palabras "
                "alineadas — usando división igual."
            )
            return self._equal_split(
                n_scenes,
                total_duration_s or (timestamps[-1].end_s if timestamps else 0.0),
            )

        segments: List[SceneSegment] = []
        offset = 0

        for i, (text, wc) in enumerate(zip(scene_texts, word_counts)):
            end_offset = min(offset + wc, len(timestamps))
            scene_ts = timestamps[offset:end_offset]

            if not scene_ts:
                prev_end = segments[-1].end_s if segments else 0.0
                audio_end = timestamps[-1].end_s if timestamps else 0.0
                segments.append(
                    SceneSegment(
                        scene_idx=i,
                        start_s=prev_end,
                        end_s=audio_end,
                        confidence=0.0,
                    )
                )
            else:
                mean_conf = sum(t.confidence for t in scene_ts) / len(scene_ts)
                segments.append(
                    SceneSegment(
                        scene_idx=i,
                        start_s=scene_ts[0].start_s,
                        end_s=scene_ts[-1].end_s,
                        confidence=mean_conf,
                    )
                )

            offset = end_offset

        if any(seg.confidence < self._threshold for seg in segments):
            self.needs_review = True
            logger.warning(
                f"⚠️ SceneMapper: escenas con confianza < {self._threshold} → "
                "job marcado para revisión"
            )

        mean_total = sum(s.confidence for s in segments) / len(segments)
        logger.info(
            f"✅ SceneMapper: {len(segments)} segmentos — "
            f"confianza media: {mean_total:.2f} — "
            f"needs_review={self.needs_review}"
        )
        return segments

    def _equal_split(self, n_scenes: int, total_duration_s: float) -> List[SceneSegment]:
        """Fallback: divide audio into N equal parts."""
        step = total_duration_s / n_scenes if n_scenes else 0.0
        return [
            SceneSegment(
                scene_idx=i,
                start_s=i * step,
                end_s=(i + 1) * step,
                confidence=0.0,
            )
            for i in range(n_scenes)
        ]
