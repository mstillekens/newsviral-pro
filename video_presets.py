"""video_presets.py — Operational presets for video generation.

Each preset is a named VideoConfig snapshot.  Presets:
- Encode best-practice defaults for a given use case.
- Are shown in the dashboard settings panel as a one-click option.
- Are snapshotted into job artifacts so you can reproduce the exact config later.

Usage:
    from video_presets import get_preset, PRESETS, apply_preset_to_settings
    cfg = get_preset("fast_test")
    names = list(PRESETS.keys())
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class VideoPreset:
    """Named configuration snapshot."""
    id: str
    name: str
    description: str
    emoji: str
    options: Dict[str, Any]   # matches VideoConfig.to_options_dict() keys
    # Cost guidance
    estimated_cost_usd_low: float = 0.0
    estimated_cost_usd_high: float = 0.0
    # Tags shown in dashboard chip row
    tags: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "emoji": self.emoji,
            "options": self.options,
            "estimated_cost_usd_low": self.estimated_cost_usd_low,
            "estimated_cost_usd_high": self.estimated_cost_usd_high,
            "tags": self.tags,
        }


PRESETS: Dict[str, VideoPreset] = {

    "fast_test": VideoPreset(
        id="fast_test",
        name="Fast Test",
        description="Sin Seedance ni música. Valida guión, overlays y compositor sin gasto en Replicate.",
        emoji="⚡",
        tags=["gratuito", "3 escenas", "sin video", "debug"],
        estimated_cost_usd_low=0.01,
        estimated_cost_usd_high=0.05,
        options={
            "platform": "tiktok",
            "vertical": True,
            "narrative_mode": "voiceover_only",
            "scene_count": 3,
            "scene_duration_secs": 5,
            "video_model": "disabled",
            "lipsync": False,
            "generate_cover": False,
            "generate_subtitles": True,
            "subtitle_style": "tiktok_bold",
            "show_source_label": False,
            "source_label_text": "",
            "cta_text": "",
            "render_overlays": True,
            "background_music_enabled": False,
            "music_style": "news",
            "ducking_enabled": True,
            "target_loudness_lufs": -16.0,
            "require_manual_approval": False,
            "quality_preset": "",
        },
    ),

    "tiktok_news_voiceover": VideoPreset(
        id="tiktok_news_voiceover",
        name="TikTok News Voiceover",
        description="Formato principal para noticiero TikTok. Voz en off, subtítulos, source label, CTA y música.",
        emoji="📰",
        tags=["producción", "5 escenas", "seedance", "música", "CTA"],
        estimated_cost_usd_low=1.50,
        estimated_cost_usd_high=2.50,
        options={
            "platform": "tiktok",
            "vertical": True,
            "narrative_mode": "voiceover_only",
            "scene_count": 5,
            "scene_duration_secs": 6,
            "video_model": "seedance-1-pro",
            "lipsync": False,
            "generate_cover": True,
            "generate_subtitles": True,
            "subtitle_style": "tiktok_bold",
            "show_source_label": True,
            "source_label_text": "",
            "cta_text": "Síguenos para más noticias claras",
            "render_overlays": True,
            "background_music_enabled": True,
            "music_style": "news",
            "ducking_enabled": True,
            "target_loudness_lufs": -16.0,
            "require_manual_approval": False,
            "quality_preset": "",
        },
    ),

    "tiktok_anchor_news": VideoPreset(
        id="tiktok_anchor_news",
        name="TikTok Anchor News",
        description="Ancla en cámara, 3 escenas con lip-sync. Formato clásico de noticiero con presentador.",
        emoji="🎙️",
        tags=["ancla", "lip-sync", "3 escenas", "seedance"],
        estimated_cost_usd_low=1.00,
        estimated_cost_usd_high=1.80,
        options={
            "platform": "tiktok",
            "vertical": True,
            "narrative_mode": "anchor_camera",
            "scene_count": 3,
            "scene_duration_secs": 8,
            "video_model": "seedance-1-pro",
            "lipsync": True,
            "generate_cover": True,
            "generate_subtitles": True,
            "subtitle_style": "news_clean",
            "show_source_label": True,
            "source_label_text": "",
            "cta_text": "",
            "render_overlays": True,
            "background_music_enabled": True,
            "music_style": "news",
            "ducking_enabled": True,
            "target_loudness_lufs": -16.0,
            "require_manual_approval": False,
            "quality_preset": "",
        },
    ),

    "cinematic_reportage": VideoPreset(
        id="cinematic_reportage",
        name="Cinematic Reportage",
        description="Reportaje narrativo y visual. 6 escenas, música cinemática, híbrido ancla + B-roll.",
        emoji="🎬",
        tags=["cinemático", "6 escenas", "híbrido", "música"],
        estimated_cost_usd_low=2.00,
        estimated_cost_usd_high=3.50,
        options={
            "platform": "tiktok",
            "vertical": True,
            "narrative_mode": "hybrid_reportage",
            "scene_count": 6,
            "scene_duration_secs": 8,
            "video_model": "seedance-1-pro",
            "lipsync": False,
            "generate_cover": True,
            "generate_subtitles": True,
            "subtitle_style": "cinematic",
            "show_source_label": True,
            "source_label_text": "",
            "cta_text": "",
            "render_overlays": True,
            "background_music_enabled": True,
            "music_style": "cinematic",
            "ducking_enabled": True,
            "target_loudness_lufs": -16.0,
            "require_manual_approval": False,
            "quality_preset": "",
        },
    ),

    "high_quality_publish": VideoPreset(
        id="high_quality_publish",
        name="High Quality Publish",
        description="Preset final de publicación. 6 escenas, revisión manual requerida, source label y música.",
        emoji="🏆",
        tags=["publicación", "6 escenas", "revisión manual", "alta calidad"],
        estimated_cost_usd_low=2.00,
        estimated_cost_usd_high=3.50,
        options={
            "platform": "tiktok",
            "vertical": True,
            "narrative_mode": "voiceover_only",
            "scene_count": 6,
            "scene_duration_secs": 6,
            "video_model": "seedance-1-pro",
            "lipsync": False,
            "generate_cover": True,
            "generate_subtitles": True,
            "subtitle_style": "tiktok_bold",
            "show_source_label": True,
            "source_label_text": "",
            "cta_text": "",
            "render_overlays": True,
            "background_music_enabled": True,
            "music_style": "news",
            "ducking_enabled": True,
            "target_loudness_lufs": -16.0,
            "require_manual_approval": True,
            "quality_preset": "high_quality",
        },
    ),
}

PRESET_ORDER = [
    "fast_test",
    "tiktok_news_voiceover",
    "tiktok_anchor_news",
    "cinematic_reportage",
    "high_quality_publish",
]


def get_preset(preset_id: str) -> Optional[VideoPreset]:
    """Return a preset by ID, or None if not found."""
    return PRESETS.get(preset_id)


def list_presets() -> List[VideoPreset]:
    """Return presets in display order."""
    return [PRESETS[pid] for pid in PRESET_ORDER if pid in PRESETS]


def apply_preset_to_settings(preset_id: str, current_settings: Dict[str, Any]) -> Dict[str, Any]:
    """Merge preset options into current settings dict.

    The preset overrides everything; the caller may layer additional
    per-session overrides on top (e.g. style) after calling this.
    Returns a new dict — does not mutate the input.
    """
    preset = get_preset(preset_id)
    if not preset:
        return dict(current_settings)
    merged = dict(current_settings)
    merged.update(preset.options)
    merged["applied_preset"] = preset_id
    return merged
