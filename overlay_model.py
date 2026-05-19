"""overlay_model.py — Data model for video text overlays.

Overlays are rendered in post-production by FFmpeg drawtext, never baked into
FLUX or Seedance prompts.  Each overlay belongs to a scene and is stored in
state.json["jobs"][job_id]["scenes"][scene_id]["overlays"] as a list of dicts.

The job-level aggregate (all scenes) is also persisted as
  video_output/artifacts/{job_id}/overlays.json
so it can be re-applied without recomposing from scratch.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

# ── Enum-style constants ──────────────────────────────────────────────────────

OVERLAY_TYPES = {
    "subtitle",       # narration subtitles (auto-generated from voiceover_text)
    "on_screen_text", # per-scene bold label (from scene.on_screen_text)
    "lower_third",    # newsroom-style lower-third
    "title_card",     # full-frame title (scene 1 open)
    "cta",            # call-to-action (last scene)
    "source_label",   # "Fuente: …" attribution
}

OVERLAY_POSITIONS = {
    "bottom_safe",   # below subtitle zone, above TikTok buttons
    "center",        # screen centre
    "top_safe",      # below TikTok profile area
    "lower_third",   # classic newsroom bar (lower 25%)
    "custom",        # explicit x/y via extra_params
}

OVERLAY_STYLES = {
    "tiktok_bold",   # large white + thick black border — TikTok default
    "news_clean",    # smaller white on semi-transparent box
    "cinematic",     # smaller white with soft shadow
    "minimal",       # plain white, no border
    "urgent",        # white on red box
}

OVERLAY_BACKGROUNDS = {"none", "shadow", "pill", "box", "gradient"}


# ── Dataclass ─────────────────────────────────────────────────────────────────

@dataclass
class OverlayItem:
    overlay_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    scene_id: str = ""
    scene_index: int = 0              # 0-based, for ordering in full-video timeline

    # Content
    type: str = "subtitle"
    text: str = ""

    # Timing (seconds within the scene clip, not the full video)
    start_time: float = 0.0
    end_time: float = 2.0

    # Layout
    position: str = "bottom_safe"
    style: str = "tiktok_bold"
    font_size: int = 64
    max_width_pct: float = 0.82       # fraction of canvas width
    safe_zone: bool = True
    background: str = "none"

    # State
    approved: bool = False
    locked: bool = False

    # Optional extras (custom x/y, box_color override, etc.)
    extra_params: Dict[str, Any] = field(default_factory=dict)

    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "OverlayItem":
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def duration(self) -> float:
        return max(0.0, self.end_time - self.start_time)

    def validate_timing(self, scene_duration: float) -> Optional[str]:
        """Return an error string if timing is invalid, else None."""
        if self.start_time < 0:
            return f"start_time {self.start_time} < 0"
        if self.end_time <= self.start_time:
            return f"end_time {self.end_time} <= start_time {self.start_time}"
        if self.end_time > scene_duration + 0.1:
            return f"end_time {self.end_time} exceeds scene duration {scene_duration}"
        return None


# ── Bag helpers ───────────────────────────────────────────────────────────────

def overlays_to_dicts(overlays: List[OverlayItem]) -> List[Dict[str, Any]]:
    return [o.to_dict() for o in overlays]


def overlays_from_dicts(lst: List[Dict[str, Any]]) -> List[OverlayItem]:
    return [OverlayItem.from_dict(d) for d in lst]


def overlays_for_scene(all_overlays: List[OverlayItem], scene_id: str) -> List[OverlayItem]:
    return [o for o in all_overlays if o.scene_id == scene_id]
