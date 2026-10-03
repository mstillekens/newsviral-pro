"""FastAPI webapp for the VOZ DEL PUEBLO pipeline.

Three views, all mobile-first:

- `/`            → Tinder-style cards of today's QR news (tap Sí / No).
- `/queue`       → Items the user accepted, with generation status. Polls.
- `/videos`      → Library of already-produced videos, playable inline.

Background workers keep a single video generating at a time so we don't
blow the Replicate rate limit. State is held in `webapp/state.json` (one
file, no DB needed for a one-user app).

Run locally:
    uvicorn webapp.server:app --host 0.0.0.0 --port 8000 --reload

Access from your phone:
    1) Same Wi-Fi: open http://<your-mac-ip>:8000 on phone.
    2) Anywhere: run `cloudflared tunnel --url http://localhost:8000` and
       open the .trycloudflare.com URL it prints.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# Allow running as `uvicorn webapp.server:app` from project root.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import secrets
from base64 import b64decode

from fastapi import BackgroundTasks, FastAPI, File, Form, Request, HTTPException, Depends, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from news_sources import NewsItem, fetch_google_news, enrich_with_body
from news_scorer import ScoredItem, load_weights, save_weights, score_items, update_weights_from_feedback
from news_clusterer import enrich_scored_items, compute_radar_stats
from news_image_finder import find_reference_image_with_fallback
from script_writer import ScriptWriter
from replicate_orchestrator import ReplicateConfig, ReplicateOrchestrator
from video_compositor import BrandingConfig, VideoCompositor
from video_config import VideoConfig, validate_and_fix, ValidationError
from run_logger import RunLogger
from brand_style import STYLE_VARIANTS, ANCHORS, anchor_for, pick_voice_id_for
from model_router import estimate_cost
from scene_model import build_scenes_from_script, scenes_to_state_dict, ImageCandidate
from webapp.validators.video_gate import can_generate_video, Blocker
from webapp.validators.image_quality import assess_image as _assess_image_quality
from quality_scorer import score_video, save_quality_report
from scene_editor import (
    SceneEditorError, apply_scene_update, apply_approve, apply_lock, apply_unlock,
    prepare_for_regeneration, save_scene_to_job,
    check_recompose_readiness, build_elementos_from_scenes,
)
from subtitle_generator import generate_overlays_for_job
from overlay_model import overlays_to_dicts, overlays_from_dicts
from overlay_renderer import render_overlays
from audio_mixer import apply_music_to_job, AudioMixReport
from video_presets import list_presets, get_preset, apply_preset_to_settings, PRESET_ORDER
from music_registry import is_test_asset, has_real_tracks, list_tracks as list_music_tracks, MUSIC_STYLES
from publication_checklist import build_publication_checklist


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("webapp")


# ---------- Env ----------

def _find_env_file(start: Path = ROOT) -> Optional[Path]:
    """Walk up the directory tree from start until a .env file is found."""
    current = start.resolve()
    for _ in range(6):  # max 6 levels up
        candidate = current / ".env"
        if candidate.exists():
            return candidate
        parent = current.parent
        if parent == current:
            break
        current = parent
    return None


def _load_env(path: Optional[Path] = None) -> None:
    resolved = path or _find_env_file()
    if not resolved or not resolved.exists():
        return
    for line in resolved.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        if not os.environ.get(k.strip()):
            os.environ[k.strip()] = v.strip()
    logger_boot = logging.getLogger("webapp.env")
    logger_boot.info(f"Loaded env from {resolved}")

_load_env()


# ---------- State (one user, no DB needed) ----------

STATE_FILE = ROOT / "webapp" / "state.json"
STATE_LOCK = threading.Lock()


def _empty_state() -> Dict[str, Any]:
    return {
        "current_run": None,        # id of the most recent /news refresh
        "news_by_run": {},          # run_id → [scored_item dicts]
        "decisions": {},            # url → bool (True = accepted)
        "jobs": {},                 # job_id → {status, news_url, video_path, error, started, finished}
        "job_order": [],            # job_id list for FIFO display
    }


def load_state() -> Dict[str, Any]:
    with STATE_LOCK:
        if not STATE_FILE.exists():
            return _empty_state()
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            return _empty_state()


def save_state(state: Dict[str, Any]) -> None:
    with STATE_LOCK:
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
        os.replace(tmp, STATE_FILE)


def update_state(mutator) -> Dict[str, Any]:
    """Atomically load → mutate → save."""
    with STATE_LOCK:
        state = _empty_state()
        if STATE_FILE.exists():
            try:
                state = json.loads(STATE_FILE.read_text())
            except Exception:
                pass
        mutator(state)
        STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False))
        return state


# ---------- Job State Machine ----------
#
# Granular status flow:
#   queued → validating → scripting → voice_generating → image_generating
#          → video_generating → composing → audio_qa → cover_generating
#          → final_qa → completed
#   (any step → failed | cancelled | needs_review)

JOB_STATUSES = {
    "queued", "validating", "scripting", "voice_generating",
    "image_generating", "video_generating", "composing", "audio_qa",
    "cover_generating", "final_qa", "done", "failed", "cancelled", "needs_review",
    # Visual Selection (Phase 5) — Phase A ends here; Phase B starts from here
    "awaiting_visual_approval",
    # legacy alias used by older jobs in state.json:
    "running",
}


def set_job_status(job_id: str, status: str, message: Optional[str] = None) -> None:
    """Atomically update job status and append a timeline event."""
    def _mut(s: dict) -> None:
        job = s["jobs"].get(job_id)
        if not job:
            return
        job["status"] = status
        job["updated"] = datetime.now().isoformat()
        if status in ("done", "failed", "cancelled"):
            job["finished"] = datetime.now().isoformat()
        if status == "running":   # legacy compat
            job["started"] = datetime.now().isoformat()
        _append_event(job, status, message or status)
    update_state(_mut)


def append_job_event(job_id: str, event_type: str, message: str, data: Optional[Dict[str, Any]] = None) -> None:
    """Append a single structured event to the job's timeline."""
    def _mut(s: dict) -> None:
        job = s["jobs"].get(job_id)
        if not job:
            return
        _append_event(job, event_type, message, data)
    update_state(_mut)


def _append_event(job: dict, event_type: str, message: str, data: Optional[Dict[str, Any]] = None) -> None:
    """Mutate job dict in-place; called inside update_state so already under lock."""
    if "events" not in job:
        job["events"] = []
    job["events"].append({
        "timestamp": datetime.now().isoformat(),
        "type": event_type,
        "message": message,
        "data": data or {},
    })


# ---------- Job worker ----------

GEN_LOCK = asyncio.Lock()  # serialize Replicate-heavy work


def _env_flag(key: str) -> bool:
    """Read a boolean-ish env var. Accepts 1/true/yes/on (case-insensitive)."""
    return os.environ.get(key, "").strip().lower() in ("1", "true", "yes", "on")


def _env_default_style() -> str:
    return os.environ.get("WEBAPP_STYLE", "caricature")


def _is_url_accessible(url: str, timeout: float = 5.0) -> bool:
    """Return True if the URL responds with 2xx/3xx (not expired/404)."""
    try:
        import httpx
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            r = client.head(url)
            return r.status_code < 400
    except Exception:
        return False


# ---------- Visual Selection — Pydantic models ----------

class GenerateImageRequest(BaseModel):
    variants: int = Field(default=1, ge=1, le=4)
    style_preset: Optional[str] = None
    override_prompt: Optional[str] = None
    override_negative: Optional[str] = None


class ApproveImageRequest(BaseModel):
    candidate_id: str


class RejectImageRequest(BaseModel):
    candidate_id: str
    reason: str = ""


class UpdatePromptRequest(BaseModel):
    visual_prompt: str
    negative_prompt: Optional[str] = None


class VideoGenerateRequest(BaseModel):
    budget_override: bool = False


def _inject_anchor_portrait_for(prompts: Dict[str, Any], anchor_id: str) -> None:
    """Attach the cached portrait URL to scenes 1 and 3 so FLUX gets skipped
    for the anchor scenes and the character stays visually consistent.

    Validates that the stored URL is still accessible (Replicate CDN URLs expire).
    If the URL is stale, injection is skipped so FLUX regenerates a fresh portrait.
    """
    path = ROOT / "anchor_portraits" / "manifest.json"
    if not path.exists():
        return
    try:
        manifest = json.loads(path.read_text())
    except Exception:
        return
    entry = manifest.get(anchor_id)
    url = (entry or {}).get("url")
    if not url:
        return
    if not _is_url_accessible(url):
        logger.warning(
            f"[anchor_portrait] URL for {anchor_id!r} is no longer accessible "
            f"(Replicate CDN expiry). FLUX will regenerate the portrait."
        )
        return
    for key in ("escena_1", "escena_3"):
        if key in prompts and isinstance(prompts[key], dict):
            prompts[key]["anchor_portrait_url"] = url


async def run_video_pipeline(job_id: str, item_dict: Dict[str, Any]) -> None:
    """Run script → Replicate → compose for one news item."""
    import json as _json
    item = NewsItem(**{k: v for k, v in item_dict.items() if k in NewsItem.__dataclass_fields__})

    set_job_status(job_id, "validating", "Validando configuración")

    # Reconstruct VideoConfig from the options dict snapshotted at dispatch.
    opts = item_dict.get("_options", {}) or {}
    try:
        cfg = validate_and_fix(VideoConfig.from_options_dict(opts))
    except ValidationError as ve:
        set_job_status(job_id, "failed", str(ve))
        logger.error(f"Job {job_id} blocked by validation: {ve}")
        def _note_error(s):
            s["jobs"][job_id]["error"] = str(ve)
        update_state(_note_error)
        return

    # Aplicar ChannelConfig si hay channel_id en las opciones
    _channel_id = opts.get("channel_id", "")
    if _channel_id:
        try:
            from channel_engine import load_channel
            _ch = load_channel(_channel_id)
            _kw = _ch.to_pipeline_kwargs()
            # Sobreescribir cfg con valores del canal (sin tocar campos manuales del usuario)
            if _kw.get("narrative_mode") and not opts.get("narrative_mode"):
                cfg.narrative_mode = _kw["narrative_mode"]
            if _kw.get("visual_style"):
                cfg.style = _kw["visual_style"]
            if _kw.get("vertical") is not None and not opts.get("vertical"):
                cfg.vertical = _kw["vertical"]
            if _kw.get("scenes") and not opts.get("scene_count"):
                cfg.scene_count = _kw["scenes"]
            if _kw.get("duration_target_s") and not opts.get("scene_duration_secs"):
                from video_config import scene_duration_from_target
                cfg.scene_duration_secs = scene_duration_from_target(
                    _kw["duration_target_s"], cfg.scene_count
                )
            if _kw.get("video_model") and not opts.get("video_model"):
                cfg.video_model = _kw["video_model"]
            if _kw.get("virality_min_score") and not opts.get("virality_min_score"):
                cfg.virality_min_score = _kw["virality_min_score"]
            logger.info(f"✅ ChannelConfig aplicado: {_channel_id} → modo={cfg.narrative_mode} estilo={cfg.style}")
        except Exception as _ce:
            logger.warning(f"ChannelConfig '{_channel_id}' no pudo cargarse: {_ce} — usando cfg por defecto")

    # Resolve style name (fallback to env default if invalid).
    style_name = cfg.style if cfg.style in STYLE_VARIANTS else _env_default_style()
    if style_name not in STYLE_VARIANTS:
        style_name = "caricature"

    # Snapshot config for artifacts
    artifacts_dir = ROOT / "video_output" / "artifacts" / job_id
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    config_snapshot_path = artifacts_dir / "config.json"
    config_snapshot_path.write_text(
        _json.dumps(cfg.to_options_dict(), indent=2, ensure_ascii=False)
    )

    async with GEN_LOCK:
        try:
            def mark_started(s):
                s["jobs"][job_id]["started"] = datetime.now().isoformat()
            update_state(mark_started)

            # ---- Script phase ----
            set_job_status(job_id, "scripting", "Generando guión con Claude")
            anchor = anchor_for(f"{item.title}\n{item.snippet}\n{item.body}")
            writer = ScriptWriter(
                model="claude-haiku-4-5",
                style=style_name,
                scene_count=cfg.scene_count,
                narrative_mode=cfg.narrative_mode,
            )
            _cred = item_dict.get("_credibility")
            script = await asyncio.to_thread(
                lambda: writer.write(item, anchor, credibility=_cred)
            )

            # Persist script artifact
            script_path = artifacts_dir / "script.json"
            script_path.write_text(_json.dumps({
                "news_url": script.news_url,
                "anchor_id": script.anchor_id,
                "anchor_name": script.anchor_name,
                "style": script.style,
                "narrative_mode": script.narrative_mode,
                "scene_count": script.scene_count,
                "scenes": script.scenes,
            }, indent=2, ensure_ascii=False))

            # Build scene states and persist to job
            scene_states = build_scenes_from_script(
                script.scenes,
                narrative_mode=cfg.narrative_mode,
                video_model=cfg.video_model,
                voice_model=cfg.voice_model,
                duration_secs=cfg.scene_duration_secs,
            )
            def _save_scenes(s):
                s["jobs"][job_id]["scenes"] = scenes_to_state_dict(scene_states)
                s["jobs"][job_id]["run_artifacts"] = {
                    "config_snapshot": str(config_snapshot_path),
                    "script_json": str(script_path),
                }
            update_state(_save_scenes)

            prompts = dict(script.scenes)
            # Anchor portrait → anchor scenes (kept consistent across runs).
            _inject_anchor_portrait_for(prompts, anchor.id)

            # ref-image enrichment for scene 2 (event scene in anchor_camera mode)
            if "escena_2" in prompts and item.url:
                ref = await asyncio.to_thread(
                    find_reference_image_with_fallback, item.url, item.title,
                )
                if ref:
                    prompts["escena_2"]["reference_image_url"] = ref.url

            # Gender-matched voice or XTTS v2 cloned voice.
            if cfg.voice_model == "xtts-v2":
                from brand_style import pick_xtts_reference_for
                voice_ref = pick_xtts_reference_for(anchor, dict(os.environ))
                prompts["voice_params"] = {
                    "voice_reference": voice_ref,
                    "language": cfg.xtts_language,
                }
            else:
                voice_id = cfg.voice_id or pick_voice_id_for(anchor, dict(os.environ))
                prompts["voice_params"] = {"voice_id": voice_id, "language_boost": "Spanish"}

            from brand_style import STYLE_VARIANTS as _SV
            style_obj = _SV.get(style_name)
            brand_style_obj = __import__("brand_style").BrandStyle.vertical() if cfg.vertical else __import__("brand_style").BrandStyle()

            # ---- Image + video generation phase ----
            set_job_status(job_id, "image_generating", "Generando imágenes con FLUX")
            orch = ReplicateOrchestrator(ReplicateConfig(
                api_token=os.environ["REPLICATE_API_TOKEN"],
                enable_video=cfg.enable_video,
                enable_lip_sync=cfg.enable_lip_sync,
                video_model=cfg.video_model,
                video_aspect_ratio=cfg.video_aspect_ratio,
                video_duration=cfg.scene_duration_secs,
                narrative_mode=cfg.narrative_mode,
                voice_model=cfg.voice_model,
                xtts_language=cfg.xtts_language,
                xtts_cleanup_voice=cfg.xtts_cleanup_voice,
            ))

            if cfg.enable_video:
                set_job_status(job_id, "video_generating", "Animando escenas con Seedance")

            # Build cover params if requested
            cover_params = None
            if cfg.generate_cover and style_obj:
                from cover_text import cover_text_for
                cover_text = cover_text_for(script, item)
                cover_params = {
                    "news_title": item.title,
                    "anchor": anchor,
                    "style": style_obj,
                    "narrative_mode": cfg.narrative_mode,
                    "brand_style": brand_style_obj,
                    "cover_text": cover_text,
                    "filename": f"cover_{job_id}.jpg",
                    "ffmpeg_bin": __import__("video_compositor").FFMPEG_BIN,
                }

            elementos = await orch.orchestrate_parallel(prompts, cover_params=cover_params)
            if not await orch.validate_outputs(elementos):
                raise RuntimeError("validate_outputs failed")

            # ---- Compose phase ----
            set_job_status(job_id, "composing", "Componiendo video con FFmpeg")
            compositor = VideoCompositor(
                BrandingConfig(
                    colors={"primary": "#235B4E", "accent": "#9F2241", "bg": "#000000"},
                    vertical=cfg.vertical,
                ),
                news_title=item.title,
                news_source=item.source,
                anchor=anchor,
                target_lufs=cfg.target_loudness_lufs,
                true_peak=cfg.true_peak_db,
            )
            composed = await asyncio.to_thread(compositor.compose_with_audio, elementos)
            result = await asyncio.to_thread(compositor.export_mp4, composed)

            run_log = RunLogger()
            run_log.fetched([item])
            run_log.scripts([{
                "news_url": script.news_url,
                "anchor_id": script.anchor_id,
                "anchor_name": script.anchor_name,
                "style": script.style,
                "scenes": script.scenes,
            }])
            archived = run_log.video(1, item.title, result, Path(result["video_path"]))

            # ---- Quality gate ----
            set_job_status(job_id, "final_qa", "Verificando calidad del video")
            quality_report = score_video(
                str(archived),
                job_id=job_id,
                expected_aspect=cfg.video_aspect_ratio,
                min_duration_secs=float(cfg.scene_count * cfg.scene_duration_secs) * 0.7,
            )
            quality_report_path = save_quality_report(quality_report, artifacts_dir)

            if not quality_report.approved_for_export:
                logger.warning(
                    f"Job {job_id} quality gate failed: {quality_report.blocking_issues}"
                )

            cover_path = elementos.get("cover")

            # ---- Overlay generation + render ----
            overlays_video_path: Optional[str] = None
            job_overlays_dicts: List[Dict[str, Any]] = []
            if cfg.render_overlays:
                try:
                    set_job_status(job_id, "rendering_overlays", "Generando subtítulos y overlays")
                    # Read current scenes from state for overlay generation
                    _scenes_dict = (load_state()["jobs"].get(job_id) or {}).get("scenes", {})
                    job_overlays = generate_overlays_for_job(
                        _scenes_dict,
                        cta_text=cfg.cta_text,
                        show_source_label=cfg.show_source_label,
                        source_label_text=cfg.source_label_text,
                        subtitle_style=cfg.subtitle_style,
                        generate_subtitles_flag=cfg.generate_subtitles,
                    )
                    job_overlays_dicts = overlays_to_dicts(job_overlays)
                    if job_overlays:
                        ov_out = str(archived).replace(".mp4", "_overlays.mp4")
                        ov_width = 1080 if cfg.vertical else 1920
                        ov_height = 1920 if cfg.vertical else 1080
                        overlays_video_path = await asyncio.to_thread(
                            render_overlays,
                            str(archived), job_overlays, ov_out,
                            ov_width, ov_height, cfg.platform,
                            cfg.video_aspect_ratio,
                        )
                        if overlays_video_path == str(archived):
                            overlays_video_path = None  # render failed, kept base
                        logger.info(f"Job {job_id}: {len(job_overlays)} overlays rendered → {overlays_video_path}")
                except Exception as ov_exc:
                    logger.warning(f"Job {job_id}: overlay render failed (non-fatal): {ov_exc}")

            # ---- Music mixing (M13) ----
            music_mix_report: Optional[AudioMixReport] = None
            music_video_path: Optional[str] = None
            if cfg.background_music_enabled:
                try:
                    set_job_status(job_id, "mixing_music", "Mezclando música de fondo")
                    # Mix into overlays video if rendered, else into base video
                    mix_input = overlays_video_path or str(archived)
                    mix_output = mix_input.replace(".mp4", "_music.mp4")
                    music_mix_report = await asyncio.to_thread(
                        apply_music_to_job,
                        mix_input, mix_output,
                        music_style=cfg.music_style,
                        music_volume_db=cfg.music_volume_db,
                        ducking_enabled=cfg.ducking_enabled,
                        ducking_reduction_db=cfg.ducking_reduction_db,
                        target_loudness_lufs=cfg.target_loudness_lufs,
                        true_peak_db=cfg.true_peak_db,
                    )
                    if music_mix_report.music_applied:
                        music_video_path = mix_output
                        logger.info(f"Job {job_id}: music mixed ({music_mix_report.ducking_method} ducking)")
                    else:
                        logger.warning(f"Job {job_id}: music not applied: {music_mix_report.warnings}")
                except Exception as music_exc:
                    logger.warning(f"Job {job_id}: music mix failed (non-fatal): {music_exc}")

            def mark_done(s):
                job_entry = s["jobs"][job_id]
                job_entry["video_path"] = str(archived)
                job_entry["anchor"] = anchor.name
                job_entry["finished"] = datetime.now().isoformat()
                job_entry["quality"] = {
                    "overall_score": quality_report.overall_score,
                    "approved": quality_report.approved_for_export,
                    "blocking_issues": quality_report.blocking_issues,
                    "warnings": quality_report.warnings,
                    "aspect_ratio": quality_report.aspect_ratio,
                    "duration_secs": quality_report.duration_secs,
                    "has_audio": quality_report.has_audio,
                    "audio_codec": quality_report.audio_codec,
                    "audio": quality_report.audio,
                }
                if cover_path:
                    job_entry["cover_path"] = cover_path
                if job_overlays_dicts:
                    job_entry["overlays"] = job_overlays_dicts
                if overlays_video_path:
                    job_entry["overlays_video_path"] = overlays_video_path
                if music_mix_report:
                    job_entry["audio_mix_report"] = music_mix_report.to_dict()
                if music_video_path:
                    job_entry["music_video_path"] = music_video_path

                # M14.6 — build publication checklist
                checklist = build_publication_checklist(job_entry)
                job_entry["publication_checklist"] = checklist.to_dict()

                # M14.7 — needs_review if require_manual_approval and test asset
                uses_test_asset = bool(
                    music_mix_report and music_mix_report.is_test_asset
                )
                if cfg.require_manual_approval and uses_test_asset:
                    job_entry["status"] = "needs_review"
                    job_entry["needs_review_reason"] = (
                        "Este video usa música de prueba. Reemplazar antes de publicar."
                    )
                    _append_event(job_entry, "needs_review",
                                  "Requiere revisión: música de prueba activa")
                    logger.warning(f"Job {job_id} → needs_review (test asset + require_manual_approval)")
                else:
                    job_entry["status"] = "done"
                    _append_event(job_entry, "done", "Video generado exitosamente")

                # Artifacts
                arts = job_entry.get("run_artifacts", {})
                arts["final_video_path"] = str(archived)
                arts["quality_report_json"] = str(quality_report_path)
                if cover_path:
                    arts["cover_path"] = cover_path
                if overlays_video_path:
                    arts["overlays_video_path"] = overlays_video_path
                if music_video_path:
                    arts["music_video_path"] = music_video_path
                if music_mix_report:
                    arts["audio_mix_report"] = music_mix_report.to_dict()
                job_entry["run_artifacts"] = arts
            update_state(mark_done)

        except Exception as e:
            logger.exception(f"Job {job_id} failed")
            set_job_status(job_id, "failed", str(e))
            def mark_fail(s):
                s["jobs"][job_id]["error"] = str(e)
            update_state(mark_fail)


# ---------- Visual Selection: Phase A + Phase B ----------

async def run_pipeline_phase_a(job_id: str, item_dict: Dict[str, Any]) -> None:
    """Phase A: Script → FLUX image candidates → state.json → awaiting_visual_approval.

    Does NOT call Seedance. Ends with status='awaiting_visual_approval' so the
    operator can review, approve, regenerate, or upload images before spending
    on video generation.
    """
    import json as _json
    item = NewsItem(**{k: v for k, v in item_dict.items() if k in NewsItem.__dataclass_fields__})

    set_job_status(job_id, "validating", "Validando configuración")

    opts = item_dict.get("_options", {}) or {}
    try:
        cfg = validate_and_fix(VideoConfig.from_options_dict(opts))
    except ValidationError as ve:
        set_job_status(job_id, "failed", str(ve))
        def _note_ve(s):
            s["jobs"][job_id]["error"] = str(ve)
        update_state(_note_ve)
        return

    # Aplicar ChannelConfig si hay channel_id
    _ch_id = opts.get("channel_id", "")
    if _ch_id:
        try:
            from channel_engine import load_channel
            _ch = load_channel(_ch_id)
            _kw = _ch.to_pipeline_kwargs()
            if _kw.get("narrative_mode") and not opts.get("narrative_mode"):
                cfg.narrative_mode = _kw["narrative_mode"]
            if _kw.get("visual_style"):
                cfg.style = _kw["visual_style"]
            if _kw.get("vertical") is not None and not opts.get("vertical"):
                cfg.vertical = _kw["vertical"]
            if _kw.get("scenes") and not opts.get("scene_count"):
                cfg.scene_count = _kw["scenes"]
            if _kw.get("duration_target_s") and not opts.get("scene_duration_secs"):
                from video_config import scene_duration_from_target
                cfg.scene_duration_secs = scene_duration_from_target(
                    _kw["duration_target_s"], cfg.scene_count
                )
            if _kw.get("video_model") and not opts.get("video_model"):
                cfg.video_model = _kw["video_model"]
            if _kw.get("virality_min_score") and not opts.get("virality_min_score"):
                cfg.virality_min_score = _kw["virality_min_score"]
            logger.info(f"✅ [PhaseA] ChannelConfig: {_ch_id} → modo={cfg.narrative_mode} estilo={cfg.style}")
        except Exception as _ce:
            logger.warning(f"[PhaseA] ChannelConfig '{_ch_id}' falló: {_ce}")

    style_name = cfg.style if cfg.style in STYLE_VARIANTS else _env_default_style()
    if style_name not in STYLE_VARIANTS:
        style_name = "caricature"

    artifacts_dir = ROOT / "video_output" / "artifacts" / job_id
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    config_snapshot_path = artifacts_dir / "config.json"
    config_snapshot_path.write_text(
        _json.dumps(cfg.to_options_dict(), indent=2, ensure_ascii=False)
    )

    async with GEN_LOCK:
        try:
            def mark_started(s):
                s["jobs"][job_id]["started"] = datetime.now().isoformat()
            update_state(mark_started)

            # ---- Script phase ----
            set_job_status(job_id, "scripting", "Generando guión con Claude")
            anchor = anchor_for(f"{item.title}\n{item.snippet}\n{item.body}")
            writer = ScriptWriter(
                model="claude-haiku-4-5",
                style=style_name,
                scene_count=cfg.scene_count,
                narrative_mode=cfg.narrative_mode,
            )
            _cred = item_dict.get("_credibility")
            script = await asyncio.to_thread(
                lambda: writer.write(item, anchor, credibility=_cred)
            )

            script_path = artifacts_dir / "script.json"
            script_path.write_text(_json.dumps({
                "news_url": script.news_url,
                "anchor_id": script.anchor_id,
                "anchor_name": script.anchor_name,
                "style": script.style,
                "narrative_mode": script.narrative_mode,
                "scene_count": script.scene_count,
                "scenes": script.scenes,
            }, indent=2, ensure_ascii=False))

            scene_states = build_scenes_from_script(
                script.scenes,
                narrative_mode=cfg.narrative_mode,
                video_model=cfg.video_model,
                voice_model=cfg.voice_model,
                duration_secs=cfg.scene_duration_secs,
                vertical=cfg.vertical,
            )

            def _save_scenes_a(s):
                s["jobs"][job_id]["scenes"] = scenes_to_state_dict(scene_states)
                s["jobs"][job_id]["run_artifacts"] = {
                    "config_snapshot": str(config_snapshot_path),
                    "script_json": str(script_path),
                }
                s["jobs"][job_id]["anchor_id"] = anchor.id
                s["jobs"][job_id]["anchor_name"] = anchor.name
            update_state(_save_scenes_a)

            # ---- Image candidate generation (FLUX → download → assess) ----
            set_job_status(job_id, "image_generating", "Generando candidatos de imagen con FLUX")

            orch = ReplicateOrchestrator(ReplicateConfig(
                api_token=os.environ["REPLICATE_API_TOKEN"],
                enable_video=False,   # Phase A never calls Seedance
                narrative_mode=cfg.narrative_mode,
                voice_model=cfg.voice_model,
            ))

            prompts_dict = dict(script.scenes)
            _inject_anchor_portrait_for(prompts_dict, anchor.id)

            # og:image for scene 2 — collected but NOT auto-injected
            og_image_by_scene: Dict[str, Any] = {}
            for scene_state in scene_states:
                sid = scene_state.scene_id
                scene_data = script.scenes.get(sid, {})
                if scene_state.scene_type == "event" and item.url:
                    ref = await asyncio.to_thread(
                        find_reference_image_with_fallback, item.url, item.title,
                    )
                    if ref:
                        og_image_by_scene[sid] = ref

            # Generate candidates in parallel (one task per scene)
            async def _gen_scene(ss) -> None:
                sid = ss.scene_id
                scene_data = script.scenes.get(sid, {})
                prompt = scene_data.get("imagen_prompt", "")
                negative = ""  # TODO Phase 3 prompt builders

                # Anchor portrait URL (if available, skip FLUX entirely)
                anchor_portrait_url = prompts_dict.get(sid, {}).get("anchor_portrait_url")

                try:
                    candidates = await orch.generate_scene_candidates(
                        job_id=job_id,
                        scene_id=sid,
                        prompt=prompt,
                        negative_prompt=negative,
                        n_variants=1,
                        anchor_portrait_url=anchor_portrait_url,
                    )
                except Exception as exc:
                    logger.error(f"[PhaseA] {sid} generation failed: {exc}")
                    candidates = []

                # If there's an og:image, add it as an unapproved candidate with rights warning
                ref = og_image_by_scene.get(sid)
                if ref:
                    from webapp.validators.image_quality import assess_image as _assess
                    import time as _t
                    ts = int(_t.time() * 1000)
                    og_cand_id = f"{sid}_og_{ts}"
                    try:
                        og_quality = await asyncio.to_thread(_assess, str(ref.local_path or ""))
                        og_checks = og_quality.to_dict() if og_quality else {}
                        og_score = og_quality.quality_score if og_quality else 0.0
                        og_risks = (list(og_quality.blockers) + list(og_quality.warnings)) if og_quality else []
                    except Exception:
                        og_checks, og_score, og_risks = {}, 0.0, []
                    candidates.append({
                        "candidate_id": og_cand_id,
                        "scene_id": sid,
                        "image_path": str(getattr(ref, "local_path", "") or ""),
                        "image_url": str(getattr(ref, "url", "") or ""),
                        "source": "news_og",
                        "why_suggested": "Imagen og:image del artículo original",
                        "rights_warning": (
                            f"Imagen externa — verifica derechos antes de publicar. "
                            f"Fuente: {getattr(ref, 'source_domain', 'desconocida')}"
                        ),
                        "prompt": "",
                        "negative_prompt": "",
                        "model_used": "",
                        "model_params": {"source_url": getattr(ref, "url", "")},
                        "quality_score": og_score,
                        "quality_checks": og_checks,
                        "visual_risks": og_risks,
                        "approved": False,
                        "rejected": False,
                        "rejection_reason": None,
                    })

                def _save_cands(s):
                    job = s["jobs"].get(job_id, {})
                    scenes_dict = job.get("scenes", {})
                    if sid in scenes_dict:
                        scenes_dict[sid]["image_candidates"] = (
                            scenes_dict[sid].get("image_candidates", []) + candidates
                        )
                update_state(_save_cands)
                logger.info(f"[PhaseA] {sid}: {len(candidates)} candidate(s) saved")

            scene_tasks = [_gen_scene(ss) for ss in scene_states]
            await asyncio.gather(*scene_tasks)

            # ---- Pause here — await human visual approval ----
            def _mark_awaiting(s):
                job = s["jobs"].get(job_id, {})
                job["visual_approval_required"] = True
                job["visual_approved_at"] = None
                _append_event(job, "awaiting_visual_approval",
                              "Imágenes generadas — esperando aprobación visual")
            update_state(_mark_awaiting)
            set_job_status(job_id, "awaiting_visual_approval",
                           "Imágenes listas para revisión — aprueba cada escena para generar el video")
            logger.info(f"[PhaseA] Job {job_id} ready for visual approval")

        except Exception as e:
            logger.exception(f"[PhaseA] Job {job_id} failed")
            set_job_status(job_id, "failed", str(e))
            def _mark_fail_a(s):
                s["jobs"][job_id]["error"] = str(e)
            update_state(_mark_fail_a)


async def run_pipeline_phase_b(job_id: str) -> None:
    """Phase B: Seedance + TTS + Compose.

    Reads the selected ImageCandidate per scene and passes the local image_path
    to Seedance as input (no ephemeral CDN URLs). Runs exactly the same
    compose + QA + publish flow as run_video_pipeline.
    """
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        logger.error(f"[PhaseB] Job {job_id} not found")
        return

    opts = (job.get("options") or job.get("_options") or {})
    try:
        cfg = validate_and_fix(VideoConfig.from_options_dict(opts))
    except ValidationError as ve:
        set_job_status(job_id, "failed", str(ve))
        return

    style_name = cfg.style if cfg.style in STYLE_VARIANTS else _env_default_style()
    if style_name not in STYLE_VARIANTS:
        style_name = "caricature"

    # Reconstruct anchor + item from job state
    anchor_id = job.get("anchor_id", "")
    from brand_style import ANCHORS as _ANCHORS
    anchor = next((a for a in _ANCHORS if a.id == anchor_id), _ANCHORS[0])

    news_title = job.get("title", "")
    news_source = job.get("source", "")
    news_url = job.get("news_url", "")

    artifacts_dir = ROOT / "video_output" / "artifacts" / job_id
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    async with GEN_LOCK:
        try:
            # Build prompts dict with local image paths from selected candidates
            scenes_raw = job.get("scenes", {})
            prompts: Dict[str, Any] = {}

            for scene_id, scene_data in scenes_raw.items():
                if not isinstance(scene_data, dict):
                    continue
                selected_id = scene_data.get("selected_image_candidate_id")
                candidates = scene_data.get("image_candidates", [])
                selected_cand = next(
                    (c for c in candidates if c.get("candidate_id") == selected_id),
                    None,
                )
                image_path = (selected_cand or {}).get("image_path", "")

                prompts[scene_id] = {
                    "imagen_prompt": scene_data.get("visual_prompt", ""),
                    "motion_prompt": scene_data.get("motion_prompt", ""),
                    "audio_script": scene_data.get("voiceover_text", ""),
                    "emotion": scene_data.get("emotion", "neutral"),
                    # Phase B: pass local image path — orchestrator handles upload to Replicate
                    "anchor_portrait_url" if (selected_cand or {}).get("source") == "anchor_portrait"
                    else "_local_image_path": image_path,
                }
                # Inject local path in the standard key the orchestrator reads
                if image_path:
                    prompts[scene_id]["_local_image_path"] = image_path

            # Voice params
            voice_id = cfg.voice_id or pick_voice_id_for(anchor, dict(os.environ))
            prompts["voice_params"] = {"voice_id": voice_id, "language_boost": "Spanish"}

            # ---- Video + audio generation ----
            if cfg.enable_video:
                set_job_status(job_id, "video_generating", "Animando escenas con Seedance")
            else:
                set_job_status(job_id, "image_generating", "Preparando imágenes para composición")

            from brand_style import STYLE_VARIANTS as _SV
            style_obj = _SV.get(style_name)
            brand_style_obj = (
                __import__("brand_style").BrandStyle.vertical()
                if cfg.vertical else __import__("brand_style").BrandStyle()
            )

            # Build the image_urls dict from local paths so orchestrate_parallel
            # can pass them into Seedance. Local paths are accepted since we patched
            # _animate_single to wrap them in Path() → Replicate SDK auto-uploads.
            scene_entries = sorted(
                [(k, v) for k, v in prompts.items() if k.startswith("escena_")]
            )
            image_prompts = [v.get("imagen_prompt", "") for _, v in scene_entries]
            motion_prompts = [v.get("motion_prompt", "") for _, v in scene_entries]
            audio_scripts = [v.get("audio_script", "") for _, v in scene_entries]
            emotions = [v.get("emotion", "auto") for _, v in scene_entries]
            local_image_paths = [v.get("_local_image_path", "") for _, v in scene_entries]

            orch = ReplicateOrchestrator(ReplicateConfig(
                api_token=os.environ["REPLICATE_API_TOKEN"],
                enable_video=cfg.enable_video,
                enable_lip_sync=cfg.enable_lip_sync,
                video_model=cfg.video_model,
                video_aspect_ratio=cfg.video_aspect_ratio,
                video_duration=cfg.scene_duration_secs,
                narrative_mode=cfg.narrative_mode,
                voice_model=cfg.voice_model,
                xtts_language=cfg.xtts_language,
                xtts_cleanup_voice=cfg.xtts_cleanup_voice,
            ))

            cover_params = None
            if cfg.generate_cover and style_obj:
                from cover_text import cover_text_from_scenes
                cover_params = {
                    "news_title": news_title,
                    "anchor": anchor,
                    "style": style_obj,
                    "narrative_mode": cfg.narrative_mode,
                    "brand_style": brand_style_obj,
                    "cover_text": cover_text_from_scenes(scenes_raw, news_title),
                    "filename": f"cover_{job_id}.jpg",
                    "ffmpeg_bin": __import__("video_compositor").FFMPEG_BIN,
                }

            # Pass local image paths as pre-generated image URLs so Seedance gets them
            # (orchestrate_parallel accepts pre-supplied image URLs via anchor_portrait_urls
            #  or reference_image_urls; here we re-use anchor_portrait_urls as a carrier
            #  since Phase A already downloaded the selected images to disk)
            prompts_for_orch = dict(prompts)
            for i, (scene_id, _) in enumerate(scene_entries):
                local_path = local_image_paths[i]
                if local_path and os.path.isfile(local_path):
                    prompts_for_orch[scene_id]["anchor_portrait_url"] = local_path

            elementos = await orch.orchestrate_parallel(prompts_for_orch, cover_params=cover_params)
            if not await orch.validate_outputs(elementos):
                raise RuntimeError("validate_outputs failed")

            # ---- Compose ----
            set_job_status(job_id, "composing", "Componiendo video con FFmpeg")
            compositor = VideoCompositor(
                BrandingConfig(
                    colors={"primary": "#235B4E", "accent": "#9F2241", "bg": "#000000"},
                    vertical=cfg.vertical,
                ),
                news_title=news_title,
                news_source=news_source,
                anchor=anchor,
                target_lufs=cfg.target_loudness_lufs,
                true_peak=cfg.true_peak_db,
            )
            composed = await asyncio.to_thread(compositor.compose_with_audio, elementos)
            result = await asyncio.to_thread(compositor.export_mp4, composed)

            run_log = RunLogger()
            run_log.fetched([NewsItem(
                title=news_title, url=news_url, source=news_source,
                published_at="", snippet="", body="", region_hits=[],
            )])
            archived = run_log.video(1, news_title, result, Path(result["video_path"]))

            # ---- Quality gate ----
            set_job_status(job_id, "final_qa", "Verificando calidad del video")
            quality_report = score_video(
                str(archived),
                job_id=job_id,
                expected_aspect=cfg.video_aspect_ratio,
                min_duration_secs=float(cfg.scene_count * cfg.scene_duration_secs) * 0.7,
            )
            quality_report_path = save_quality_report(quality_report, artifacts_dir)

            # ---- Overlays ----
            overlays_video_path: Optional[str] = None
            job_overlays_dicts: List[Dict[str, Any]] = []
            if cfg.render_overlays:
                try:
                    set_job_status(job_id, "rendering_overlays", "Generando subtítulos y overlays")
                    _scenes_dict = (load_state()["jobs"].get(job_id) or {}).get("scenes", {})
                    from subtitle_generator import generate_overlays_for_job as _gen_ov
                    job_overlays = _gen_ov(
                        _scenes_dict,
                        cta_text=cfg.cta_text,
                        show_source_label=cfg.show_source_label,
                        source_label_text=cfg.source_label_text,
                        subtitle_style=cfg.subtitle_style,
                        generate_subtitles_flag=cfg.generate_subtitles,
                    )
                    job_overlays_dicts = overlays_to_dicts(job_overlays)
                    if job_overlays:
                        ov_out = str(archived).replace(".mp4", "_overlays.mp4")
                        ov_width = 1080 if cfg.vertical else 1920
                        ov_height = 1920 if cfg.vertical else 1080
                        overlays_video_path = await asyncio.to_thread(
                            render_overlays,
                            str(archived), job_overlays, ov_out,
                            ov_width, ov_height, cfg.platform, cfg.video_aspect_ratio,
                        )
                        if overlays_video_path == str(archived):
                            overlays_video_path = None
                except Exception as ov_exc:
                    logger.warning(f"[PhaseB] {job_id}: overlay render failed: {ov_exc}")

            # ---- Music ----
            music_mix_report: Optional[AudioMixReport] = None
            music_video_path: Optional[str] = None
            if cfg.background_music_enabled:
                try:
                    set_job_status(job_id, "mixing_music", "Mezclando música de fondo")
                    mix_input = overlays_video_path or str(archived)
                    mix_output = mix_input.replace(".mp4", "_music.mp4")
                    music_mix_report = await asyncio.to_thread(
                        apply_music_to_job,
                        mix_input, mix_output,
                        music_style=cfg.music_style,
                        music_volume_db=cfg.music_volume_db,
                        ducking_enabled=cfg.ducking_enabled,
                        ducking_reduction_db=cfg.ducking_reduction_db,
                        target_loudness_lufs=cfg.target_loudness_lufs,
                        true_peak_db=cfg.true_peak_db,
                    )
                    if music_mix_report.music_applied:
                        music_video_path = mix_output
                except Exception as music_exc:
                    logger.warning(f"[PhaseB] {job_id}: music mix failed: {music_exc}")

            cover_path = elementos.get("cover")

            # ---- Gate de viralidad ----
            from virality_scorer import score_virality, finalize_virality
            _final_video = music_video_path or overlays_video_path or str(archived)
            _scenes_for_vir = (load_state()["jobs"].get(job_id) or {}).get("scenes", {})
            virality_report = score_virality(
                _scenes_for_vir,
                duration_secs=quality_report.duration_secs or 0,
                has_audio=quality_report.has_audio,
                news_source=news_source,
                min_score=getattr(cfg, "virality_min_score", 65),
            )
            virality_status, virality_report = await asyncio.to_thread(
                finalize_virality, virality_report, _final_video,
                getattr(cfg, "virality_min_score", 65),
            )

            def mark_done_b(s):
                job_entry = s["jobs"][job_id]
                job_entry["video_path"] = str(archived)
                job_entry["finished"] = datetime.now().isoformat()
                job_entry["visual_approved_at"] = datetime.now().isoformat()
                job_entry["quality"] = {
                    "overall_score": quality_report.overall_score,
                    "approved": quality_report.approved_for_export,
                    "blocking_issues": quality_report.blocking_issues,
                    "warnings": quality_report.warnings,
                    "aspect_ratio": quality_report.aspect_ratio,
                    "duration_secs": quality_report.duration_secs,
                    "has_audio": quality_report.has_audio,
                    "audio_codec": quality_report.audio_codec,
                    "audio": quality_report.audio,
                }
                job_entry["virality"] = virality_report.to_dict()
                if cover_path:
                    job_entry["cover_path"] = cover_path
                if job_overlays_dicts:
                    job_entry["overlays"] = job_overlays_dicts
                if overlays_video_path:
                    job_entry["overlays_video_path"] = overlays_video_path
                if music_mix_report:
                    job_entry["audio_mix_report"] = music_mix_report.to_dict()
                if music_video_path:
                    job_entry["music_video_path"] = music_video_path

                checklist = build_publication_checklist(job_entry)
                job_entry["publication_checklist"] = checklist.to_dict()

                uses_test_asset = bool(music_mix_report and music_mix_report.is_test_asset)
                _vir_block = virality_status == "needs_review"
                if (cfg.require_manual_approval and uses_test_asset) or _vir_block:
                    job_entry["status"] = "needs_review"
                    reasons = []
                    if cfg.require_manual_approval and uses_test_asset:
                        reasons.append("música de prueba")
                    if _vir_block:
                        gf = virality_report.gate_failures
                        reasons.append("viralidad baja: " + (", ".join(gf) if gf else f"score {virality_report.score}/100"))
                    job_entry["needs_review_reason"] = "; ".join(reasons)
                    _append_event(job_entry, "needs_review", "Requiere revisión: " + "; ".join(reasons))
                else:
                    job_entry["status"] = "done"
                    _append_event(job_entry, "done", f"Video generado (viralidad {virality_report.score}/100)")

                arts = job_entry.get("run_artifacts", {})
                arts["final_video_path"] = str(archived)
                arts["quality_report_json"] = str(quality_report_path)
                if cover_path:
                    arts["cover_path"] = cover_path
                if overlays_video_path:
                    arts["overlays_video_path"] = overlays_video_path
                if music_video_path:
                    arts["music_video_path"] = music_video_path
                if music_mix_report:
                    arts["audio_mix_report"] = music_mix_report.to_dict()
                job_entry["run_artifacts"] = arts
            update_state(mark_done_b)

        except Exception as e:
            logger.exception(f"[PhaseB] Job {job_id} failed")
            set_job_status(job_id, "failed", str(e))
            def _mark_fail_b(s):
                s["jobs"][job_id]["error"] = str(e)
            update_state(_mark_fail_b)


# ---------- Auth ----------
#
# Public hosting requires gating expensive endpoints — Replicate jobs cost
# real money. We use HTTP Basic auth with a single shared password from the
# WEBAPP_PASSWORD env var. Set it in .env on the Mac mini and share with
# friends. If unset, the app falls back to OPEN MODE (logs a warning) so
# local development still works without auth headaches.
#
# Auth scope:
#   - /         GET  → REQUIRES auth (the swipe UI)
#   - /refresh  POST → REQUIRES auth
#   - /decide   POST → REQUIRES auth (this is what costs money)
#   - /queue           READ-ONLY but auth still required (it shows pending jobs)
#   - /videos          PUBLIC (anyone with the link can view produced videos)
#   - /video/<id>      PUBLIC (the actual mp4 — share with friends)
#   - /health          PUBLIC

WEBAPP_PASSWORD = os.environ.get("WEBAPP_PASSWORD", "").strip()
WEBAPP_USERNAME = os.environ.get("WEBAPP_USERNAME", "voz").strip()

if not WEBAPP_PASSWORD:
    logger.warning(
        "⚠️  WEBAPP_PASSWORD not set — running in OPEN MODE. "
        "Set it in .env before exposing the app to the public internet."
    )


def require_auth(request: Request) -> None:
    """Dependency: require HTTP Basic credentials. No-op if no password set."""
    if not WEBAPP_PASSWORD:
        return

    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": 'Basic realm="Voz del Pueblo"'},
        )
    try:
        decoded = b64decode(header.split(" ", 1)[1]).decode("utf-8")
        user, _, password = decoded.partition(":")
    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Malformed credentials",
            headers={"WWW-Authenticate": 'Basic realm="Voz del Pueblo"'},
        )

    # Constant-time compare to keep timing leaks off the table.
    user_ok = secrets.compare_digest(user, WEBAPP_USERNAME)
    pass_ok = secrets.compare_digest(password, WEBAPP_PASSWORD)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=401,
            detail="Wrong username or password",
            headers={"WWW-Authenticate": 'Basic realm="Voz del Pueblo"'},
        )


# ---------- App ----------

app = FastAPI(title="VOZ DEL PUEBLO")
templates = Jinja2Templates(directory=str(ROOT / "webapp" / "templates"))
app.mount("/static", StaticFiles(directory=str(ROOT / "webapp" / "static")), name="static")


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, _: None = Depends(require_auth)):
    state = load_state()
    run_id = state.get("current_run")
    items = state.get("news_by_run", {}).get(run_id, []) if run_id else []
    decisions = state.get("decisions", {})
    # Show only items the user hasn't decided on yet.
    pending = [i for i in items if i["url"] not in decisions]
    # Current generation settings — read from session state with env fallback.
    settings = state.get("settings", {}) or {}
    radar_stats = state.get("radar_stats", {})
    # Channel Engine — cargar canales disponibles
    try:
        from channel_engine import get_registry
        _reg = get_registry()
        available_channels = [(cid, _reg.get(cid).display_name) for cid in _reg.list()]
    except Exception:
        available_channels = []
    current_channel_id = settings.get("channel_id", "qroo_noticias")
    return templates.TemplateResponse("index.html", {
        "request": request,
        "pending": pending,
        "radar_stats": radar_stats,
        "total": len(items),
        "decided": len(decisions),
        "queue_size": sum(1 for j in state.get("jobs", {}).values() if j["status"] in ("queued", "running")),
        "videos_ready": sum(1 for j in state.get("jobs", {}).values() if j["status"] == "done"),
        "style_options": list(STYLE_VARIANTS.keys()),
        "current_style": settings.get("style", _env_default_style()),
        "current_lipsync": settings.get("lipsync", _env_flag("WEBAPP_LIPSYNC")),
        "current_vertical": settings.get("vertical", _env_flag("WEBAPP_VERTICAL")),
        "current_narrative_mode": settings.get("narrative_mode", "anchor_camera"),
        "current_scene_count": settings.get("scene_count", 3),
        "current_video_model": settings.get("video_model", "seedance-2-pro"),
        "current_generate_cover": settings.get("generate_cover", True),
        "current_background_music_enabled": settings.get("background_music_enabled", False),
        "current_music_style": settings.get("music_style", "news"),
        "current_ducking_enabled": settings.get("ducking_enabled", True),
        "current_target_loudness_lufs": settings.get("target_loudness_lufs", -16.0),
        "current_require_manual_approval": settings.get("require_manual_approval", False),
        "current_applied_preset": settings.get("applied_preset", ""),
        "current_settings": settings,
        "has_real_music": has_real_tracks(),
        "music_styles": [
            ("news", "Noticias (uptempo)"),
            ("cinematic", "Cinemático"),
            ("urgent", "Urgente / Alerta"),
            ("emotional", "Emocional"),
            ("neutral", "Neutral / Fondo"),
        ],
        "presets": [p.to_dict() for p in list_presets()],
        "available_channels": available_channels,
        "current_channel_id": current_channel_id,
        "narrative_modes": [
            ("anchor_camera", "Ancla en Cámara"),
            ("voiceover_only", "Solo Voz en Off"),
            ("hybrid_reportage", "Híbrido Reportaje"),
        ],
        "video_models": [
            ("seedance-2-pro", "Seedance 2.0 Pro (~$0.40/escena)"),
            ("seedance-1-pro", "Seedance 1 Pro (~$0.25/escena)"),
            ("higgsfield-seedance-2", "Higgsfield Seedance 2.0 (vía CLI · fallos auto-reembolsan)"),
            ("veo-3-lite", "Veo 3.1 lite (~$0.50/escena) [experimental]"),
            ("disabled", "Sin video — solo imágenes (~$0.02/escena)"),
        ],
    })


@app.post("/settings", response_class=RedirectResponse)
async def update_settings(
    request: Request,
    _: None = Depends(require_auth),
    style: str = Form("caricature"),
    lipsync: str = Form(""),
    vertical: str = Form(""),
    narrative_mode: str = Form("anchor_camera"),
    scene_count: str = Form("3"),
    video_model: str = Form("seedance-2-pro"),
    channel_id: str = Form("qroo_noticias"),
    voice_model: str = Form("minimax"),
    xtts_language: str = Form("es"),
    xtts_cleanup_voice: str = Form(""),
    generate_cover: str = Form("on"),
    background_music_enabled: str = Form(""),
    music_style: str = Form("news"),
    ducking_enabled: str = Form("on"),
    target_loudness_lufs: str = Form("-16.0"),
    require_manual_approval: str = Form(""),
):
    """Persist generation settings so subsequent /decide calls pick them up."""
    new_style = style if style in STYLE_VARIANTS else "caricature"
    try:
        n_scenes = max(3, min(8, int(scene_count)))
    except (TypeError, ValueError):
        n_scenes = 3
    try:
        loudness = max(-40.0, min(-6.0, float(target_loudness_lufs)))
    except (TypeError, ValueError):
        loudness = -16.0

    def mut(state):
        prev = state.get("settings", {}) or {}
        state["settings"] = {
            "style": new_style,
            "lipsync": lipsync == "on",
            "vertical": vertical == "on",
            "narrative_mode": narrative_mode,
            "scene_count": n_scenes,
            "video_model": video_model if video_model in ("seedance-2-pro", "seedance-1-pro", "veo-3-lite", "higgsfield-seedance-2", "disabled") else "seedance-2-pro",
            "voice_model": voice_model if voice_model in ("minimax", "xtts-v2", "elevenlabs") else "minimax",
            "xtts_language": xtts_language if xtts_language else "es",
            "xtts_cleanup_voice": xtts_cleanup_voice == "on",
            "generate_cover": generate_cover != "off",
            "background_music_enabled": background_music_enabled == "on",
            "music_style": music_style,
            "ducking_enabled": ducking_enabled == "on",
            "target_loudness_lufs": loudness,
            "require_manual_approval": require_manual_approval == "on",
            "channel_id": channel_id,
            # preserve fields that aren't in the form
            "applied_preset": prev.get("applied_preset", ""),
            "quality_preset": prev.get("quality_preset", ""),
        }
    update_state(mut)
    return RedirectResponse(url="/", status_code=303)


@app.post("/refresh", response_class=RedirectResponse)
async def refresh(_: None = Depends(require_auth)):
    """Refetch RSS + score, replace current_run."""
    items = await asyncio.to_thread(
        fetch_google_news, since_days=2, max_items=30, require_region_hit=True
    )
    weights = load_weights()
    scored = score_items(items, weights)[:15]
    enriched = enrich_scored_items(scored)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    radar = compute_radar_stats(enriched)

    def mut(state):
        state["current_run"] = run_id
        state["news_by_run"][run_id] = [e.to_dict() for e in enriched]
        state["radar_stats"] = radar
    update_state(mut)
    return RedirectResponse(url="/", status_code=303)


@app.post("/decide")
async def decide(
    request: Request,
    background_tasks: BackgroundTasks,
    url: str = Form(...),
    accept: str = Form(...),  # "yes" | "no"
    _: None = Depends(require_auth),
):
    state = load_state()
    accepted = accept == "yes"
    item_data = None
    for ri in state.get("news_by_run", {}).get(state.get("current_run") or "", []):
        if ri["url"] == url:
            item_data = ri
            break
    if not item_data:
        raise HTTPException(404, "Item not found in current run")

    def mut(s):
        s["decisions"][url] = accepted

    if accepted:
        job_id = uuid.uuid4().hex[:10]
        # Snapshot the user's current settings so this specific job uses them
        # even if the user toggles them between dispatching and execution.
        current_settings = state.get("settings", {}) or {}
        from credibility import credibility_for_item
        item_with_opts = {**item_data, "_credibility": credibility_for_item(item_data), "_options": {
            "style": current_settings.get("style", _env_default_style()),
            "lipsync": current_settings.get("lipsync", _env_flag("WEBAPP_LIPSYNC")),
            "vertical": current_settings.get("vertical", _env_flag("WEBAPP_VERTICAL")),
            "narrative_mode": current_settings.get("narrative_mode", "anchor_camera"),
            "scene_count": current_settings.get("scene_count", 3),
            "video_model": current_settings.get("video_model", "seedance-2-pro"),
            "generate_cover": current_settings.get("generate_cover", True),
            # M12 overlays
            "generate_subtitles": current_settings.get("generate_subtitles", True),
            "subtitle_style": current_settings.get("subtitle_style", "tiktok_bold"),
            "show_source_label": current_settings.get("show_source_label", True),
            "source_label_text": current_settings.get("source_label_text", ""),
            "cta_text": current_settings.get("cta_text", ""),
            "render_overlays": current_settings.get("render_overlays", True),
            # M13 music
            "background_music_enabled": current_settings.get("background_music_enabled", False),
            "music_style": current_settings.get("music_style", "news"),
            "ducking_enabled": current_settings.get("ducking_enabled", True),
            "target_loudness_lufs": current_settings.get("target_loudness_lufs", -16.0),
            # M14 presets / approval
            "require_manual_approval": current_settings.get("require_manual_approval", False),
            "quality_preset": current_settings.get("quality_preset", ""),
            "applied_preset": current_settings.get("applied_preset", ""),
            "channel_id": current_settings.get("channel_id", "qroo_noticias"),
        }}

        def mut_with_job(s):
            mut(s)
            s["jobs"][job_id] = {
                "status": "queued",
                "news_url": item_data["url"],
                "title": item_data["title"],
                "source": item_data["source"],
                "video_path": None,
                "error": None,
                "started": None,
                "finished": None,
                "created": datetime.now().isoformat(),
                "options": item_with_opts["_options"],
            }
            s["job_order"].insert(0, job_id)
        update_state(mut_with_job)

        # Fire-and-forget background job. Phase A generates images and pauses
        # at awaiting_visual_approval. Phase B is triggered manually via
        # POST /api/job/{job_id}/video/generate after the operator approves images.
        background_tasks.add_task(run_pipeline_phase_a, job_id, item_with_opts)
    else:
        update_state(mut)

    # Learn from this decision.
    nw = update_weights_from_feedback(
        load_weights(),
        [(NewsItem(
            title=item_data["title"], url=item_data["url"], source=item_data["source"],
            published_at=item_data["published_at"], snippet=item_data["snippet"], body="",
            region_hits=item_data["region_hits"],
        ), accepted)],
    )
    save_weights(nw)

    return RedirectResponse(url="/", status_code=303)


@app.get("/queue", response_class=HTMLResponse)
async def queue_view(request: Request, _: None = Depends(require_auth)):
    state = load_state()
    jobs = []
    for jid in state.get("job_order", []):
        job = state["jobs"].get(jid)
        if job:
            jobs.append({"id": jid, **job})
    return templates.TemplateResponse("queue.html", {"request": request, "jobs": jobs})


@app.get("/api/queue")
async def queue_json(_: None = Depends(require_auth)):
    """Polled by the queue view for live updates."""
    state = load_state()
    out = []
    for jid in state.get("job_order", []):
        job = state["jobs"].get(jid)
        if job:
            out.append({"id": jid, **job})
    return JSONResponse(out)


@app.get("/videos", response_class=HTMLResponse)
async def videos_view(request: Request):
    state = load_state()
    items = []
    for jid in state.get("job_order", []):
        job = state["jobs"].get(jid)
        if job and job["status"] == "done" and job.get("video_path"):
            items.append({"id": jid, **job})
    return templates.TemplateResponse("videos.html", {"request": request, "items": items})


@app.get("/video/{job_id}")
async def video_file(job_id: str):
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job or job["status"] != "done" or not job.get("video_path"):
        raise HTTPException(404)
    path = Path(job["video_path"])
    if not path.exists():
        raise HTTPException(410, "Video file missing")
    return FileResponse(str(path), media_type="video/mp4")


@app.get("/job/{job_id}", response_class=HTMLResponse)
async def job_detail(job_id: str, request: Request, _: None = Depends(require_auth)):
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")

    opts = job.get("options", {}) or {}
    narrative_mode = opts.get("narrative_mode", "anchor_camera")
    scene_count = opts.get("scene_count", 3)
    video_model = opts.get("video_model", "seedance-2-pro")
    lipsync = bool(opts.get("lipsync", False))

    video_model_labels = {
        "seedance-1-pro": "Seedance 1 Pro",
        "seedance-2-pro": "Seedance 2.0 Pro",
        "veo-3-lite": "Veo 3.1 lite",
        "disabled": "Sin video",
    }

    # Build pipeline steps for the status table
    status = job.get("status", "queued")
    def _step(label, detail, done=False, failed=False):
        if failed:
            s = "failed"
        elif done:
            s = "done"
        elif status == "running":
            s = "running"
        else:
            s = "queued"
        return {"label": label, "status": s, "detail": detail}

    is_done = status == "done"
    is_failed = status == "failed"
    # Phase A statuses: script + image generation already completed
    PHASE_A_DONE_STATUSES = {
        "awaiting_visual_approval", "video_generating", "composing",
        "audio_qa", "cover_generating", "final_qa", "done",
    }
    # Phase B started
    PHASE_B_RUNNING_STATUSES = {
        "video_generating", "composing", "audio_qa", "cover_generating", "final_qa",
    }
    phase_a_done = status in PHASE_A_DONE_STATUSES
    phase_b_running = status in PHASE_B_RUNNING_STATUSES
    steps = [
        {"label": "Noticia / Brief", "status": "done", "detail": job.get("title", "")[:80]},
        {"label": "ScriptWriter (Claude)",
         "status": "done" if phase_a_done or is_done else "queued",
         "detail": f"{narrative_mode.replace('_',' ')} · {scene_count} escenas"},
        {"label": "FLUX Imágenes",
         "status": "done" if phase_a_done or is_done else ("running" if status == "image_generating" else "queued"),
         "detail": f"{scene_count} prompts"},
        {"label": "Selección visual",
         "status": ("done" if phase_b_running or is_done else
                    ("running" if status == "awaiting_visual_approval" else "queued")),
         "detail": ("aprobada" if phase_b_running or is_done else
                    ("esperando aprobación operador" if status == "awaiting_visual_approval" else "pendiente"))},
        {"label": f"Video ({video_model_labels.get(video_model, video_model)})",
         "status": "done" if is_done else ("running" if status == "video_generating" else "queued"),
         "detail": f"{scene_count} clips · {'9:16' if opts.get('vertical') else '16:9'}"},
        {"label": "MiniMax TTS",
         "status": "done" if is_done else ("running" if status in ("video_generating", "composing") else "queued"),
         "detail": f"{scene_count} audios"},
        {"label": "Lip-sync (Wav2Lip)",
         "status": "done" if (is_done and lipsync) else ("skipped" if not lipsync else "queued"),
         "detail": "activado" if lipsync else "desactivado"},
        {"label": "Compositor + Brand Pass",
         "status": "done" if is_done else ("running" if status == "composing" else "queued"),
         "detail": "FFmpeg"},
        {"label": "Portada TikTok",
         "status": "done" if (is_done and job.get("cover_path")) else "queued",
         "detail": "9:16 estática" if job.get("cover_path") else "no solicitada"},
        {"label": "Audio QA (fade global)",
         "status": "done" if is_done else ("running" if status == "audio_qa" else "queued"),
         "detail": "fade-out 500ms"},
        {"label": "Export MP4",
         "status": "done" if is_done else ("failed" if is_failed else "queued"),
         "detail": job.get("error", "") if is_failed else ("listo" if is_done else "pendiente")},
    ]

    # Colorear nodos del grafo según estado del job
    node_colors = []
    if is_done:
        node_colors = [("B", "#4F8C53"), ("C", "#4F8C53"), ("D", "#4F8C53"),
                       ("E", "#4F8C53"), ("G", "#4F8C53"), ("H", "#4F8C53"), ("J", "#4F8C53")]
    elif is_failed:
        node_colors = [("B", "#B7472F")]

    # Scenes data for the scenes table
    scenes_raw = job.get("scenes", {}) or {}
    scenes_list = sorted(scenes_raw.values(), key=lambda s: s.get("scene_index", 0))

    # Events timeline
    events = job.get("events", []) or []

    # Quality report summary
    quality = job.get("quality", {}) or {}

    # Artifacts
    artifacts = job.get("run_artifacts", {}) or {}

    # Audio mix report
    audio_mix = job.get("audio_mix_report", {}) or {}

    # Publication checklist — use stored if available, otherwise build fresh
    stored_checklist = job.get("publication_checklist")
    if stored_checklist:
        checklist = stored_checklist
    else:
        checklist = build_publication_checklist({"id": job_id, **job}).to_dict()

    # Preset info
    applied_preset_id = (job.get("options", {}) or {}).get("applied_preset", "")
    applied_preset = get_preset(applied_preset_id) if applied_preset_id else None

    # Visual approval counters (for awaiting_visual_approval CTA)
    scenes_total = len(scenes_list)
    scenes_vis_approved = sum(
        1 for s in scenes_list
        if s.get("visual_approval_status") == "approved"
        or s.get("status") in ("skipped", "locked")
    )
    all_visually_approved = scenes_vis_approved >= scenes_total and scenes_total > 0

    return templates.TemplateResponse("job_detail.html", {
        "request": request,
        "job": {"id": job_id, **job},
        "steps": steps,
        "narrative_mode": narrative_mode,
        "scene_count": scene_count,
        "video_model_label": video_model_labels.get(video_model, video_model),
        "lipsync": lipsync,
        "node_colors": node_colors,
        "scenes": scenes_list,
        "events": events,
        "quality": quality,
        "artifacts": artifacts,
        "audio_mix": audio_mix,
        "checklist": checklist,
        "applied_preset": applied_preset.to_dict() if applied_preset else None,
        "scenes_vis_approved": scenes_vis_approved,
        "scenes_total": scenes_total,
        "all_visually_approved": all_visually_approved,
    })


# ---------- M11: Scene editor routes ----------

def _require_job_and_scene(job_id: str, scene_id: str, state: dict):
    """Return (job, scene_dict) or raise HTTPException."""
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    scenes = job.get("scenes") or {}
    if scene_id not in scenes:
        raise HTTPException(404, f"Scene {scene_id!r} not found")
    # Basic sanity check — scene_id must start with "escena_"
    if not scene_id.startswith("escena_"):
        raise HTTPException(400, "Invalid scene_id")
    return job, scenes[scene_id]


@app.get("/job/{job_id}/scene/{scene_id}", response_class=HTMLResponse)
async def scene_detail_view(
    job_id: str, scene_id: str, request: Request, _: None = Depends(require_auth)
):
    state = load_state()
    job, scene_dict = _require_job_and_scene(job_id, scene_id, state)
    opts = job.get("options", {}) or {}
    return templates.TemplateResponse("scene_detail.html", {
        "request": request,
        "job_id": job_id,
        "job_title": job.get("title", ""),
        "scene": scene_dict,
        "scene_id": scene_id,
        "options": opts,
    })


@app.post("/job/{job_id}/scene/{scene_id}/update", response_class=RedirectResponse)
async def scene_update(
    job_id: str,
    scene_id: str,
    request: Request,
    _: None = Depends(require_auth),
    visual_prompt: str = Form(""),
    negative_prompt: str = Form(""),
    motion_prompt: str = Form(""),
    voiceover_text: str = Form(""),
    on_screen_text: str = Form(""),
    duration_secs_configured: str = Form(""),
    video_model: str = Form(""),
    emotion: str = Form(""),
):
    updates = {}
    if visual_prompt:       updates["visual_prompt"] = visual_prompt[:2000]
    if negative_prompt:     updates["negative_prompt"] = negative_prompt[:1000]
    if motion_prompt:       updates["motion_prompt"] = motion_prompt[:500]
    if voiceover_text:      updates["voiceover_text"] = voiceover_text[:3000]
    if on_screen_text:      updates["on_screen_text"] = on_screen_text[:200]
    if duration_secs_configured:
        try:
            updates["duration_secs_configured"] = int(duration_secs_configured)
        except ValueError:
            pass
    if video_model:         updates["video_model"] = video_model
    if emotion:             updates["emotion"] = emotion

    def _mut(s: dict) -> None:
        job = s["jobs"].get(job_id)
        if not job:
            return
        try:
            updated = apply_scene_update(job, scene_id, updates)
            save_scene_to_job(job, updated)
            _append_event(job, "scene_updated", f"Escena {scene_id} editada: {list(updates.keys())}")
        except SceneEditorError as e:
            logger.warning(f"scene_update blocked: {e}")

    update_state(_mut)
    return RedirectResponse(url=f"/job/{job_id}/scene/{scene_id}", status_code=303)


@app.post("/job/{job_id}/scene/{scene_id}/approve", response_class=RedirectResponse)
async def scene_approve(
    job_id: str, scene_id: str, _: None = Depends(require_auth)
):
    def _mut(s: dict) -> None:
        job = s["jobs"].get(job_id)
        if not job:
            return
        try:
            updated = apply_approve(job, scene_id, force=True)
            save_scene_to_job(job, updated)
            _append_event(job, "scene_approved", f"Escena {scene_id} aprobada")
        except SceneEditorError as e:
            logger.warning(f"scene_approve blocked: {e}")
    update_state(_mut)
    return RedirectResponse(url=f"/job/{job_id}", status_code=303)


@app.post("/job/{job_id}/scene/{scene_id}/lock", response_class=RedirectResponse)
async def scene_lock(
    job_id: str, scene_id: str, _: None = Depends(require_auth)
):
    def _mut(s: dict) -> None:
        job = s["jobs"].get(job_id)
        if not job:
            return
        try:
            updated = apply_lock(job, scene_id)
            save_scene_to_job(job, updated)
            _append_event(job, "scene_locked", f"Escena {scene_id} bloqueada")
        except SceneEditorError as e:
            logger.warning(f"scene_lock blocked: {e}")
    update_state(_mut)
    return RedirectResponse(url=f"/job/{job_id}", status_code=303)


@app.post("/job/{job_id}/scene/{scene_id}/unlock", response_class=RedirectResponse)
async def scene_unlock(
    job_id: str, scene_id: str, _: None = Depends(require_auth)
):
    def _mut(s: dict) -> None:
        job = s["jobs"].get(job_id)
        if not job:
            return
        try:
            updated = apply_unlock(job, scene_id)
            save_scene_to_job(job, updated)
            _append_event(job, "scene_unlocked", f"Escena {scene_id} desbloqueada")
        except SceneEditorError as e:
            logger.warning(f"scene_unlock blocked: {e}")
    update_state(_mut)
    return RedirectResponse(url=f"/job/{job_id}", status_code=303)


async def _run_scene_regeneration(job_id: str, scene_id: str) -> None:
    """Background task: regenerate image+video+audio for a single scene."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        return

    scenes = job.get("scenes") or {}
    if scene_id not in scenes:
        logger.error(f"regen: scene {scene_id} not in job {job_id}")
        return

    from scene_model import SceneState

    def _mark_regen_start(s: dict) -> None:
        j = s["jobs"].get(job_id)
        if not j:
            return
        sc = j.get("scenes", {}).get(scene_id)
        if sc:
            sc["status"] = "generating_image"
            sc["updated_at"] = datetime.now().isoformat()
        j["status"] = "needs_review"
        _append_event(j, "scene_regen_start", f"Regenerando escena {scene_id}")
    update_state(_mark_regen_start)

    try:
        opts = job.get("options", {}) or {}
        cfg = validate_and_fix(VideoConfig.from_options_dict(opts))

        scene_dict = (load_state()["jobs"].get(job_id, {}).get("scenes") or {}).get(scene_id, {})
        scene = SceneState.from_dict(scene_dict)

        style_name = cfg.style if cfg.style in STYLE_VARIANTS else "caricature"
        brand_style_obj = (
            __import__("brand_style").BrandStyle.vertical()
            if cfg.vertical else __import__("brand_style").BrandStyle()
        )

        async with GEN_LOCK:
            orch = ReplicateOrchestrator(ReplicateConfig(
                api_token=os.environ["REPLICATE_API_TOKEN"],
                enable_video=cfg.enable_video,
                enable_lip_sync=False,
                video_model=scene.video_model,
                video_aspect_ratio=cfg.video_aspect_ratio,
                video_duration=scene.duration_secs_configured,
                narrative_mode=cfg.narrative_mode,
            ))

            # Image
            image_url = await orch._generate_image_url(
                scene.visual_prompt, scene.scene_index,
            )

            video_path: Optional[str] = None
            if cfg.enable_video and scene.video_model != "disabled":
                def _mark_vid(s: dict) -> None:
                    sc = (s["jobs"].get(job_id, {}).get("scenes") or {}).get(scene_id)
                    if sc:
                        sc["status"] = "generating_video"
                        sc["updated_at"] = datetime.now().isoformat()
                update_state(_mark_vid)
                local_img = await orch._download_file(image_url, f"regen_{scene_id}_img.jpg")
                video_path = await orch._animate_single(
                    str(local_img), scene.motion_prompt, scene.scene_index
                )

            def _mark_audio(s: dict) -> None:
                sc = (s["jobs"].get(job_id, {}).get("scenes") or {}).get(scene_id)
                if sc:
                    sc["status"] = "generating_audio"
                    sc["updated_at"] = datetime.now().isoformat()
            update_state(_mark_audio)

            anchor = anchor_for(job.get("title", ""))
            voice_id = pick_voice_id_for(anchor, dict(os.environ))
            audio_path = await orch._generate_single_audio(
                scene.voiceover_text,
                scene.scene_index,
                {"voice_id": voice_id, "language_boost": "Spanish"},
                scene.emotion,
            )

        def _save_regen(s: dict) -> None:
            j = s["jobs"].get(job_id)
            if not j:
                return
            sc = (j.get("scenes") or {}).get(scene_id)
            if not sc:
                return
            sc["image_output_path"] = image_url
            if video_path:
                sc["video_output_path"] = video_path
            sc["audio_output_path"] = audio_path
            sc["status"] = "done"
            sc["updated_at"] = datetime.now().isoformat()
            _append_event(j, "scene_regen_done", f"Escena {scene_id} regenerada (v{sc['version']})")
        update_state(_save_regen)

    except Exception as e:
        logger.exception(f"Scene regen failed: {job_id}/{scene_id}")
        def _fail(s: dict) -> None:
            j = s["jobs"].get(job_id)
            if not j:
                return
            sc = (j.get("scenes") or {}).get(scene_id)
            if sc:
                sc["status"] = "failed"
                sc["error"] = str(e)
                sc["updated_at"] = datetime.now().isoformat()
            _append_event(j, "scene_regen_failed", f"Escena {scene_id} falló: {e}")
        update_state(_fail)


@app.post("/job/{job_id}/scene/{scene_id}/regenerate", response_class=RedirectResponse)
async def scene_regenerate(
    job_id: str,
    scene_id: str,
    background_tasks: BackgroundTasks,
    _: None = Depends(require_auth),
):
    state = load_state()
    _require_job_and_scene(job_id, scene_id, state)

    error_msg: Optional[str] = None

    def _mut(s: dict) -> None:
        nonlocal error_msg
        job = s["jobs"].get(job_id)
        if not job:
            return
        try:
            prepped = prepare_for_regeneration(job, scene_id, notes="manual regen from dashboard")
            save_scene_to_job(job, prepped)
            _append_event(job, "scene_regen_queued", f"Regeneración de {scene_id} encolada (v{prepped.version})")
        except SceneEditorError as e:
            error_msg = str(e)
    update_state(_mut)

    if error_msg:
        raise HTTPException(400, error_msg)

    background_tasks.add_task(_run_scene_regeneration, job_id, scene_id)
    return RedirectResponse(url=f"/job/{job_id}", status_code=303)


async def _run_recompose(job_id: str) -> None:
    """Background task: recompose the final video from current scene outputs."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        return

    readiness = check_recompose_readiness(job)
    if not readiness["can_recompose"]:
        def _fail_recompose(s: dict) -> None:
            j = s["jobs"].get(job_id)
            if j:
                _append_event(j, "recompose_blocked",
                    f"Faltan outputs: {readiness['missing']}")
                j["status"] = "failed"
                j["error"] = f"Recompose blocked: missing outputs for {readiness['missing']}"
        update_state(_fail_recompose)
        return

    for warning in readiness.get("warnings", []):
        logger.warning(f"Recompose job {job_id}: {warning}")

    def _mark_composing(s: dict) -> None:
        j = s["jobs"].get(job_id)
        if j:
            j["status"] = "composing"
            _append_event(j, "recompose_start", "Recomposición iniciada")
    update_state(_mark_composing)

    try:
        opts = job.get("options", {}) or {}
        cfg = validate_and_fix(VideoConfig.from_options_dict(opts))

        elementos = build_elementos_from_scenes(job)

        anchor = anchor_for(job.get("title", ""))

        async with GEN_LOCK:
            compositor = VideoCompositor(
                BrandingConfig(
                    colors={"primary": "#235B4E", "accent": "#9F2241", "bg": "#000000"},
                    vertical=cfg.vertical,
                ),
                news_title=job.get("title", ""),
                news_source=job.get("source", ""),
                anchor=anchor,
                target_lufs=cfg.target_loudness_lufs,
                true_peak=cfg.true_peak_db,
            )
            composed = await asyncio.to_thread(compositor.compose_with_audio, elementos)
            result = await asyncio.to_thread(compositor.export_mp4, composed)

        # Quality gate
        artifacts_dir = ROOT / "video_output" / "artifacts" / job_id
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        quality_report = score_video(
            str(result.get("video_path", "")),
            job_id=job_id,
            expected_aspect=cfg.video_aspect_ratio,
            min_duration_secs=3.0,
        )
        quality_report_path = save_quality_report(quality_report, artifacts_dir)

        archived_path = result.get("video_path", "")

        # ---- Overlay generation + render for recompose ----
        recompose_overlays_path: Optional[str] = None
        recompose_overlays_dicts: List[Dict[str, Any]] = []
        if cfg.render_overlays:
            try:
                _rc_scenes = (load_state()["jobs"].get(job_id) or {}).get("scenes", {})
                rc_overlays = generate_overlays_for_job(
                    _rc_scenes,
                    cta_text=cfg.cta_text,
                    show_source_label=cfg.show_source_label,
                    source_label_text=cfg.source_label_text,
                    subtitle_style=cfg.subtitle_style,
                    generate_subtitles_flag=cfg.generate_subtitles,
                )
                recompose_overlays_dicts = overlays_to_dicts(rc_overlays)
                if rc_overlays:
                    ov_out = str(archived_path).replace(".mp4", "_overlays.mp4")
                    ov_width = 1080 if cfg.vertical else 1920
                    ov_height = 1920 if cfg.vertical else 1080
                    ov_result = await asyncio.to_thread(
                        render_overlays,
                        str(archived_path), rc_overlays, ov_out,
                        ov_width, ov_height, cfg.platform, cfg.video_aspect_ratio,
                    )
                    if ov_result != str(archived_path):
                        recompose_overlays_path = ov_result
            except Exception as ov_exc:
                logger.warning(f"Recompose {job_id}: overlay render failed (non-fatal): {ov_exc}")

        # ---- Gate de viralidad (recompose) ----
        from virality_scorer import score_virality, finalize_virality
        _rc_final_video = recompose_overlays_path or str(archived_path)
        _rc_scenes_for_vir = (load_state()["jobs"].get(job_id) or {}).get("scenes", {})
        rc_news_source = job.get("source", "")
        rc_virality_report = score_virality(
            _rc_scenes_for_vir,
            duration_secs=quality_report.duration_secs or 0,
            has_audio=quality_report.has_audio,
            news_source=rc_news_source,
            min_score=getattr(cfg, "virality_min_score", 65),
        )
        rc_virality_status, rc_virality_report = await asyncio.to_thread(
            finalize_virality, rc_virality_report, _rc_final_video,
            getattr(cfg, "virality_min_score", 65),
        )

        # Bump export version
        current_version = job.get("final_video_version", 1)
        new_version = current_version + 1

        def _save_recompose(s: dict) -> None:
            j = s["jobs"].get(job_id)
            if not j:
                return
            j["video_path"] = str(archived_path)
            j["final_video_version"] = new_version
            j["finished"] = datetime.now().isoformat()
            j["quality"] = {
                "overall_score": quality_report.overall_score,
                "approved": quality_report.approved_for_export,
                "blocking_issues": quality_report.blocking_issues,
            }
            j["virality"] = rc_virality_report.to_dict()
            if recompose_overlays_dicts:
                j["overlays"] = recompose_overlays_dicts
            if recompose_overlays_path:
                j["overlays_video_path"] = recompose_overlays_path
            arts = j.get("run_artifacts", {})
            arts["quality_report_json"] = str(quality_report_path)
            arts[f"final_video_v{new_version}"] = str(archived_path)
            if recompose_overlays_path:
                arts["overlays_video_path"] = recompose_overlays_path
            j["run_artifacts"] = arts
            if rc_virality_status == "needs_review":
                j["status"] = "needs_review"
                gf = rc_virality_report.gate_failures
                reason = "viralidad baja: " + (", ".join(gf) if gf else f"score {rc_virality_report.score}/100")
                j["needs_review_reason"] = reason
                _append_event(j, "needs_review", "Requiere revisión: " + reason)
            else:
                j["status"] = "done"
                _append_event(j, "recompose_done",
                    f"Recomposición completada (v{new_version}) score={quality_report.overall_score} viralidad={rc_virality_report.score}/100")
        update_state(_save_recompose)

    except Exception as e:
        logger.exception(f"Recompose failed for job {job_id}")
        def _fail(s: dict) -> None:
            j = s["jobs"].get(job_id)
            if j:
                j["status"] = "failed"
                j["error"] = str(e)
                _append_event(j, "recompose_failed", f"Recomposición falló: {e}")
        update_state(_fail)


@app.post("/job/{job_id}/recompose", response_class=RedirectResponse)
async def job_recompose(
    job_id: str,
    background_tasks: BackgroundTasks,
    _: None = Depends(require_auth),
):
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")

    readiness = check_recompose_readiness(job)
    if not readiness["can_recompose"]:
        raise HTTPException(
            400,
            f"Cannot recompose: missing outputs for scenes {readiness['missing']}"
        )

    background_tasks.add_task(_run_recompose, job_id)

    def _mut(s: dict) -> None:
        j = s["jobs"].get(job_id)
        if j:
            _append_event(j, "recompose_queued", "Recomposición encolada desde dashboard")
    update_state(_mut)

    return RedirectResponse(url=f"/job/{job_id}", status_code=303)


@app.post("/job/{job_id}/scene/{scene_id}/overlay/{overlay_id}/update", response_class=RedirectResponse)
async def overlay_update(
    job_id: str,
    scene_id: str,
    overlay_id: str,
    text: str = Form(""),
    approved: str = Form("off"),
    _: None = Depends(require_auth),
):
    """Update a single overlay's text or approval state."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")

    def _mut(s: dict) -> None:
        j = s["jobs"].get(job_id)
        if not j:
            return
        overlays = j.get("overlays", [])
        for ov in overlays:
            if ov.get("overlay_id") == overlay_id and ov.get("scene_id") == scene_id:
                if text.strip():
                    ov["text"] = text.strip()
                ov["approved"] = approved == "on"
                break
        j["overlays"] = overlays
    update_state(_mut)
    return RedirectResponse(url=f"/job/{job_id}/scene/{scene_id}", status_code=303)


@app.post("/job/{job_id}/overlays/regenerate", response_class=RedirectResponse)
async def overlays_regenerate(
    job_id: str,
    _: None = Depends(require_auth),
):
    """Regenerate all overlays for a job from current scene voiceover_text."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")

    scenes_dict = job.get("scenes", {})
    opts = job.get("options") or {}
    try:
        cfg = validate_and_fix(VideoConfig.from_options_dict(opts))
    except Exception:
        cfg = VideoConfig()

    new_overlays = generate_overlays_for_job(
        scenes_dict,
        cta_text=cfg.cta_text,
        show_source_label=cfg.show_source_label,
        source_label_text=cfg.source_label_text,
        subtitle_style=cfg.subtitle_style,
        generate_subtitles_flag=cfg.generate_subtitles,
    )

    def _mut(s: dict) -> None:
        j = s["jobs"].get(job_id)
        if j:
            j["overlays"] = overlays_to_dicts(new_overlays)
            _append_event(j, "overlays_regenerated",
                f"Overlays regenerados: {len(new_overlays)} items")
    update_state(_mut)
    return RedirectResponse(url=f"/job/{job_id}", status_code=303)


@app.post("/job/{job_id}/overlays/render", response_class=RedirectResponse)
async def overlays_render(
    job_id: str,
    background_tasks: BackgroundTasks,
    _: None = Depends(require_auth),
):
    """Burn current overlays into the final video (background task)."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if not job.get("video_path"):
        raise HTTPException(400, "No final video to overlay")
    if not job.get("overlays"):
        raise HTTPException(400, "No overlays generated yet — regenerate first")

    background_tasks.add_task(_run_overlay_render, job_id)

    def _mut(s: dict) -> None:
        j = s["jobs"].get(job_id)
        if j:
            _append_event(j, "overlay_render_queued", "Renderizado de overlays encolado")
    update_state(_mut)
    return RedirectResponse(url=f"/job/{job_id}", status_code=303)


async def _run_overlay_render(job_id: str) -> None:
    """Background task: burn overlays into final video."""
    try:
        state = load_state()
        job = state["jobs"].get(job_id, {})
        video_path = job.get("video_path", "")
        overlays_raw = job.get("overlays", [])
        opts = job.get("options") or {}

        if not video_path or not overlays_raw:
            return

        try:
            cfg = validate_and_fix(VideoConfig.from_options_dict(opts))
        except Exception:
            cfg = VideoConfig()

        job_overlays = overlays_from_dicts(overlays_raw)
        ov_out = str(video_path).replace(".mp4", "_overlays.mp4")
        ov_width = 1080 if cfg.vertical else 1920
        ov_height = 1920 if cfg.vertical else 1080

        result_path = await asyncio.to_thread(
            render_overlays,
            video_path, job_overlays, ov_out,
            ov_width, ov_height, cfg.platform, cfg.video_aspect_ratio,
        )

        def _save(s: dict) -> None:
            j = s["jobs"].get(job_id)
            if not j:
                return
            if result_path != video_path:
                j["overlays_video_path"] = result_path
                arts = j.get("run_artifacts", {})
                arts["overlays_video_path"] = result_path
                j["run_artifacts"] = arts
            _append_event(j, "overlay_render_done", f"Overlays renderizados → {result_path}")
        update_state(_save)

    except Exception as exc:
        logger.exception(f"Overlay render failed for job {job_id}")
        def _fail_ov(s: dict) -> None:
            j = s["jobs"].get(job_id)
            if j:
                _append_event(j, "overlay_render_failed", f"Error renderizando overlays: {exc}")
        update_state(_fail_ov)


@app.get("/cover/{job_id}")
async def cover_file(job_id: str):
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job or not job.get("cover_path"):
        raise HTTPException(404)
    path = Path(job["cover_path"])
    if not path.exists():
        raise HTTPException(410, "Cover file missing")
    return FileResponse(str(path), media_type="image/jpeg")


@app.get("/assets", response_class=HTMLResponse)
async def assets_view(request: Request, _: None = Depends(require_auth)):
    """M14.2 — Asset Manager: shows music assets by category with ffprobe metadata."""
    import subprocess as _sp

    def _probe_duration(path: Path) -> Optional[float]:
        try:
            ffprobe = "ffprobe"
            r = _sp.run(
                [ffprobe, "-v", "quiet", "-show_entries", "format=duration",
                 "-of", "csv=p=0", str(path)],
                capture_output=True, text=True, timeout=10,
            )
            val = r.stdout.strip()
            return round(float(val), 1) if val else None
        except Exception:
            return None

    categories = []
    total_real = 0
    total_test = 0
    for style in sorted(MUSIC_STYLES):
        tracks = list_music_tracks(style)
        entries = []
        for p in tracks:
            test = is_test_asset(p)
            dur = _probe_duration(p)
            size_kb = round(p.stat().st_size / 1024, 1) if p.exists() else 0
            import datetime as _dt
            mtime = _dt.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d") if p.exists() else ""
            entries.append({
                "name": p.name,
                "path": str(p),
                "format": p.suffix.lstrip(".").upper(),
                "size_kb": size_kb,
                "duration_secs": dur,
                "is_test": test,
                "usable": p.exists(),
                "modified": mtime,
            })
            if test:
                total_test += 1
            else:
                total_real += 1
        categories.append({"style": style, "tracks": entries})

    has_real = total_real > 0
    return templates.TemplateResponse("assets.html", {
        "request": request,
        "categories": categories,
        "total_real": total_real,
        "total_test": total_test,
        "has_real": has_real,
    })


@app.get("/api/presets")
async def api_presets(_: None = Depends(require_auth)):
    """M14.3 — Return all presets as JSON."""
    return JSONResponse([p.to_dict() for p in list_presets()])


@app.post("/api/presets/{preset_id}/apply", response_class=RedirectResponse)
async def apply_preset(preset_id: str, _: None = Depends(require_auth)):
    """M14.3 — Apply a preset to the current settings and redirect to /."""
    preset = get_preset(preset_id)
    if not preset:
        raise HTTPException(404, f"Preset '{preset_id}' not found")

    def mut(state):
        current = state.get("settings", {}) or {}
        merged = apply_preset_to_settings(preset_id, current)
        state["settings"] = merged
    update_state(mut)
    logger.info(f"Applied preset: {preset_id}")
    return RedirectResponse(url="/", status_code=303)


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/admin/spend", response_class=HTMLResponse)
async def admin_spend(request: Request, _: None = Depends(require_auth)):
    """Last-14-day Replicate spend, aggregated per day.

    No CSS bells — this is for the operator, not the public. The webapp's
    main / view already gives the polished mobile UI."""
    from spend_logger import summary

    days = 14
    data = summary(days=days)
    sorted_days = sorted(data.keys(), reverse=True)
    total = sum(d["total_usd"] for d in data.values())
    total_calls = sum(d["call_count"] for d in data.values())

    rows = "".join(
        f'<tr><td>{day}</td>'
        f'<td style="text-align:right">${data[day]["total_usd"]:.2f}</td>'
        f'<td style="text-align:right">{data[day]["call_count"]}</td></tr>'
        for day in sorted_days
    )
    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Spend · VOZ DEL PUEBLO</title>
<style>
body {{ font-family: -apple-system, sans-serif; padding: 24px; max-width: 600px; margin: 0 auto; background: #F6F4EE; color: #1A1A1A; }}
h1 {{ font-size: 22px; }}
table {{ width: 100%; border-collapse: collapse; margin-top: 16px; background: white; border-radius: 12px; overflow: hidden; }}
th, td {{ padding: 12px 16px; text-align: left; border-bottom: 1px solid rgba(0,0,0,0.06); }}
th {{ background: #2D5A4E; color: white; }}
.total {{ font-weight: bold; background: rgba(159,34,65,0.08); }}
.note {{ color: #666; font-size: 12px; margin-top: 16px; }}
a {{ color: #2D5A4E; }}
</style></head><body>
<h1>Replicate spend (last {days} days)</h1>
<table>
  <tr><th>Día</th><th style="text-align:right">USD</th><th style="text-align:right">Llamadas</th></tr>
  {rows or '<tr><td colspan="3" style="text-align:center;color:#999">Sin datos aún</td></tr>'}
  <tr class="total"><td>TOTAL</td>
    <td style="text-align:right">${total:.2f}</td>
    <td style="text-align:right">{total_calls}</td></tr>
</table>
<p class="note">Costos estimados a partir de COST_PER_CALL en spend_logger.py.
Para precios reales en tu cuenta, revisa <a href="https://replicate.com/account/billing">replicate.com/account/billing</a>.</p>
<p><a href="/">← Volver</a></p>
</body></html>"""
    return HTMLResponse(html)


# ============================================================
# Visual Selection endpoints (Phase 5)
# ============================================================

@app.get("/job/{job_id}/visuals", response_class=HTMLResponse)
async def visuals_page(job_id: str, request: Request, _: None = Depends(require_auth)):
    """Visual Selection page — review/approve image candidates before spending on Seedance."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    # Normalise title: state stores it as news_title; template uses job.title
    if "title" not in job and "news_title" in job:
        job = dict(job, title=job["news_title"])
    return templates.TemplateResponse("visual_selection.html", {
        "request": request,
        "job_id": job_id,
        "job": job,
        "scenes": job.get("scenes", {}),
    })


@app.get("/api/job/{job_id}/visuals")
async def api_visuals(job_id: str, _: None = Depends(require_auth)):
    """JSON: job status + scenes with all candidates and approval state."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    scenes = job.get("scenes", {})
    pending_count = sum(
        1 for s in scenes.values()
        if isinstance(s, dict) and s.get("visual_approval_status", "pending") != "approved"
        and s.get("status", "") not in ("skipped", "locked")
    )
    return JSONResponse({
        "job_id": job_id,
        "job_status": job.get("status"),
        "visual_approval_required": job.get("visual_approval_required", False),
        "scenes_pending_approval": pending_count,
        "all_approved": pending_count == 0,
        "scenes": scenes,
    })


@app.get("/job/{job_id}/image/{filename}")
async def serve_job_image(
    job_id: str, filename: str, _: None = Depends(require_auth)
):
    """Serve a job-scoped image file. Prevents arbitrary filesystem access."""
    # Sanitize: only allow simple filenames (no path traversal)
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(400, "Invalid filename")
    path = ROOT / "replicate_outputs" / job_id / filename
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "Image not found")
    media_type = "image/png" if filename.endswith(".png") else "image/jpeg"
    return FileResponse(str(path), media_type=media_type)


@app.post("/api/job/{job_id}/scene/{scene_id}/image/generate")
async def generate_image_for_scene(
    job_id: str,
    scene_id: str,
    body: GenerateImageRequest,
    background_tasks: BackgroundTasks,
    _: None = Depends(require_auth),
):
    """Generate 1–4 FLUX candidates for a single scene and append to image_candidates."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    scenes = job.get("scenes", {})
    if scene_id not in scenes:
        raise HTTPException(404, f"Scene {scene_id!r} not found")

    scene_data = scenes[scene_id]
    prompt = body.override_prompt or scene_data.get("visual_prompt", "")
    negative = body.override_negative or scene_data.get("negative_prompt", "")

    opts = job.get("options") or {}
    try:
        cfg = validate_and_fix(VideoConfig.from_options_dict(opts))
    except ValidationError:
        cfg = VideoConfig()

    async def _do_generate():
        orch = ReplicateOrchestrator(ReplicateConfig(
            api_token=os.environ["REPLICATE_API_TOKEN"],
            enable_video=False,
            narrative_mode=cfg.narrative_mode,
        ))
        new_candidates = await orch.generate_scene_candidates(
            job_id=job_id,
            scene_id=scene_id,
            prompt=prompt,
            negative_prompt=negative,
            n_variants=body.variants,
            override_prompt=body.override_prompt,
            override_negative=body.override_negative,
        )
        def _save(s):
            sc = s["jobs"].get(job_id, {}).get("scenes", {}).get(scene_id, {})
            existing = sc.get("image_candidates", [])
            sc["image_candidates"] = existing + new_candidates
            # If prompt was overridden, mark as needs_regen (previous approval stale)
            if body.override_prompt and sc.get("visual_approval_status") == "approved":
                sc["visual_approval_status"] = "needs_regen"
                sc["selected_image_candidate_id"] = None
        update_state(_save)
        logger.info(f"[gen-image] {job_id}/{scene_id}: +{len(new_candidates)} candidates")

    background_tasks.add_task(_do_generate)

    # Return the candidate IDs we're about to create (optimistic, actual saved async)
    return JSONResponse({
        "job_id": job_id,
        "scene_id": scene_id,
        "generating_variants": body.variants,
        "status": "generating",
    }, status_code=202)


@app.post("/api/job/{job_id}/scene/{scene_id}/image/upload")
async def upload_image_for_scene(
    job_id: str,
    scene_id: str,
    file: UploadFile = File(...),
    _: None = Depends(require_auth),
):
    """Upload a user-supplied image as a candidate. Validates format and quality."""
    from webapp.validators.image_quality import validate_upload, IMAGE_MAX_UPLOAD_MB

    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if scene_id not in (job.get("scenes") or {}):
        raise HTTPException(404, f"Scene {scene_id!r} not found")

    # Check content type
    allowed_types = {"image/jpeg", "image/png", "image/webp"}
    if file.content_type not in allowed_types:
        raise HTTPException(415, f"Unsupported media type. Allowed: {allowed_types}")

    # Save to job-scoped directory
    import time as _t
    ts = int(_t.time() * 1000)
    candidate_id = f"{scene_id}_uploaded_{ts}"
    suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(
        file.content_type, ".jpg"
    )
    job_dir = ROOT / "replicate_outputs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    dest = job_dir / f"{candidate_id}{suffix}"

    data = await file.read()
    # Size check
    max_bytes = IMAGE_MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise HTTPException(413, f"File too large (max {IMAGE_MAX_UPLOAD_MB} MB)")

    dest.write_bytes(data)

    # Quality validation
    quality = validate_upload(str(dest))

    risks = list(quality.blockers) + list(quality.warnings)
    candidate = {
        "candidate_id": candidate_id,
        "scene_id": scene_id,
        "image_path": str(dest),
        "image_url": "",
        "source": "uploaded",
        "why_suggested": f"Imagen subida por el operador ({file.filename})",
        "rights_warning": "Imagen subida manualmente — verifica que tengas los derechos para publicar.",
        "prompt": "",
        "negative_prompt": "",
        "model_used": "uploaded",
        "model_params": {"original_filename": file.filename or ""},
        "quality_score": quality.quality_score,
        "quality_checks": quality.to_dict(),
        "visual_risks": risks,
        "approved": False,
        "rejected": False,
        "rejection_reason": None,
    }

    def _save_upload(s):
        sc = s["jobs"].get(job_id, {}).get("scenes", {}).get(scene_id, {})
        sc["image_candidates"] = sc.get("image_candidates", []) + [candidate]
        sc["visual_approval_status"] = "needs_upload"  # prompt operator to approve
    update_state(_save_upload)

    return JSONResponse({
        "candidate_id": candidate_id,
        "quality_score": quality.quality_score,
        "quality_checks": quality.to_dict(),
        "visual_risks": risks,
        "blocked": not quality.approved_for_video,
        "block_reasons": quality.blockers,
    })


@app.post("/api/job/{job_id}/scene/{scene_id}/image/approve")
async def approve_image(
    job_id: str,
    scene_id: str,
    body: ApproveImageRequest,
    _: None = Depends(require_auth),
):
    """Mark a candidate as the approved image for a scene. Runs quality gate first."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    scenes = job.get("scenes") or {}
    if scene_id not in scenes:
        raise HTTPException(404, f"Scene {scene_id!r} not found")

    scene_data = scenes[scene_id]
    candidates = scene_data.get("image_candidates", [])
    target = next((c for c in candidates if c.get("candidate_id") == body.candidate_id), None)
    if not target:
        raise HTTPException(404, f"Candidate {body.candidate_id!r} not found in {scene_id}")
    if target.get("rejected"):
        raise HTTPException(422, "Cannot approve a rejected candidate. Use a different candidate.")
    if target.get("source") == "failed":
        raise HTTPException(422, "Cannot approve a failed candidate.")

    # Quality gate: verify image is on disk, then check quality.
    # If cached quality_checks block the approval, re-run assess_image() with the
    # CURRENT thresholds (handles stale checks from old threshold values).
    image_path = target.get("image_path", "")
    if image_path and not os.path.isfile(image_path):
        raise HTTPException(422, f"Image file missing from disk: {image_path!r}")

    cached_checks = target.get("quality_checks") or {}
    cached_approved = cached_checks.get("approved_for_video", True)

    fresh_checks = None
    if not cached_approved and image_path and os.path.isfile(image_path):
        # Cached result blocks — re-assess with current thresholds
        try:
            fresh_result = _assess_image_quality(image_path)
            fresh_checks = fresh_result.to_dict()
            logger.info(
                f"[approve] re-assessed {image_path}: "
                f"approved={fresh_result.approved_for_video}, blockers={fresh_result.blockers}"
            )
        except Exception as e:
            logger.warning(f"[approve] re-assess failed for {image_path}: {e}")

    effective_checks = fresh_checks if fresh_checks is not None else cached_checks
    if effective_checks and not effective_checks.get("approved_for_video", True):
        blockers_list = effective_checks.get("blockers", [])
        raise HTTPException(422, {
            "error": "Image does not pass quality gate",
            "blockers": blockers_list,
        })

    def _do_approve(s):
        sc = s["jobs"].get(job_id, {}).get("scenes", {}).get(scene_id, {})
        # Deselect any previously approved candidate
        for c in sc.get("image_candidates", []):
            if c.get("candidate_id") != body.candidate_id:
                c["approved"] = False
        # Approve the selected one; if fresh checks available, persist them too
        for c in sc.get("image_candidates", []):
            if c.get("candidate_id") == body.candidate_id:
                c["approved"] = True
                if fresh_checks is not None:
                    c["quality_checks"] = fresh_checks  # update stale checks
        sc["selected_image_candidate_id"] = body.candidate_id
        sc["visual_approval_status"] = "approved"
    update_state(_do_approve)

    # Recompute how many scenes still need approval
    state = load_state()
    updated_scenes = (state.get("jobs", {}).get(job_id) or {}).get("scenes", {})
    pending = sum(
        1 for s in updated_scenes.values()
        if isinstance(s, dict)
        and s.get("visual_approval_status", "pending") != "approved"
        and s.get("status", "") not in ("skipped", "locked")
    )

    return JSONResponse({
        "scene_id": scene_id,
        "candidate_id": body.candidate_id,
        "visual_approval_status": "approved",
        "scenes_pending_approval": pending,
        "all_approved": pending == 0,
    })


@app.post("/api/job/{job_id}/scene/{scene_id}/image/reject")
async def reject_image(
    job_id: str,
    scene_id: str,
    body: RejectImageRequest,
    _: None = Depends(require_auth),
):
    """Reject a candidate. Accumulated — the candidate stays in the list."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    scenes = job.get("scenes") or {}
    if scene_id not in scenes:
        raise HTTPException(404, f"Scene {scene_id!r} not found")

    def _do_reject(s):
        sc = s["jobs"].get(job_id, {}).get("scenes", {}).get(scene_id, {})
        was_selected = sc.get("selected_image_candidate_id") == body.candidate_id
        for c in sc.get("image_candidates", []):
            if c.get("candidate_id") == body.candidate_id:
                c["rejected"] = True
                c["approved"] = False
                c["rejection_reason"] = body.reason or "rejected by operator"
        if was_selected:
            sc["selected_image_candidate_id"] = None
            sc["visual_approval_status"] = "rejected"
    update_state(_do_reject)

    state = load_state()
    sc = (state.get("jobs", {}).get(job_id) or {}).get("scenes", {}).get(scene_id, {})
    return JSONResponse({
        "scene_id": scene_id,
        "candidate_id": body.candidate_id,
        "visual_approval_status": sc.get("visual_approval_status", "rejected"),
    })


@app.patch("/api/job/{job_id}/scene/{scene_id}/prompt")
async def update_scene_prompt(
    job_id: str,
    scene_id: str,
    body: UpdatePromptRequest,
    _: None = Depends(require_auth),
):
    """Edit the visual prompt for a scene. Marks status=needs_regen (approval stale)."""
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if scene_id not in (job.get("scenes") or {}):
        raise HTTPException(404, f"Scene {scene_id!r} not found")

    def _do_patch(s):
        sc = s["jobs"].get(job_id, {}).get("scenes", {}).get(scene_id, {})
        sc["visual_prompt"] = body.visual_prompt
        if body.negative_prompt is not None:
            sc["negative_prompt"] = body.negative_prompt
        # Invalidate previous approval — user must regen or re-approve
        if sc.get("visual_approval_status") == "approved":
            sc["visual_approval_status"] = "needs_regen"
            sc["selected_image_candidate_id"] = None
    update_state(_do_patch)

    state = load_state()
    sc = (state.get("jobs", {}).get(job_id) or {}).get("scenes", {}).get(scene_id, {})
    return JSONResponse({
        "scene_id": scene_id,
        "visual_prompt": sc.get("visual_prompt"),
        "visual_approval_status": sc.get("visual_approval_status"),
    })


@app.post("/api/job/{job_id}/video/generate")
async def trigger_video_generation(
    job_id: str,
    body: VideoGenerateRequest,
    background_tasks: BackgroundTasks,
    _: None = Depends(require_auth),
):
    """Trigger Phase B (Seedance + TTS + compose) after visual approval.

    Returns 422 if the video gate blocks (with full blocker list).
    Returns 202 with {started: true} if the pipeline was launched.
    """
    state = load_state()
    job = state.get("jobs", {}).get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")

    # Run the video gate
    ok, blockers = can_generate_video(job, budget_override=body.budget_override)
    if not ok:
        error_blockers = [b for b in blockers if b.severity == "error"]
        return JSONResponse(
            status_code=422,
            content={
                "started": False,
                "blockers": [b.to_dict() for b in blockers],
                "error_count": len(error_blockers),
                "message": (
                    f"{len(error_blockers)} error(s) bloquean la generación de video. "
                    "Aprueba todas las escenas y verifica la calidad de las imágenes."
                ),
            },
        )

    # Gate passed — launch Phase B
    set_job_status(job_id, "video_generating", "Lanzando generación de video (Fase B)")
    background_tasks.add_task(run_pipeline_phase_b, job_id)

    warnings = [b.to_dict() for b in blockers if b.severity == "warning"]
    return JSONResponse(
        status_code=202,
        content={
            "started": True,
            "job_id": job_id,
            "warnings": warnings,
            "message": "Video generation started. Monitor /queue for progress.",
        },
    )
