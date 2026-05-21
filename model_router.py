"""Model registry and router for the video generation pipeline.

Centralizes model IDs, cost estimates, and capability flags so that:
- Adding a new model (e.g. Seedance 2) requires only adding a registry entry.
- The pipeline selects models by profile name, not by raw Replicate ID.
- Cost estimates are shown to the user before generation starts.

ElevenLabs is registered as a stub — it will raise NotImplementedError until
ELEVENLABS_API_KEY is set and the integration is implemented.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class VideoModelSpec:
    replicate_id: str
    cost_per_scene_usd: float   # rough estimate
    supports_9_16: bool = True
    supports_16_9: bool = True
    max_duration_secs: int = 10
    supports_negative_prompt: bool = True
    supports_seed: bool = False
    supports_image_input: bool = True
    experimental: bool = False
    notes: str = ""


@dataclass
class AudioModelSpec:
    replicate_id: Optional[str]         # None = direct API (not Replicate)
    direct_api: Optional[str] = None    # "elevenlabs" etc.
    cost_per_scene_usd: float = 0.02
    cost_per_1k_chars_usd: float = 0.0  # ElevenLabs per-character pricing
    notes: str = ""


@dataclass
class ImageModelSpec:
    replicate_id: str
    cost_per_scene_usd: float = 0.055
    needs_control_image: bool = False
    notes: str = ""


# ---------- Registry ----------

VIDEO_MODELS: Dict[str, VideoModelSpec] = {
    "seedance-1-pro": VideoModelSpec(
        replicate_id="bytedance/seedance-1-pro",
        cost_per_scene_usd=0.25,
        supports_9_16=True,
        max_duration_secs=8,
        notes="Producción principal. Buena consistencia de personajes.",
    ),
    "seedance-2-pro": VideoModelSpec(
        replicate_id="bytedance/seedance-2.0",
        cost_per_scene_usd=0.40,
        supports_9_16=True,
        max_duration_secs=15,
        supports_seed=True,
        experimental=False,
        notes="Seedance 2.0 Official. $0.08-0.10/s. duration -1 to 15s, adaptive aspect_ratio, native audio, multimodal.",
    ),
    "veo-3-lite": VideoModelSpec(
        replicate_id="google/veo-3.1-lite",
        cost_per_scene_usd=0.40,
        supports_9_16=True,
        supports_16_9=True,
        max_duration_secs=8,
        supports_negative_prompt=False,
        supports_seed=True,
        supports_image_input=True,
        experimental=True,
        notes="Google Veo 3.1 lite — $0.05/s 720p, $0.08/s 1080p. Soporta i2v. Sin negative_prompt. Native audio.",
    ),
    "disabled": VideoModelSpec(
        replicate_id="",
        cost_per_scene_usd=0.0,
        supports_9_16=True,
        supports_16_9=True,
        notes="Sin video — solo imágenes FLUX. ~9× más barato.",
    ),
}

AUDIO_MODELS: Dict[str, AudioModelSpec] = {
    "minimax": AudioModelSpec(
        replicate_id="minimax/speech-02-hd",
        cost_per_scene_usd=0.02,
        notes="Producción principal. Maneja español bien con language_boost.",
    ),
    "gemini-tts": AudioModelSpec(
        replicate_id="google/gemini-3.1-flash-tts",
        cost_per_scene_usd=0.015,
        notes="Google Gemini 3.1 Flash TTS — alta naturalidad, español nativo. 71k runs, Official.",
    ),
    "elevenlabs": AudioModelSpec(
        replicate_id=None,
        direct_api="elevenlabs",
        cost_per_scene_usd=0.0,
        cost_per_1k_chars_usd=0.10,
        notes="Directo via httpx. eleven_multilingual_v2 ($0.10/1K chars). Flash v2_5: $0.05/1K.",
    ),
}

@dataclass
class MusicModelSpec:
    replicate_id: str
    cost_per_clip_usd: float = 0.05
    notes: str = ""


MUSIC_MODELS: Dict[str, MusicModelSpec] = {
    "minimax-music": MusicModelSpec(
        replicate_id="minimax/music-2.6",
        cost_per_clip_usd=0.05,
        notes="MiniMax Music 2.6 — generación de música de fondo procedural. 5.7k runs.",
    ),
}

IMAGE_MODELS: Dict[str, ImageModelSpec] = {
    "flux-pro": ImageModelSpec(
        replicate_id="black-forest-labs/flux-2-pro",
        cost_per_scene_usd=0.055,
        notes="FLUX.2 [pro] — texto a imagen. Slug: black-forest-labs/flux-2-pro.",
    ),
    "flux-canny-pro": ImageModelSpec(
        replicate_id="black-forest-labs/flux-canny-pro",
        cost_per_scene_usd=0.08,
        needs_control_image=True,
        notes="Control por imagen de referencia. Preserva composición de fotos reales.",
    ),
}


# ---------- Cost estimation ----------

def estimate_cost(
    scene_count: int,
    video_model: str = "seedance-2-pro",
    audio_model: str = "minimax",
    enable_lip_sync: bool = False,
    generate_cover: bool = True,
) -> Dict[str, float]:
    """Return a breakdown of estimated cost for one video.

    Costs are rough estimates based on Replicate pricing as of May 2026.
    Actual billing may differ — verify at replicate.com/account/billing.
    """
    vm = VIDEO_MODELS.get(video_model, VIDEO_MODELS["seedance-1-pro"])
    am = AUDIO_MODELS.get(audio_model, AUDIO_MODELS["minimax"])

    # FLUX: anchor_camera uses portrait cache for scenes 1 & N → only event
    # scenes pay for FLUX. Rough: 1/3 of scenes use canny (has ref image).
    flux_scenes = max(1, scene_count - 2)   # approx event scenes
    flux_cost = flux_scenes * IMAGE_MODELS["flux-pro"].cost_per_scene_usd

    video_cost = scene_count * vm.cost_per_scene_usd
    audio_cost = scene_count * am.cost_per_scene_usd
    lipsync_cost = (2 * 0.05) if enable_lip_sync else 0.0   # ~2 anchor scenes
    cover_cost = IMAGE_MODELS["flux-pro"].cost_per_scene_usd if generate_cover else 0.0

    total = flux_cost + video_cost + audio_cost + lipsync_cost + cover_cost

    return {
        "flux_images": round(flux_cost, 3),
        "video_clips": round(video_cost, 3),
        "audio_tts": round(audio_cost, 3),
        "lip_sync": round(lipsync_cost, 3),
        "cover": round(cover_cost, 3),
        "total_usd": round(total, 3),
    }


def resolve_replicate_video_id(video_model: str) -> str:
    """Return the Replicate model ID for the given video_model key."""
    spec = VIDEO_MODELS.get(video_model)
    if not spec or not spec.replicate_id:
        raise ValueError(
            f"video_model={video_model!r} has no Replicate ID. "
            "Use 'disabled' to skip video generation entirely."
        )
    return spec.replicate_id


# ElevenLabs per-model pricing ($/1K chars)
_ELEVENLABS_COST_PER_1K = {
    "eleven_multilingual_v2": 0.10,
    "eleven_flash_v2_5": 0.05,
    "eleven_turbo_v2_5": 0.05,  # deprecated alias for flash
}


def estimate_tts_cost(
    text: str,
    provider: str = "elevenlabs",
    model: Optional[str] = None,
    scene_count: int = 1,
) -> float:
    """Estimate TTS cost in USD.

    ElevenLabs: per-character pricing ($/1K chars).
    MiniMax: per-scene pricing ($/scene).

    Args:
        text: Text to synthesize (character count used for ElevenLabs).
        provider: "elevenlabs" or "minimax".
        model: ElevenLabs model ID. Default: eleven_multilingual_v2.
        scene_count: Number of scenes (MiniMax only).

    Returns:
        Estimated cost in USD.
    """
    if provider == "elevenlabs":
        rate = _ELEVENLABS_COST_PER_1K.get(
            model or "eleven_multilingual_v2",
            0.10,
        )
        return len(text) / 1000 * rate
    if provider == "minimax":
        spec = AUDIO_MODELS.get("minimax")
        cost_per_scene = spec.cost_per_scene_usd if spec else 0.02
        return scene_count * cost_per_scene
    return 0.0
