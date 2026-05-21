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
