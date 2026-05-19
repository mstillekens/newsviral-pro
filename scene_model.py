"""SceneState — per-scene data model for the video generation pipeline.

Each job in state.json["jobs"][job_id]["scenes"] is a list of SceneState dicts.
This module provides the dataclass + helpers to create, update, and serialize them.

Scene lifecycle:
    pending → generating_image → generating_video → generating_audio
            → composing → done
    (any step can transition to: failed)
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

VALID_SCENE_STATUSES = {
    "pending",
    "generating_image",
    "generating_video",
    "generating_audio",
    "composing",
    "done",
    "failed",
    "skipped",
    "needs_regen",
}


@dataclass
class SceneState:
    # Identity
    scene_id: str                        # e.g. "escena_1"
    scene_index: int                     # 0-based

    # Status
    status: str = "pending"              # see VALID_SCENE_STATUSES

    # Scene type (derived from narrative_mode + position)
    scene_type: str = "event"            # "anchor_open" | "event" | "anchor_close" | "broll"
    is_anchor_scene: bool = False

    # Configuration snapshot (for reproducibility)
    duration_secs_configured: int = 8
    duration_secs_actual: Optional[float] = None
    video_model: str = "seedance-1-pro"
    voice_model: str = "minimax"

    # Prompts (populated at script phase)
    visual_prompt: str = ""
    negative_prompt: str = ""
    motion_prompt: str = ""
    voiceover_text: str = ""
    on_screen_text: str = ""
    emotion: str = "neutral"

    # Outputs (populated progressively during generation)
    image_output_path: Optional[str] = None
    video_output_path: Optional[str] = None
    audio_output_path: Optional[str] = None
    composed_output_path: Optional[str] = None

    # Quality
    quality_score: Optional[float] = None   # 0-100, set by quality_scorer

    # Error handling
    error: Optional[str] = None
    fallback_used: Optional[str] = None     # e.g. "seedance-1-pro" if seedance-2 failed

    # Versioning / approval
    version: int = 1
    approved: bool = False
    locked: bool = False                    # locked scenes are not regenerated
    versions: List[Dict[str, Any]] = field(default_factory=list)  # version history

    # Overlays (populated by subtitle_generator after scene is done)
    overlays: List[Dict[str, Any]] = field(default_factory=list)  # list of OverlayItem dicts
    overlays_rendered_path: Optional[str] = None   # path to clip with overlays burned in

    # Timestamps
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "SceneState":
        known = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in d.items() if k in known}
        return cls(**filtered)

    def mark_status(self, status: str, error: Optional[str] = None) -> None:
        if status not in VALID_SCENE_STATUSES:
            logger.warning(f"Unknown scene status: {status!r}")
        self.status = status
        self.updated_at = datetime.now().isoformat()
        if error:
            self.error = error


# ---------- Helpers ----------

def build_scenes_from_script(
    scenes_dict: Dict[str, Any],
    narrative_mode: str = "anchor_camera",
    video_model: str = "seedance-1-pro",
    voice_model: str = "minimax",
    duration_secs: int = 8,
) -> List[SceneState]:
    """Convert a ScriptWriter scenes dict into a list of SceneState objects.

    The scenes_dict keys must be "escena_1", "escena_2", ... in order.
    """
    scene_ids = sorted(scenes_dict.keys())   # escena_1, escena_2, ...
    n = len(scene_ids)
    result: List[SceneState] = []

    for i, sid in enumerate(scene_ids):
        scene_data = scenes_dict[sid]
        # Determine scene type based on narrative_mode and position
        if narrative_mode == "voiceover_only":
            scene_type = "broll"
            is_anchor = False
        elif narrative_mode == "anchor_camera":
            if i == 0 or i == n - 1:
                scene_type = "anchor_open" if i == 0 else "anchor_close"
                is_anchor = True
            else:
                scene_type = "event"
                is_anchor = False
        elif narrative_mode == "hybrid_reportage":
            if i == 0 or i == n - 1:
                scene_type = "anchor_open" if i == 0 else "anchor_close"
                is_anchor = True
            else:
                scene_type = "broll"
                is_anchor = False
        else:
            scene_type = "event"
            is_anchor = False

        state = SceneState(
            scene_id=sid,
            scene_index=i,
            scene_type=scene_type,
            is_anchor_scene=is_anchor,
            duration_secs_configured=duration_secs,
            video_model=video_model,
            voice_model=voice_model,
            visual_prompt=scene_data.get("imagen_prompt", ""),
            motion_prompt=scene_data.get("motion_prompt", ""),
            voiceover_text=scene_data.get("audio_script", ""),
            emotion=scene_data.get("emotion", "neutral"),
        )
        result.append(state)

    return result


def scenes_to_state_dict(scenes: List[SceneState]) -> Dict[str, Any]:
    """Serialize scene list for storage in state.json."""
    return {s.scene_id: s.to_dict() for s in scenes}


def scenes_from_state_dict(d: Dict[str, Any]) -> List[SceneState]:
    """Reconstruct scene list from state.json["jobs"][jid]["scenes"]."""
    return [SceneState.from_dict(v) for v in d.values()]


def archive_current_version(scene: SceneState, notes: str = "") -> None:
    """Snapshot the current outputs into scene.versions before regeneration.

    Call this BEFORE overwriting outputs or bumping the version number so the
    previous generation is never lost.
    """
    snapshot = {
        "version": scene.version,
        "visual_prompt": scene.visual_prompt,
        "negative_prompt": scene.negative_prompt,
        "motion_prompt": scene.motion_prompt,
        "voiceover_text": scene.voiceover_text,
        "image_output_path": scene.image_output_path,
        "video_output_path": scene.video_output_path,
        "audio_output_path": scene.audio_output_path,
        "overlays_rendered_path": scene.overlays_rendered_path,
        "quality_score": scene.quality_score,
        "error": scene.error,
        "created_at": scene.updated_at,
        "notes": notes,
        "overlay_count": len(scene.overlays),
    }
    scene.versions.append(snapshot)


def bump_version(scene: SceneState) -> None:
    """Increment version counter and clear outputs, preserving history."""
    scene.version += 1
    scene.image_output_path = None
    scene.video_output_path = None
    scene.audio_output_path = None
    scene.composed_output_path = None
    scene.quality_score = None
    scene.error = None
    scene.fallback_used = None
    scene.approved = False
    scene.updated_at = datetime.now().isoformat()
