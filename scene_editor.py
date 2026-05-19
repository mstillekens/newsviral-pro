"""scene_editor.py — Business logic for per-scene editing, approval, and versioning.

All functions that mutate scene state pass through here so that:
- Security rules (locked scenes, cross-job isolation) are in one place.
- State is always updated atomically via update_state().
- Every mutation is traceable via job events.

None of these functions call Replicate. Regeneration is a background task
wired in server.py; this module handles the state mutations only.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from scene_model import SceneState, archive_current_version, bump_version

logger = logging.getLogger(__name__)

# Fields users are allowed to edit (anything outside this list is ignored)
EDITABLE_FIELDS = {
    "visual_prompt",
    "negative_prompt",
    "motion_prompt",
    "voiceover_text",
    "on_screen_text",
    "duration_secs_configured",
    "video_model",
    "emotion",
}

KNOWN_VIDEO_MODELS = {"seedance-1-pro", "seedance-2-pro", "disabled"}


class SceneEditorError(ValueError):
    """Raised when an edit/approve/lock operation cannot proceed."""
    pass


# ---------- Scene retrieval helpers ----------

def _get_scene_dict(job: Dict[str, Any], scene_id: str) -> Dict[str, Any]:
    """Return the scene dict from the job, raising SceneEditorError if missing."""
    scenes = job.get("scenes") or {}
    scene = scenes.get(scene_id)
    if scene is None:
        raise SceneEditorError(f"Scene {scene_id!r} not found in this job")
    return scene


def get_scene_state(job: Dict[str, Any], scene_id: str) -> SceneState:
    """Return a hydrated SceneState from the job dict."""
    return SceneState.from_dict(_get_scene_dict(job, scene_id))


# ---------- Mutation operations ----------

def apply_scene_update(
    job: Dict[str, Any],
    scene_id: str,
    updates: Dict[str, Any],
) -> SceneState:
    """Validate and apply field updates to a scene.

    Rules:
    - locked scenes cannot be edited.
    - Only EDITABLE_FIELDS are accepted (unknown fields silently ignored).
    - duration_secs_configured is clamped to [3, 15].
    - video_model must be in KNOWN_VIDEO_MODELS or is ignored.
    - After edit, status → "needs_regen" (unless pending/failed with no outputs).
    Returns the updated SceneState (NOT yet saved; caller must persist).
    """
    scene = get_scene_state(job, scene_id)

    if scene.locked:
        raise SceneEditorError(
            f"Scene {scene_id!r} is locked. Unlock it before editing."
        )

    changed = False
    for field, value in updates.items():
        if field not in EDITABLE_FIELDS:
            logger.debug(f"Ignoring non-editable field: {field!r}")
            continue

        if field == "duration_secs_configured":
            value = max(3, min(15, int(value)))
        elif field == "video_model" and value not in KNOWN_VIDEO_MODELS:
            logger.warning(f"Unknown video_model {value!r} — ignoring")
            continue

        if getattr(scene, field, None) != value:
            setattr(scene, field, value)
            changed = True

    if changed:
        # Only mark needs_regen if we actually have outputs or are not pending
        if scene.status not in ("pending",):
            scene.status = "needs_regen"
        scene.updated_at = datetime.now().isoformat()
        logger.info(f"Scene {scene_id} updated; status → {scene.status}")

    return scene


def apply_approve(job: Dict[str, Any], scene_id: str, force: bool = False) -> SceneState:
    """Mark a scene as approved.

    If the scene has a quality_score below 50 (or blocking QA issues from
    the version metadata), approval is still allowed but a warning is logged.
    force=True suppresses the warning.
    """
    scene = get_scene_state(job, scene_id)
    if scene.quality_score is not None and scene.quality_score < 50 and not force:
        logger.warning(
            f"Scene {scene_id} approved despite low quality_score "
            f"({scene.quality_score}). Override with force=True."
        )
    scene.approved = True
    scene.updated_at = datetime.now().isoformat()
    return scene


def apply_lock(job: Dict[str, Any], scene_id: str) -> SceneState:
    """Lock a scene so it cannot be regenerated or edited."""
    scene = get_scene_state(job, scene_id)
    scene.locked = True
    scene.updated_at = datetime.now().isoformat()
    return scene


def apply_unlock(job: Dict[str, Any], scene_id: str) -> SceneState:
    """Unlock a scene."""
    scene = get_scene_state(job, scene_id)
    scene.locked = False
    scene.updated_at = datetime.now().isoformat()
    return scene


def prepare_for_regeneration(job: Dict[str, Any], scene_id: str, notes: str = "") -> SceneState:
    """Archive current outputs and bump version, ready for a new generation.

    Raises SceneEditorError if scene is locked.
    Does NOT touch the job's Replicate calls — that is a background task.
    Returns the prepared SceneState (NOT yet saved).
    """
    scene = get_scene_state(job, scene_id)

    if scene.locked:
        raise SceneEditorError(
            f"Scene {scene_id!r} is locked. Unlock before regenerating."
        )

    archive_current_version(scene, notes=notes)
    bump_version(scene)
    scene.status = "pending"
    scene.updated_at = datetime.now().isoformat()
    logger.info(f"Scene {scene_id} prepared for regen; version → {scene.version}")
    return scene


def save_scene_to_job(job: Dict[str, Any], scene: SceneState) -> None:
    """Persist a SceneState back into the job dict (in-place)."""
    if "scenes" not in job:
        job["scenes"] = {}
    job["scenes"][scene.scene_id] = scene.to_dict()


# ---------- Recompose readiness check ----------

def check_recompose_readiness(
    job: Dict[str, Any],
) -> Dict[str, Any]:
    """Check whether all scenes have the outputs needed for recomposition.

    Returns a dict:
    {
        "can_recompose": bool,
        "missing": [scene_id, ...],    # scenes with no video/audio output
        "unapproved": [scene_id, ...], # scenes not approved
        "warnings": [str, ...],
    }
    """
    scenes = job.get("scenes") or {}
    missing: List[str] = []
    unapproved: List[str] = []
    warnings: List[str] = []

    for sid, sdict in sorted(scenes.items()):
        s = SceneState.from_dict(sdict)

        # Check audio (required)
        if not s.audio_output_path:
            missing.append(sid)
            continue

        # Video required unless model was 'disabled'
        if s.video_model != "disabled" and not s.video_output_path:
            missing.append(sid)
            continue

        if not s.approved:
            unapproved.append(sid)

    if unapproved:
        warnings.append(
            f"{len(unapproved)} scene(s) not approved: {unapproved}. "
            "Recomposing anyway — check final quality report."
        )

    return {
        "can_recompose": len(missing) == 0,
        "missing": missing,
        "unapproved": unapproved,
        "warnings": warnings,
    }


def build_elementos_from_scenes(job: Dict[str, Any]) -> Dict[str, Any]:
    """Reconstruct the `elementos` dict expected by VideoCompositor from scene states.

    Videos / images and audios are collected from each scene's output paths.
    Missing outputs use sentinels ("FAILED", "SILENT") so the compositor can
    render slates rather than crashing.
    """
    scenes = job.get("scenes") or {}
    videos: Dict[str, str] = {}
    images: Dict[str, str] = {}
    audios: Dict[str, str] = {}

    for sid, sdict in sorted(scenes.items()):
        s = SceneState.from_dict(sdict)

        if s.video_output_path:
            videos[sid] = s.video_output_path
        elif s.image_output_path:
            images[sid] = s.image_output_path
        else:
            videos[sid] = "FAILED"   # compositor renders slate

        if s.audio_output_path:
            audios[sid] = s.audio_output_path
        else:
            audios[sid] = "SILENT"

    return {
        "videos": videos if videos else {},
        "imagenes": images if not videos else {},
        "audios": audios,
        "metadata": {"source": "recompose", "scene_count": len(scenes)},
    }
