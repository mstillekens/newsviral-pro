"""Tests for wizard UX helpers in webapp.server."""
import pytest


def _make_job(status, scenes=None, all_approved=False, has_video=True):
    """Build a minimal job dict for testing."""
    s = scenes or {}
    if scenes is None and all_approved:
        s = {
            "escena_1": {
                "approved": True,
                "status": "done",
                "video_url": "http://example.com/v.mp4",
                "clip_path": "/tmp/clip.mp4",
            }
        }
    return {"status": status, "scenes": s}


def _import():
    from webapp.server import get_wizard_phase, human_status_label
    return get_wizard_phase, human_status_label


def test_phase1_queued():
    get_wizard_phase, _ = _import()
    assert get_wizard_phase(_make_job("queued")) == 1


def test_phase1_video_generating():
    get_wizard_phase, _ = _import()
    assert get_wizard_phase(_make_job("video_generating")) == 1


def test_phase4_done():
    get_wizard_phase, _ = _import()
    assert get_wizard_phase(_make_job("done")) == 4


def test_phase2_needs_review_unapproved():
    get_wizard_phase, _ = _import()
    job = _make_job("needs_review", scenes={
        "escena_1": {"approved": False, "status": "done", "video_url": "x", "clip_path": "y"},
    })
    assert get_wizard_phase(job) == 2


def test_phase3_all_approved_no_blocked():
    get_wizard_phase, _ = _import()
    job = _make_job("needs_review", scenes={
        "escena_1": {"approved": True, "status": "done", "video_url": "x", "clip_path": "y"},
        "escena_2": {"approved": True, "status": "done", "video_url": "x", "clip_path": "y"},
    })
    assert get_wizard_phase(job) == 3


def test_phase2_has_blocked_scene():
    get_wizard_phase, _ = _import()
    job = _make_job("needs_review", scenes={
        "escena_1": {"approved": True, "status": "done", "video_url": None, "clip_path": None},
    })
    assert get_wizard_phase(job) == 2


def test_phase2_failed_scene():
    get_wizard_phase, _ = _import()
    job = _make_job("needs_attention", scenes={
        "escena_1": {"approved": False, "status": "failed"},
    })
    assert get_wizard_phase(job) == 2


def test_phase2_no_scenes_needs_review():
    get_wizard_phase, _ = _import()
    assert get_wizard_phase(_make_job("needs_review", scenes={})) == 2


def test_human_status_needs_review():
    _, human_status_label = _import()
    assert human_status_label("needs_review") == "Revisión pendiente"


def test_human_status_video_generating():
    _, human_status_label = _import()
    assert human_status_label("video_generating") == "Generando…"


def test_human_status_done():
    _, human_status_label = _import()
    assert human_status_label("done") == "Listo"


def test_human_status_failed():
    _, human_status_label = _import()
    assert human_status_label("failed") == "Falló · requiere atención"


def test_human_status_queued():
    _, human_status_label = _import()
    assert human_status_label("queued") == "En cola"


def test_human_status_unknown_passthrough():
    _, human_status_label = _import()
    assert human_status_label("some_weird_status") == "some_weird_status"


# ── Integration: template renders without error ──────────────────────────

class _MockState:
    dev_mode = False


class _MockApp:
    state = _MockState()


class _MockUrl:
    def __init__(self, path):
        self.path = path


class _MockRequest:
    def __init__(self, job_id):
        self.url = _MockUrl(f"/job/{job_id}")
        self.app = _MockApp()


def _make_template_ctx(job, steps_status="queued"):
    from webapp.server import get_wizard_phase, human_status_label
    steps = [{"label": l, "status": steps_status, "detail": ""} for l in
             ["Noticia", "Script", "FLUX", "Video", "TTS", "Lipsync", "Compositor", "Portada", "Audio QA", "Export"]]
    return {
        "request": _MockRequest(job.get("id", "test")),
        "job": job,
        "steps": steps,
        "narrative_mode": "anchor_camera",
        "scene_count": 3,
        "video_model_label": "Seedance 1 Pro",
        "lipsync": False,
        "node_colors": [],
        "scenes": [],
        "events": [],
        "quality": {},
        "artifacts": {},
        "audio_mix": {},
        "checklist": None,
        "applied_preset": None,
        "wizard_phase": get_wizard_phase(job),
        "human_status": human_status_label(job.get("status", "queued")),
    }


def _get_env():
    from jinja2 import Environment, FileSystemLoader
    import os
    templates_dir = os.path.join(os.path.dirname(__file__), "..", "webapp", "templates")
    return Environment(loader=FileSystemLoader(templates_dir))


def test_template_renders_phase1():
    """Phase 1: queued job — stepper and Generando panel present."""
    env = _get_env()
    tmpl = env.get_template("job_detail.html")
    job = {"id": "t1", "title": "Test noticia", "status": "queued",
           "source": "test", "scenes": {}, "options": {}, "error": None,
           "cover_path": None, "overlays": None, "overlays_video_path": None,
           "music_video_path": None, "needs_review_reason": None,
           "audio_mix_report": None, "quality": {}, "run_artifacts": {},
           "final_video_version": 1, "publication_checklist": None}
    html = tmpl.render(**_make_template_ctx(job))
    assert "Generando contenido" in html
    assert "wz-stepper" in html


def test_template_renders_phase4():
    """Phase 4: done job — wz-done-card and Listo para publicar present."""
    env = _get_env()
    tmpl = env.get_template("job_detail.html")
    job = {"id": "t4", "title": "Noticia lista", "status": "done",
           "source": "test", "scenes": {}, "options": {"narrative_mode": "anchor_camera", "scene_count": 3},
           "error": None, "cover_path": None, "overlays": None,
           "overlays_video_path": None, "music_video_path": None,
           "needs_review_reason": None, "audio_mix_report": None, "quality": {},
           "run_artifacts": {}, "final_video_version": 1, "publication_checklist": None}
    html = tmpl.render(**_make_template_ctx(job, steps_status="done"))
    assert "wz-done-card" in html
    assert "Listo para publicar" in html
