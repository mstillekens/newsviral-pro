"""publication_checklist.py — Per-job publication readiness checklist.

Called after the pipeline completes to evaluate whether the job is ready
to publish.  Returns a structured checklist that is saved to artifacts
and displayed in the job_detail dashboard.

Each item has:
    key:      machine-readable identifier
    label:    human-readable description (Spanish, for the dashboard)
    status:   "ok" | "warn" | "fail" | "skip"
    detail:   optional context string
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class ChecklistItem:
    key: str
    label: str
    status: str = "skip"    # ok | warn | fail | skip
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PublicationChecklist:
    items: List[ChecklistItem] = field(default_factory=list)
    overall: str = "skip"   # ok | warn | fail | skip

    def _set_overall(self) -> None:
        statuses = {i.status for i in self.items}
        if "fail" in statuses:
            self.overall = "fail"
        elif "warn" in statuses:
            self.overall = "warn"
        elif all(i.status in ("ok", "skip") for i in self.items):
            self.overall = "ok"
        else:
            self.overall = "skip"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "overall": self.overall,
            "items": [i.to_dict() for i in self.items],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PublicationChecklist":
        items = [ChecklistItem(**item) for item in d.get("items", [])]
        cl = cls(items=items, overall=d.get("overall", "skip"))
        return cl


def build_publication_checklist(job: Dict[str, Any]) -> PublicationChecklist:
    """Build the publication checklist from a job dict (as stored in state.json).

    The job dict may contain: options, quality, scenes, audio_mix_report, cover_path, events.
    """
    opts = job.get("options", {}) or {}
    quality = job.get("quality", {}) or {}
    audio_report = job.get("audio_mix_report", {}) or {}
    status = job.get("status", "")

    # Derived helpers
    vertical = bool(opts.get("vertical", True))
    expected_aspect = "9:16" if vertical else "16:9"
    quality_audio = quality.get("audio", {}) or {}
    is_done = status == "done"
    has_blocking = bool(quality.get("blocking_issues", []))
    music_was_requested = bool(opts.get("background_music_enabled", False))
    ducking_was_requested = bool(opts.get("ducking_enabled", True))
    cover_requested = bool(opts.get("generate_cover", True))
    subtitles_requested = bool(opts.get("generate_subtitles", True))
    cta_text = opts.get("cta_text", "")
    source_label = bool(opts.get("show_source_label", False))
    require_approval = bool(opts.get("require_manual_approval", False))

    items: List[ChecklistItem] = []

    # 1. Formato 9:16
    aspect = quality.get("aspect_ratio", "")
    if not is_done:
        items.append(ChecklistItem("format_916", "Formato 9:16 correcto", "skip", "Video no generado aún"))
    elif aspect == expected_aspect:
        items.append(ChecklistItem("format_916", "Formato 9:16 correcto", "ok", aspect))
    elif aspect:
        items.append(ChecklistItem("format_916", "Formato 9:16 correcto", "fail",
                                   f"Aspect ratio: {aspect} (esperado {expected_aspect})"))
    else:
        items.append(ChecklistItem("format_916", "Formato 9:16 correcto", "warn", "No se pudo verificar"))

    # 2. Duración
    duration = quality.get("duration_secs")
    scene_count = int(opts.get("scene_count", 3))
    scene_dur = int(opts.get("scene_duration_secs", 8))
    min_expected = scene_count * scene_dur * 0.5  # at least half the expected
    if not is_done:
        items.append(ChecklistItem("duration", "Duración correcta", "skip"))
    elif duration and duration >= min_expected:
        items.append(ChecklistItem("duration", "Duración correcta", "ok", f"{duration:.1f}s"))
    elif duration:
        items.append(ChecklistItem("duration", "Duración correcta", "warn",
                                   f"{duration:.1f}s — menor de lo esperado ({min_expected:.0f}s mín)"))
    else:
        items.append(ChecklistItem("duration", "Duración correcta", "skip", "Sin datos"))

    # 3. Audio presente
    has_audio = quality.get("has_audio", False) or quality_audio.get("has_audio", False)
    if not is_done:
        items.append(ChecklistItem("audio_present", "Audio presente", "skip"))
    elif has_audio:
        items.append(ChecklistItem("audio_present", "Audio presente", "ok", quality.get("audio_codec", "")))
    else:
        items.append(ChecklistItem("audio_present", "Audio presente", "fail", "No hay pista de audio"))

    # 4. Música aplicada (solo si fue solicitada)
    if not music_was_requested:
        items.append(ChecklistItem("music_applied", "Música de fondo", "skip", "No solicitada"))
    elif not is_done:
        items.append(ChecklistItem("music_applied", "Música de fondo", "skip", "Video no generado"))
    elif audio_report.get("music_applied"):
        items.append(ChecklistItem("music_applied", "Música de fondo", "ok",
                                   audio_report.get("music_track", "").split("/")[-1]))
    else:
        items.append(ChecklistItem("music_applied", "Música de fondo", "warn",
                                   "Solicitada pero no aplicada — sin tracks disponibles"))

    # 5. Ducking
    if not music_was_requested or not ducking_was_requested:
        items.append(ChecklistItem("ducking", "Ducking automático", "skip", "No solicitado"))
    elif audio_report.get("ducking_applied"):
        method = audio_report.get("ducking_method", "")
        items.append(ChecklistItem("ducking", "Ducking automático", "ok", f"método: {method}"))
    elif is_done:
        items.append(ChecklistItem("ducking", "Ducking automático", "warn", "No aplicado"))
    else:
        items.append(ChecklistItem("ducking", "Ducking automático", "skip"))

    # 6. Subtítulos
    overlays = job.get("overlays", []) or []
    subtitle_overlays = [o for o in overlays if o.get("overlay_type") == "subtitle"]
    if not subtitles_requested:
        items.append(ChecklistItem("subtitles", "Subtítulos legibles", "skip", "No solicitados"))
    elif subtitle_overlays:
        items.append(ChecklistItem("subtitles", "Subtítulos legibles", "ok",
                                   f"{len(subtitle_overlays)} subtítulos generados"))
    elif is_done:
        items.append(ChecklistItem("subtitles", "Subtítulos legibles", "warn",
                                   "Solicitados pero no generados"))
    else:
        items.append(ChecklistItem("subtitles", "Subtítulos legibles", "skip"))

    # 7. CTA visible
    if not cta_text:
        items.append(ChecklistItem("cta", "CTA visible", "skip", "No configurado"))
    else:
        cta_overlays = [o for o in overlays if o.get("overlay_type") == "cta"]
        if cta_overlays:
            items.append(ChecklistItem("cta", "CTA visible", "ok", cta_text[:60]))
        elif is_done:
            items.append(ChecklistItem("cta", "CTA visible", "warn", "CTA configurado pero no en overlays"))
        else:
            items.append(ChecklistItem("cta", "CTA visible", "skip"))

    # 8. Source label
    if not source_label:
        items.append(ChecklistItem("source_label", "Fuente / Source label", "skip", "No configurado"))
    else:
        src_overlays = [o for o in overlays if o.get("overlay_type") == "source_label"]
        if src_overlays:
            items.append(ChecklistItem("source_label", "Fuente / Source label", "ok"))
        elif is_done:
            items.append(ChecklistItem("source_label", "Fuente / Source label", "warn",
                                       "Source label solicitado pero no generado"))
        else:
            items.append(ChecklistItem("source_label", "Fuente / Source label", "skip"))

    # 9. Portada
    cover_path = job.get("cover_path")
    if not cover_requested:
        items.append(ChecklistItem("cover", "Portada TikTok generada", "skip", "No solicitada"))
    elif cover_path:
        items.append(ChecklistItem("cover", "Portada TikTok generada", "ok",
                                   str(cover_path).split("/")[-1]))
    elif is_done:
        items.append(ChecklistItem("cover", "Portada TikTok generada", "warn",
                                   "Solicitada pero no generada"))
    else:
        items.append(ChecklistItem("cover", "Portada TikTok generada", "skip"))

    # 10. Quality score
    overall_score = quality.get("overall_score", 0)
    approved = quality.get("approved_for_export", False)
    if not is_done:
        items.append(ChecklistItem("quality_score", "Quality score aprobado", "skip"))
    elif approved and overall_score >= 70:
        items.append(ChecklistItem("quality_score", "Quality score aprobado", "ok",
                                   f"score {overall_score:.0f}/100"))
    elif approved:
        items.append(ChecklistItem("quality_score", "Quality score aprobado", "warn",
                                   f"score {overall_score:.0f}/100 — aprobado pero bajo"))
    else:
        items.append(ChecklistItem("quality_score", "Quality score aprobado", "fail",
                                   f"score {overall_score:.0f}/100 — bloqueado"))

    # 11. No blocking issues
    blocking = quality.get("blocking_issues", [])
    if not is_done:
        items.append(ChecklistItem("no_blocking", "Sin blocking issues", "skip"))
    elif not blocking:
        items.append(ChecklistItem("no_blocking", "Sin blocking issues", "ok"))
    else:
        items.append(ChecklistItem("no_blocking", "Sin blocking issues", "fail",
                                   "; ".join(blocking[:2])))

    # 12. Escenas aprobadas
    scenes = job.get("scenes", {}) or {}
    if not scenes:
        items.append(ChecklistItem("scenes_ok", "Escenas aprobadas", "skip", "Sin datos de escenas"))
    else:
        failed_scenes = [sid for sid, s in scenes.items()
                         if s.get("status") not in ("done", "approved", "locked")]
        if not failed_scenes:
            items.append(ChecklistItem("scenes_ok", "Escenas aprobadas", "ok",
                                       f"{len(scenes)} escenas"))
        else:
            items.append(ChecklistItem("scenes_ok", "Escenas aprobadas", "warn",
                                       f"{len(failed_scenes)} escenas sin completar"))

    # 13. No test assets en producción
    is_test = audio_report.get("is_test_asset", False)
    test_warnings = [w for w in audio_report.get("warnings", []) if "TEST ASSET" in w]
    if not music_was_requested:
        items.append(ChecklistItem("no_test_assets", "Sin test assets en producción", "skip",
                                   "Música desactivada"))
    elif is_test or test_warnings:
        if require_approval:
            items.append(ChecklistItem("no_test_assets", "Sin test assets en producción", "fail",
                                       "Música de prueba activa — reemplazar antes de publicar"))
        else:
            items.append(ChecklistItem("no_test_assets", "Sin test assets en producción", "warn",
                                       "Usando track de prueba — OK para Fast Test"))
    elif is_done:
        items.append(ChecklistItem("no_test_assets", "Sin test assets en producción", "ok"))
    else:
        items.append(ChecklistItem("no_test_assets", "Sin test assets en producción", "skip"))

    # 14. Audio clipping
    clipping = quality_audio.get("clipping_risk", False)
    if not is_done:
        items.append(ChecklistItem("no_clipping", "Sin riesgo de clipping", "skip"))
    elif not clipping:
        items.append(ChecklistItem("no_clipping", "Sin riesgo de clipping", "ok"))
    else:
        items.append(ChecklistItem("no_clipping", "Sin riesgo de clipping", "warn",
                                   "Posible clipping detectado — revisa niveles"))

    # 15. Listo para publicar
    if not is_done:
        items.append(ChecklistItem("ready_to_publish", "Listo para publicar", "skip",
                                   "Video en generación"))
    else:
        fail_count = sum(1 for i in items if i.status == "fail")
        warn_count = sum(1 for i in items if i.status == "warn")
        if fail_count == 0 and warn_count == 0:
            items.append(ChecklistItem("ready_to_publish", "Listo para publicar", "ok"))
        elif fail_count == 0:
            items.append(ChecklistItem("ready_to_publish", "Listo para publicar", "warn",
                                       f"{warn_count} advertencias — revisar antes de publicar"))
        else:
            items.append(ChecklistItem("ready_to_publish", "Listo para publicar", "fail",
                                       f"{fail_count} problemas deben resolverse"))

    cl = PublicationChecklist(items=items)
    cl._set_overall()
    return cl
