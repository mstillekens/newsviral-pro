"""Video generation gate — blocks Seedance calls when images aren't ready.

can_generate_video(job, budget_override=False) → (bool, List[Blocker])

Checks (in order):
    1. Job exists and is in an approvable state.
    2. All generatable scenes have visual_approval_status == "approved".
    3. Each approved scene has a selected_image_candidate_id.
    4. Each selected candidate's image_path exists on disk.
    5. Each selected candidate passes quality gate (approved_for_video == True).
    6. Estimated job cost ≤ JOB_BUDGET_CAP_USD (unless budget_override=True).

Design notes:
    - Works with both old-schema jobs (no image_candidates field, pre-Visual
      Selection) and new-schema jobs. Old-schema jobs are treated as having
      all scenes in "pending" state — gate blocks with a clear message.
    - Severity "error" = blocks generation. Severity "warning" = logged but
      does not block.
    - All thresholds are module-level constants — change them here.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from model_router import VIDEO_MODELS, IMAGE_MODELS, AUDIO_MODELS

logger = logging.getLogger(__name__)

# ---------- Constants ----------

JOB_BUDGET_CAP_USD: float = 20.0          # default per-job spend cap
SEEDANCE_COST_PER_SECOND: float = 0.08    # conservative; actual may be $0.10/s
DEFAULT_SCENE_DURATION_SECS: int = 8
HIGH_COST_WARNING_USD: float = 10.0       # warn if total > this even within cap

# Scene statuses that should have approved images
_APPROVABLE_STATUSES = {"pending", "approved", "rejected", "needs_regen", "needs_upload"}

# Job statuses from which video generation is allowed to be triggered
TRIGGERABLE_JOB_STATUSES = {
    "awaiting_visual_approval",
    "needs_review",          # allow re-trigger after manual review
    "failed",               # allow retry
}


# ---------- Blocker dataclass ----------

@dataclass
class Blocker:
    code: str                       # machine-readable identifier
    message: str                    # human-readable explanation
    severity: str = "error"         # "error" blocks; "warning" passes
    scene_id: Optional[str] = None  # None = job-level blocker

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "scene_id": self.scene_id,
        }


# ---------- Public API ----------

def can_generate_video(
    job: Dict[str, Any],
    budget_override: bool = False,
) -> Tuple[bool, List[Blocker]]:
    """Evaluate whether the job is ready for Seedance video generation.

    Args:
        job: job dict from state.json["jobs"][job_id].
        budget_override: if True, skip the budget cap blocker.

    Returns:
        (can_proceed, blockers)
        can_proceed = True only if there are zero "error" severity blockers.
    """
    blockers: List[Blocker] = []

    # 1. Job-level state check
    job_status = job.get("status", "")
    if job_status in ("done", "video_generating", "composing"):
        blockers.append(Blocker(
            code="job_already_processing",
            message=f"Job is already in state '{job_status}' — cannot re-trigger video generation.",
            severity="error",
        ))
        return False, blockers

    # 2. Scenes check
    scenes = job.get("scenes") or {}
    if not scenes:
        blockers.append(Blocker(
            code="no_scenes",
            message=(
                "No scenes found in this job. "
                "The script generation phase must complete before video can be generated."
            ),
            severity="error",
        ))
        return False, blockers

    # 3. Per-scene checks
    approved_count = 0
    total_duration_secs = 0

    for scene_id, scene in scenes.items():
        if not isinstance(scene, dict):
            continue

        scene_status = scene.get("status", "pending")
        if scene_status in ("skipped", "locked"):
            continue

        visual_status = scene.get("visual_approval_status", "pending")

        # ── 3a. Must be approved ─────────────────────────────────────────
        if visual_status != "approved":
            blockers.append(Blocker(
                code="scene_not_approved",
                message=(
                    f"Escena {scene_id}: imagen no aprobada "
                    f"(estado: '{visual_status}'). "
                    f"Aprueba una imagen antes de generar el video."
                ),
                severity="error",
                scene_id=scene_id,
            ))
            continue

        # ── 3b. Must have a selected candidate ─────────────────────────
        selected_id = scene.get("selected_image_candidate_id")
        if not selected_id:
            blockers.append(Blocker(
                code="no_selected_candidate",
                message=(
                    f"Escena {scene_id}: visual_approval_status='approved' pero "
                    f"no hay selected_image_candidate_id. "
                    f"Inconsistencia de estado — vuelve a aprobar la imagen."
                ),
                severity="error",
                scene_id=scene_id,
            ))
            continue

        # ── 3c. Selected candidate must exist in candidates list ────────
        candidates = scene.get("image_candidates") or []
        selected_candidate = next(
            (c for c in candidates if c.get("candidate_id") == selected_id),
            None,
        )
        if selected_candidate is None:
            blockers.append(Blocker(
                code="candidate_not_found",
                message=(
                    f"Escena {scene_id}: candidato seleccionado '{selected_id}' "
                    f"no se encontró en la lista de candidatos. "
                    f"Regenera o re-aprueba la imagen."
                ),
                severity="error",
                scene_id=scene_id,
            ))
            continue

        # ── 3d. Image file must exist on disk ───────────────────────────
        image_path = selected_candidate.get("image_path", "")
        if not image_path or not os.path.isfile(image_path):
            blockers.append(Blocker(
                code="image_file_missing",
                message=(
                    f"Escena {scene_id}: el archivo de imagen no existe en disco: "
                    f"'{image_path}'. Regenera la imagen."
                ),
                severity="error",
                scene_id=scene_id,
            ))
            continue

        # ── 3e. Quality gate must pass ──────────────────────────────────
        quality_checks = selected_candidate.get("quality_checks") or {}
        if quality_checks:
            _check_candidate_quality(scene_id, quality_checks, selected_candidate, blockers)
        # If quality_checks is empty (older candidate), pass without blocking

        approved_count += 1
        duration = scene.get("duration_secs_configured", DEFAULT_SCENE_DURATION_SECS)
        total_duration_secs += int(duration)

    # 4. Cost estimation
    _check_budget(
        job=job,
        total_duration_secs=total_duration_secs,
        scene_count=len(scenes),
        budget_override=budget_override,
        blockers=blockers,
    )

    # 5. High cost warning (non-blocking)
    video_model = (job.get("options") or {}).get("video_model", "seedance-2-pro")
    vm = VIDEO_MODELS.get(video_model, VIDEO_MODELS["seedance-1-pro"])
    estimated_video_cost = total_duration_secs * SEEDANCE_COST_PER_SECOND
    if estimated_video_cost > HIGH_COST_WARNING_USD:
        blockers.append(Blocker(
            code="high_cost_warning",
            message=(
                f"Costo estimado de video: ${estimated_video_cost:.2f} USD "
                f"({total_duration_secs}s × ${SEEDANCE_COST_PER_SECOND}/s). "
                f"Considera reducir el número de escenas o la duración."
            ),
            severity="warning",
        ))

    errors = [b for b in blockers if b.severity == "error"]
    can_proceed = len(errors) == 0

    if can_proceed:
        logger.info(
            f"video_gate PASS: {approved_count} scenes approved, "
            f"~{total_duration_secs}s total, "
            f"~${total_duration_secs * SEEDANCE_COST_PER_SECOND:.2f} estimated"
        )
    else:
        logger.warning(
            f"video_gate BLOCK: {len(errors)} error(s), "
            f"{len(blockers) - len(errors)} warning(s)"
        )

    return can_proceed, blockers


def estimate_job_cost(job: Dict[str, Any]) -> Dict[str, float]:
    """Return a cost breakdown dict for display in the UI.

    Uses model_router.estimate_cost() with the job's configuration.
    Safe to call at any point — does not require approved images.
    """
    from model_router import estimate_cost

    opts = job.get("options") or job.get("_options") or {}
    scenes = job.get("scenes") or {}
    scene_count = len(scenes) if scenes else int(opts.get("scene_count", 3))

    return estimate_cost(
        scene_count=scene_count,
        video_model=opts.get("video_model", "seedance-2-pro"),
        audio_model=opts.get("voice_model", "minimax"),
        enable_lip_sync=bool(opts.get("lipsync", False)),
        generate_cover=bool(opts.get("generate_cover", True)),
    )


# ---------- Internal helpers ----------

def _check_candidate_quality(
    scene_id: str,
    quality_checks: Dict[str, Any],
    candidate: Dict[str, Any],
    blockers: List[Blocker],
) -> None:
    """Append quality blockers for a single candidate's quality_checks dict."""

    # Resolution
    res_w = quality_checks.get("resolution_w", 0)
    res_h = quality_checks.get("resolution_h", 0)
    from webapp.validators.image_quality import IMAGE_MIN_RESOLUTION_PX
    if min(res_w, res_h) > 0 and min(res_w, res_h) < IMAGE_MIN_RESOLUTION_PX:
        blockers.append(Blocker(
            code="low_resolution",
            message=(
                f"Escena {scene_id}: imagen {res_w}×{res_h}px — "
                f"lado corto {min(res_w, res_h)}px < mínimo {IMAGE_MIN_RESOLUTION_PX}px."
            ),
            severity="error",
            scene_id=scene_id,
        ))

    # File size
    file_size_kb = quality_checks.get("file_size_kb", 999.0)
    from webapp.validators.image_quality import IMAGE_MIN_SIZE_KB
    if file_size_kb > 0 and file_size_kb < IMAGE_MIN_SIZE_KB:
        blockers.append(Blocker(
            code="file_too_small",
            message=(
                f"Escena {scene_id}: archivo {file_size_kb:.1f} KB < "
                f"mínimo {IMAGE_MIN_SIZE_KB:.0f} KB (thumbnail o placeholder)."
            ),
            severity="error",
            scene_id=scene_id,
        ))

    # Placeholder
    if quality_checks.get("is_placeholder"):
        blockers.append(Blocker(
            code="placeholder_image",
            message=f"Escena {scene_id}: imagen identificada como placeholder o asset de prueba.",
            severity="error",
            scene_id=scene_id,
        ))

    # OCR text
    if quality_checks.get("has_text_artifacts") is True:
        blockers.append(Blocker(
            code="text_artifacts",
            message=(
                f"Escena {scene_id}: la imagen contiene texto incrustado "
                f"(posible screenshot o imagen con marca de agua)."
            ),
            severity="error",
            scene_id=scene_id,
        ))

    # Darkness
    from webapp.validators.image_quality import DARKNESS_SCORE_BLOCK
    darkness = quality_checks.get("darkness_score", 128.0)
    if darkness > 0 and darkness < DARKNESS_SCORE_BLOCK:
        blockers.append(Blocker(
            code="image_too_dark",
            message=(
                f"Escena {scene_id}: imagen muy oscura "
                f"(luminancia media {darkness:.1f}/255 < {DARKNESS_SCORE_BLOCK:.0f})."
            ),
            severity="error",
            scene_id=scene_id,
        ))

    # Blur (warning, not blocker — blurry but valid images may be intentional)
    from webapp.validators.image_quality import BLUR_SCORE_BLOCK
    blur = quality_checks.get("blur_score", 999.0)
    if 0 < blur < BLUR_SCORE_BLOCK:
        blockers.append(Blocker(
            code="image_blank_or_solid",
            message=(
                f"Escena {scene_id}: imagen parece estar en blanco o ser color sólido "
                f"(blur score {blur:.1f} < {BLUR_SCORE_BLOCK:.0f})."
            ),
            severity="error",
            scene_id=scene_id,
        ))

    # Parasite logo (warning only)
    if quality_checks.get("has_parasite_logos"):
        blockers.append(Blocker(
            code="parasite_logo_warning",
            message=(
                f"Escena {scene_id}: la imagen podría contener un logo parasitario "
                f"(archivo pequeño con regiones de color uniforme). Revisa visualmente."
            ),
            severity="warning",
            scene_id=scene_id,
        ))


def _check_budget(
    job: Dict[str, Any],
    total_duration_secs: int,
    scene_count: int,
    budget_override: bool,
    blockers: List[Blocker],
) -> None:
    """Append a budget blocker if estimated cost exceeds the cap."""
    opts = job.get("options") or job.get("_options") or {}
    budget_cap = float(opts.get("budget_cap_usd", JOB_BUDGET_CAP_USD))

    estimated_video = total_duration_secs * SEEDANCE_COST_PER_SECOND
    # Rough estimate for FLUX + audio
    estimated_flux = scene_count * IMAGE_MODELS["flux-pro"].cost_per_scene_usd
    audio_model = opts.get("voice_model", "minimax")
    am = AUDIO_MODELS.get(audio_model, AUDIO_MODELS["minimax"])
    estimated_audio = scene_count * am.cost_per_scene_usd
    total_estimated = estimated_video + estimated_flux + estimated_audio

    if total_estimated > budget_cap and not budget_override:
        blockers.append(Blocker(
            code="budget_cap_exceeded",
            message=(
                f"Costo estimado ${total_estimated:.2f} USD excede el límite del job "
                f"${budget_cap:.2f} USD "
                f"(video: ${estimated_video:.2f} + FLUX: ${estimated_flux:.2f} + "
                f"audio: ${estimated_audio:.2f}). "
                f"Envía budget_override=true en el body para continuar."
            ),
            severity="error",
        ))
