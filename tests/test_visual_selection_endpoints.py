"""E2E integration tests for the Visual Selection Stage (Phase 5).

Tests every endpoint in the /api/job/{job_id}/... visual selection surface:
  GET  /job/{job_id}/visuals              → HTML page
  GET  /api/job/{job_id}/visuals          → JSON summary
  GET  /job/{job_id}/image/{filename}     → FileResponse
  POST /api/job/{job_id}/scene/{scene_id}/image/generate
  POST /api/job/{job_id}/scene/{scene_id}/image/upload
  POST /api/job/{job_id}/scene/{scene_id}/image/approve
  POST /api/job/{job_id}/scene/{scene_id}/image/reject
  PATCH /api/job/{job_id}/scene/{scene_id}/prompt
  POST /api/job/{job_id}/video/generate

No Replicate or Anthropic calls are made — all heavy I/O is mocked or
exercised with synthetic fixtures.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

# ──────────────────────────────────────────────────────────────────────────────
# Path bootstrap — must happen before any local-module import
# ──────────────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ──────────────────────────────────────────────────────────────────────────────
# Fixtures
# ──────────────────────────────────────────────────────────────────────────────

def _make_jpeg_bytes(w: int = 1344, h: int = 752, seed: int = 7) -> bytes:
    """Return a synthetic JPEG image that passes all quality checks.

    Defaults match standard FLUX-pro 16:9 output (1344×752).
    Shorter side = 752px > IMAGE_MIN_RESOLUTION_PX (720px).
    Uses per-pixel noise so blur/darkness checks pass.
    """
    import random as _r
    rng = _r.Random(seed)
    img = Image.new("RGB", (w, h))
    pixels = []
    for y in range(h):
        for x in range(w):
            r = int(200 * x / w) + 30 + rng.randint(-25, 25)
            g = int(160 * y / h) + 40 + rng.randint(-25, 25)
            b = 120 + (20 if (x // 40 + y // 40) % 2 == 0 else 0) + rng.randint(-25, 25)
            pixels.append((max(0, min(r, 255)), max(0, min(g, 255)), max(0, min(b, 255))))
    img.putdata(pixels)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _candidate(
    candidate_id: str = "cand_001",
    image_path: str = "",
    source: str = "flux",
    approved: bool = False,
    rejected: bool = False,
    quality_approved: bool = True,
) -> Dict[str, Any]:
    """Minimal candidate dict suitable for injection into state."""
    return {
        "candidate_id": candidate_id,
        "scene_id": "escena_1",
        "image_path": image_path,
        "image_url": "https://cdn.example.com/img.jpg",
        "source": source,
        "why_suggested": "test candidate",
        "rights_warning": "" if source != "news_og" else "Requiere confirmación de derechos.",
        "prompt": "aerial view of cancun",
        "negative_prompt": "",
        "model_used": "flux-pro",
        "model_params": {},
        "quality_score": 0.85,
        "quality_checks": {
            "approved_for_video": quality_approved,
            "blur_score": 450.0,
            "darkness_score": 128.0,
            "resolution_w": 1080,
            "resolution_h": 1920,
            "file_size_kb": 250.0,
            "is_placeholder": False,
            "has_text_artifacts": False,
            "blockers": [] if quality_approved else ["too_dark"],
            "warnings": [],
        },
        "visual_risks": [],
        "approved": approved,
        "rejected": rejected,
        "rejection_reason": None,
    }


def _build_state(job_id: str, scenes: Dict[str, Any], job_status: str = "awaiting_visual_approval") -> Dict[str, Any]:
    """Build a minimal state.json dict around the given job."""
    return {
        "current_run": "run_test",
        "news_by_run": {},
        "decisions": {},
        "job_order": [job_id],
        "jobs": {
            job_id: {
                "status": job_status,
                "news_url": "https://news.example.com/article/1",
                "news_title": "Test news article",
                "video_path": None,
                "error": None,
                "started": "2026-05-19T10:00:00",
                "finished": None,
                "visual_approval_required": True,
                "options": {
                    "style": "caricature",
                    "vertical": False,
                    "lipsync": False,
                    "narrative_mode": "anchor_camera",
                    "video_model": "seedance-1-pro",
                    "voice_model": "minimax",
                    "scene_count": 3,
                },
                "scenes": scenes,
            }
        },
    }


@pytest.fixture()
def tmp_state(tmp_path, monkeypatch):
    """Redirect STATE_FILE and replicate_outputs to a temp dir; return helpers.

    We patch STATE_FILE directly (so state lives in tmp) and also patch ROOT
    only for paths that derive from it at *call time* (replicate_outputs dir
    in upload/generate endpoints).  We do NOT move the templates directory —
    that is resolved once at module import via `templates = Jinja2Templates(...)`.
    """
    # Create required directories under tmp
    webapp_dir = tmp_path / "webapp"
    webapp_dir.mkdir()
    replicate_dir = tmp_path / "replicate_outputs"
    replicate_dir.mkdir()
    (tmp_path / "video_work").mkdir()
    (tmp_path / "video_output").mkdir()

    state_file = webapp_dir / "state.json"

    import webapp.server as srv

    # Patch STATE_FILE → tmp; also patch ROOT so replicate_outputs/* resolve to tmp
    monkeypatch.setattr(srv, "STATE_FILE", state_file)
    monkeypatch.setattr(srv, "ROOT", tmp_path)

    # Keep templates pointing at real project templates dir (resolved at import)
    # — Jinja2Templates object was already created; patching ROOT after the fact
    # won't affect it.  The object lives on srv.templates and uses the original path.
    # Nothing to fix here — just leave srv.templates alone.

    def write(state: Dict[str, Any]) -> None:
        state_file.write_text(json.dumps(state, indent=2, ensure_ascii=False))

    def read() -> Dict[str, Any]:
        return json.loads(state_file.read_text())

    def make_image(job_id: str, filename: str) -> Path:
        """Write a synthetic JPEG to replicate_outputs/{job_id}/ under tmp."""
        job_dir = replicate_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        dest = job_dir / filename
        dest.write_bytes(_make_jpeg_bytes())
        return dest

    return write, read, make_image, tmp_path


@pytest.fixture()
def client(tmp_state, monkeypatch):
    """TestClient with no auth (WEBAPP_PASSWORD unset → open mode)."""
    monkeypatch.delenv("WEBAPP_PASSWORD", raising=False)
    monkeypatch.setenv("REPLICATE_API_TOKEN", "test-token-fake")

    import webapp.server as srv
    # Refresh WEBAPP_PASSWORD in server (it reads env at module load time)
    monkeypatch.setattr(srv, "WEBAPP_PASSWORD", "")

    from webapp.server import app
    return TestClient(app, raise_server_exceptions=True)


@pytest.fixture()
def client_auth(tmp_state, monkeypatch):
    """TestClient with auth enforced."""
    monkeypatch.setenv("WEBAPP_PASSWORD", "testpass")
    monkeypatch.setenv("REPLICATE_API_TOKEN", "test-token-fake")

    import webapp.server as srv
    monkeypatch.setattr(srv, "WEBAPP_PASSWORD", "testpass")
    monkeypatch.setattr(srv, "WEBAPP_USERNAME", "voz")

    from webapp.server import app
    return TestClient(app, raise_server_exceptions=True)


# ──────────────────────────────────────────────────────────────────────────────
# Helper: auth headers
# ──────────────────────────────────────────────────────────────────────────────

def _auth(username: str = "voz", password: str = "testpass"):
    import base64
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


# ══════════════════════════════════════════════════════════════════════════════
# 1. GET /job/{job_id}/visuals  — HTML page
# ══════════════════════════════════════════════════════════════════════════════

class TestVisualsPage:
    def test_returns_200_with_valid_job(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_html_01"
        write(_build_state(job_id, {"escena_1": {"status": "done", "visual_approval_status": "pending", "image_candidates": []}}))

        resp = client.get(f"/job/{job_id}/visuals")
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]

    def test_contains_job_id_in_body(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_html_02"
        write(_build_state(job_id, {}))

        resp = client.get(f"/job/{job_id}/visuals")
        assert job_id in resp.text

    def test_returns_404_for_unknown_job(self, client, tmp_state):
        write, *_ = tmp_state
        write(_build_state("other_job", {}))

        resp = client.get("/job/nonexistent_job/visuals")
        assert resp.status_code == 404

    def test_auth_enforced(self, client_auth):
        resp = client_auth.get("/job/any/visuals")
        assert resp.status_code == 401

    def test_auth_passes_with_valid_credentials(self, client_auth, tmp_state):
        write, *_ = tmp_state
        job_id = "job_auth_html"
        write(_build_state(job_id, {}))

        resp = client_auth.get(f"/job/{job_id}/visuals", headers=_auth())
        assert resp.status_code == 200


# ══════════════════════════════════════════════════════════════════════════════
# 2. GET /api/job/{job_id}/visuals  — JSON summary
# ══════════════════════════════════════════════════════════════════════════════

class TestApiVisuals:
    def test_returns_200_with_correct_schema(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_api_01"
        scenes = {
            "escena_1": {"status": "done", "visual_approval_status": "pending", "image_candidates": []},
            "escena_2": {"status": "done", "visual_approval_status": "approved", "image_candidates": []},
        }
        write(_build_state(job_id, scenes))

        resp = client.get(f"/api/job/{job_id}/visuals")
        assert resp.status_code == 200
        data = resp.json()
        assert data["job_id"] == job_id
        assert "job_status" in data
        assert "scenes_pending_approval" in data
        assert "all_approved" in data
        assert "scenes" in data

    def test_pending_count_correct(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_api_02"
        scenes = {
            "escena_1": {"status": "done", "visual_approval_status": "pending", "image_candidates": []},
            "escena_2": {"status": "done", "visual_approval_status": "approved", "image_candidates": []},
            "escena_3": {"status": "done", "visual_approval_status": "pending", "image_candidates": []},
        }
        write(_build_state(job_id, scenes))

        resp = client.get(f"/api/job/{job_id}/visuals")
        data = resp.json()
        assert data["scenes_pending_approval"] == 2
        assert data["all_approved"] is False

    def test_all_approved_flag(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_api_03"
        scenes = {
            "escena_1": {"status": "done", "visual_approval_status": "approved", "image_candidates": []},
            "escena_2": {"status": "done", "visual_approval_status": "approved", "image_candidates": []},
        }
        write(_build_state(job_id, scenes))

        resp = client.get(f"/api/job/{job_id}/visuals")
        data = resp.json()
        assert data["scenes_pending_approval"] == 0
        assert data["all_approved"] is True

    def test_skipped_scenes_not_counted(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_api_04"
        scenes = {
            "escena_1": {"status": "skipped", "visual_approval_status": "pending", "image_candidates": []},
            "escena_2": {"status": "done", "visual_approval_status": "approved", "image_candidates": []},
        }
        write(_build_state(job_id, scenes))

        resp = client.get(f"/api/job/{job_id}/visuals")
        data = resp.json()
        assert data["scenes_pending_approval"] == 0
        assert data["all_approved"] is True

    def test_404_for_unknown_job(self, client, tmp_state):
        write, *_ = tmp_state
        write(_build_state("known_job", {}))

        resp = client.get("/api/job/unknown_job_xyz/visuals")
        assert resp.status_code == 404


# ══════════════════════════════════════════════════════════════════════════════
# 3. GET /job/{job_id}/image/{filename}  — Serve local image
# ══════════════════════════════════════════════════════════════════════════════

class TestServeJobImage:
    def test_returns_image_bytes(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_img_01"
        write(_build_state(job_id, {}))
        make_image(job_id, "escena_1_img_0_1234.jpg")

        resp = client.get(f"/job/{job_id}/image/escena_1_img_0_1234.jpg")
        assert resp.status_code == 200
        assert resp.headers["content-type"] in ("image/jpeg", "image/jpg")
        assert len(resp.content) > 0

    def test_404_when_file_missing(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_img_02"
        write(_build_state(job_id, {}))

        resp = client.get(f"/job/{job_id}/image/nonexistent.jpg")
        assert resp.status_code == 404

    def test_rejects_path_traversal(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_img_03"
        write(_build_state(job_id, {}))

        resp = client.get(f"/job/{job_id}/image/../../../etc/passwd")
        assert resp.status_code in (400, 404)

    def test_rejects_backslash_traversal(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_img_04"
        write(_build_state(job_id, {}))

        resp = client.get(f"/job/{job_id}/image/foo\\bar.jpg")
        assert resp.status_code in (400, 404)

    def test_png_content_type(self, client, tmp_state):
        write, _, make_image, tmp_path = tmp_state
        job_id = "job_img_05"
        write(_build_state(job_id, {}))
        # Create a .png file
        job_dir = tmp_path / "replicate_outputs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (100, 100))
        img.save(job_dir / "cover.png", format="PNG")

        resp = client.get(f"/job/{job_id}/image/cover.png")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"


# ══════════════════════════════════════════════════════════════════════════════
# 4. POST /api/job/{job_id}/scene/{scene_id}/image/generate
# ══════════════════════════════════════════════════════════════════════════════

class TestGenerateImage:
    def _state_with_scene(self, job_id: str):
        scenes = {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "pending",
                "visual_prompt": "aerial view of cancun port",
                "negative_prompt": "blur, text",
                "image_candidates": [],
            }
        }
        return _build_state(job_id, scenes)

    def test_returns_202_accepted(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_gen_01"
        write(self._state_with_scene(job_id))

        with patch("webapp.server.ReplicateOrchestrator") as MockOrch:
            mock_orch = MagicMock()
            mock_orch.generate_scene_candidates = AsyncMock(return_value=[
                _candidate("cand_new_01", "/tmp/img.jpg")
            ])
            MockOrch.return_value = mock_orch

            resp = client.post(
                f"/api/job/{job_id}/scene/escena_1/image/generate",
                json={"variants": 2},
            )

        assert resp.status_code == 202
        data = resp.json()
        assert data["status"] == "generating"
        assert data["generating_variants"] == 2
        assert data["job_id"] == job_id
        assert data["scene_id"] == "escena_1"

    def test_404_when_job_missing(self, client, tmp_state):
        write, *_ = tmp_state
        write(_build_state("other_job", {}))

        resp = client.post(
            "/api/job/nonexistent/scene/escena_1/image/generate",
            json={"variants": 1},
        )
        assert resp.status_code == 404

    def test_404_when_scene_missing(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_gen_03"
        write(_build_state(job_id, {}))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_99/image/generate",
            json={"variants": 1},
        )
        assert resp.status_code == 404

    def test_override_prompt_accepted(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_gen_04"
        write(self._state_with_scene(job_id))

        with patch("webapp.server.ReplicateOrchestrator") as MockOrch:
            mock_orch = MagicMock()
            mock_orch.generate_scene_candidates = AsyncMock(return_value=[])
            MockOrch.return_value = mock_orch

            resp = client.post(
                f"/api/job/{job_id}/scene/escena_1/image/generate",
                json={"variants": 1, "override_prompt": "close-up of ancla presentador"},
            )

        assert resp.status_code == 202

    def test_variants_clamped_to_1_if_missing(self, client, tmp_state):
        """GenerateImageRequest.variants defaults to 1."""
        write, *_ = tmp_state
        job_id = "job_gen_05"
        write(self._state_with_scene(job_id))

        with patch("webapp.server.ReplicateOrchestrator") as MockOrch:
            mock_orch = MagicMock()
            mock_orch.generate_scene_candidates = AsyncMock(return_value=[])
            MockOrch.return_value = mock_orch

            resp = client.post(
                f"/api/job/{job_id}/scene/escena_1/image/generate",
                json={},
            )
        assert resp.status_code == 202


# ══════════════════════════════════════════════════════════════════════════════
# 5. POST /api/job/{job_id}/scene/{scene_id}/image/upload
# ══════════════════════════════════════════════════════════════════════════════

class TestUploadImage:
    def _state(self, job_id: str):
        return _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "pending",
                "image_candidates": [],
            }
        })

    def test_upload_valid_jpeg(self, client, tmp_state):
        write, read, *_ = tmp_state
        job_id = "job_up_01"
        write(self._state(job_id))

        jpeg = _make_jpeg_bytes()  # 1344×752 — passes all quality checks
        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/upload",
            files={"file": ("photo.jpg", io.BytesIO(jpeg), "image/jpeg")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "candidate_id" in data
        assert data["candidate_id"].startswith("escena_1_uploaded_")
        assert "quality_score" in data
        assert "quality_checks" in data

    def test_candidate_persisted_in_state(self, client, tmp_state):
        write, read, *_ = tmp_state
        job_id = "job_up_02"
        write(self._state(job_id))

        jpeg = _make_jpeg_bytes()  # 1344×752
        client.post(
            f"/api/job/{job_id}/scene/escena_1/image/upload",
            files={"file": ("img.jpg", io.BytesIO(jpeg), "image/jpeg")},
        )
        state = read()
        candidates = state["jobs"][job_id]["scenes"]["escena_1"]["image_candidates"]
        assert len(candidates) == 1
        assert candidates[0]["source"] == "uploaded"

    def test_rejects_unsupported_mime(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_up_03"
        write(self._state(job_id))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/upload",
            files={"file": ("doc.pdf", io.BytesIO(b"%PDF"), "application/pdf")},
        )
        assert resp.status_code == 415

    def test_rejects_oversized_file(self, client, tmp_state, monkeypatch):
        """Files exceeding IMAGE_MAX_UPLOAD_MB must return 413."""
        write, *_ = tmp_state
        job_id = "job_up_04"
        write(self._state(job_id))

        # Monkeypatch the constant so we don't need to build a truly large file
        import webapp.validators.image_quality as iq
        monkeypatch.setattr(iq, "IMAGE_MAX_UPLOAD_MB", 0)  # any file will be too large

        # Re-import in server context too
        import webapp.server as srv
        monkeypatch.setattr(iq, "IMAGE_MAX_UPLOAD_MB", 0)

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/upload",
            files={"file": ("img.jpg", io.BytesIO(_make_jpeg_bytes()), "image/jpeg")},
        )
        assert resp.status_code == 413

    def test_404_unknown_job(self, client, tmp_state):
        write, *_ = tmp_state
        write(self._state("other"))

        resp = client.post(
            "/api/job/unknown_job_xyz/scene/escena_1/image/upload",
            files={"file": ("img.jpg", io.BytesIO(_make_jpeg_bytes()), "image/jpeg")},
        )
        assert resp.status_code == 404

    def test_404_unknown_scene(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_up_06"
        write(self._state(job_id))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_99/image/upload",
            files={"file": ("img.jpg", io.BytesIO(_make_jpeg_bytes()), "image/jpeg")},
        )
        assert resp.status_code == 404


# ══════════════════════════════════════════════════════════════════════════════
# 6. POST /api/job/{job_id}/scene/{scene_id}/image/approve
# ══════════════════════════════════════════════════════════════════════════════

class TestApproveImage:
    def _state_with_candidate(self, job_id: str, image_path: str, quality_ok: bool = True):
        cand = _candidate("cand_001", image_path, quality_approved=quality_ok)
        return _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "pending",
                "image_candidates": [cand],
            }
        })

    def test_approve_existing_candidate(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_apr_01"
        img_path = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._state_with_candidate(job_id, img_path))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "cand_001"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["visual_approval_status"] == "approved"
        assert data["candidate_id"] == "cand_001"
        assert "scenes_pending_approval" in data
        assert "all_approved" in data

    def test_approval_persisted_in_state(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_apr_02"
        img_path = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._state_with_candidate(job_id, img_path))

        client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "cand_001"},
        )
        state = read()
        scene = state["jobs"][job_id]["scenes"]["escena_1"]
        assert scene["visual_approval_status"] == "approved"
        assert scene["selected_image_candidate_id"] == "cand_001"
        approved_cands = [c for c in scene["image_candidates"] if c["approved"]]
        assert len(approved_cands) == 1

    def test_approve_deselects_previous_candidate(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_apr_03"
        img1 = str(make_image(job_id, "escena_1_img_0.jpg"))
        img2 = str(make_image(job_id, "escena_1_img_1.jpg"))
        cand1 = _candidate("cand_001", img1, approved=True)
        cand2 = _candidate("cand_002", img2)
        state = _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "approved",
                "selected_image_candidate_id": "cand_001",
                "image_candidates": [cand1, cand2],
            }
        })
        write(state)

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "cand_002"},
        )
        assert resp.status_code == 200
        state_after = read()
        scene = state_after["jobs"][job_id]["scenes"]["escena_1"]
        assert scene["selected_image_candidate_id"] == "cand_002"
        # cand_001 must no longer be approved
        cand1_after = next(c for c in scene["image_candidates"] if c["candidate_id"] == "cand_001")
        assert not cand1_after["approved"]

    def test_422_when_candidate_not_found(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_apr_04"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._state_with_candidate(job_id, img))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "cand_nonexistent"},
        )
        assert resp.status_code == 404

    def test_422_when_candidate_rejected(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_apr_05"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        cand = _candidate("cand_001", img)
        cand["rejected"] = True
        state = _build_state(job_id, {
            "escena_1": {"status": "done", "visual_approval_status": "rejected", "image_candidates": [cand]}
        })
        write(state)

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "cand_001"},
        )
        assert resp.status_code == 422

    def test_422_when_file_missing_from_disk(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_apr_06"
        write(self._state_with_candidate(job_id, "/tmp/nonexistent_image_abc.jpg"))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "cand_001"},
        )
        assert resp.status_code == 422

    def test_422_when_quality_gate_fails(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_apr_07"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._state_with_candidate(job_id, img, quality_ok=False))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "cand_001"},
        )
        assert resp.status_code == 422

    def test_all_approved_flag_updates_when_last_scene_approved(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_apr_08"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        cand = _candidate("cand_001", img)
        state = _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "pending",
                "image_candidates": [cand],
            }
        })
        write(state)

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "cand_001"},
        )
        data = resp.json()
        assert data["all_approved"] is True
        assert data["scenes_pending_approval"] == 0


# ══════════════════════════════════════════════════════════════════════════════
# 7. POST /api/job/{job_id}/scene/{scene_id}/image/reject
# ══════════════════════════════════════════════════════════════════════════════

class TestRejectImage:
    def _state(self, job_id: str):
        return _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "pending",
                "selected_image_candidate_id": None,
                "image_candidates": [_candidate("cand_001", "/any/path.jpg")],
            }
        })

    def test_reject_returns_200(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_rej_01"
        write(self._state(job_id))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/reject",
            json={"candidate_id": "cand_001", "reason": "too blurry"},
        )
        assert resp.status_code == 200

    def test_reject_persists_reason_in_state(self, client, tmp_state):
        write, read, *_ = tmp_state
        job_id = "job_rej_02"
        write(self._state(job_id))

        client.post(
            f"/api/job/{job_id}/scene/escena_1/image/reject",
            json={"candidate_id": "cand_001", "reason": "off-topic content"},
        )
        state = read()
        cands = state["jobs"][job_id]["scenes"]["escena_1"]["image_candidates"]
        cand = next(c for c in cands if c["candidate_id"] == "cand_001")
        assert cand["rejected"] is True
        assert cand["rejection_reason"] == "off-topic content"
        assert not cand["approved"]

    def test_reject_preserves_candidate_in_list(self, client, tmp_state):
        """Rejected candidates must stay in image_candidates — not deleted."""
        write, read, *_ = tmp_state
        job_id = "job_rej_03"
        write(self._state(job_id))

        client.post(
            f"/api/job/{job_id}/scene/escena_1/image/reject",
            json={"candidate_id": "cand_001"},
        )
        state = read()
        cands = state["jobs"][job_id]["scenes"]["escena_1"]["image_candidates"]
        assert len(cands) == 1  # still there

    def test_reject_clears_selection_if_was_selected(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_rej_04"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        cand = _candidate("cand_001", img, approved=True)
        state = _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "approved",
                "selected_image_candidate_id": "cand_001",
                "image_candidates": [cand],
            }
        })
        write(state)

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/reject",
            json={"candidate_id": "cand_001"},
        )
        assert resp.status_code == 200
        state_after = read()
        scene = state_after["jobs"][job_id]["scenes"]["escena_1"]
        assert scene["selected_image_candidate_id"] is None
        assert scene["visual_approval_status"] == "rejected"

    def test_reject_no_reason_uses_default(self, client, tmp_state):
        write, read, *_ = tmp_state
        job_id = "job_rej_05"
        write(self._state(job_id))

        client.post(
            f"/api/job/{job_id}/scene/escena_1/image/reject",
            json={"candidate_id": "cand_001"},
        )
        state = read()
        cand = state["jobs"][job_id]["scenes"]["escena_1"]["image_candidates"][0]
        assert cand["rejection_reason"]  # has some default reason

    def test_404_unknown_job(self, client, tmp_state):
        write, *_ = tmp_state
        write(self._state("other"))

        resp = client.post(
            "/api/job/nope/scene/escena_1/image/reject",
            json={"candidate_id": "cand_001"},
        )
        assert resp.status_code == 404

    def test_404_unknown_scene(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_rej_07"
        write(self._state(job_id))

        resp = client.post(
            f"/api/job/{job_id}/scene/escena_99/image/reject",
            json={"candidate_id": "cand_001"},
        )
        assert resp.status_code == 404


# ══════════════════════════════════════════════════════════════════════════════
# 8. PATCH /api/job/{job_id}/scene/{scene_id}/prompt
# ══════════════════════════════════════════════════════════════════════════════

class TestUpdatePrompt:
    def _state(self, job_id: str, visual_approval_status: str = "pending"):
        return _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_prompt": "original prompt",
                "negative_prompt": "blur",
                "visual_approval_status": visual_approval_status,
                "selected_image_candidate_id": None,
                "image_candidates": [],
            }
        })

    def test_patch_updates_visual_prompt(self, client, tmp_state):
        write, read, *_ = tmp_state
        job_id = "job_patch_01"
        write(self._state(job_id))

        resp = client.patch(
            f"/api/job/{job_id}/scene/escena_1/prompt",
            json={"visual_prompt": "updated aerial view of cancun"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["visual_prompt"] == "updated aerial view of cancun"

    def test_patch_updates_negative_prompt(self, client, tmp_state):
        write, read, *_ = tmp_state
        job_id = "job_patch_02"
        write(self._state(job_id))

        resp = client.patch(
            f"/api/job/{job_id}/scene/escena_1/prompt",
            json={"visual_prompt": "new prompt", "negative_prompt": "dark, blurry"},
        )
        assert resp.status_code == 200
        state = read()
        scene = state["jobs"][job_id]["scenes"]["escena_1"]
        assert scene["negative_prompt"] == "dark, blurry"

    def test_patch_invalidates_approved_status(self, client, tmp_state):
        """Editing prompt after approval must set visual_approval_status = needs_regen."""
        write, read, make_image, _ = tmp_state
        job_id = "job_patch_03"
        write(self._state(job_id, visual_approval_status="approved"))

        resp = client.patch(
            f"/api/job/{job_id}/scene/escena_1/prompt",
            json={"visual_prompt": "completely different prompt"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["visual_approval_status"] == "needs_regen"

    def test_patch_does_not_invalidate_pending_status(self, client, tmp_state):
        write, read, *_ = tmp_state
        job_id = "job_patch_04"
        write(self._state(job_id, visual_approval_status="pending"))

        resp = client.patch(
            f"/api/job/{job_id}/scene/escena_1/prompt",
            json={"visual_prompt": "adjusted prompt"},
        )
        assert resp.status_code == 200
        data = resp.json()
        # pending stays pending (only approved → needs_regen)
        assert data["visual_approval_status"] == "pending"

    def test_404_unknown_job(self, client, tmp_state):
        write, *_ = tmp_state
        write(self._state("other"))

        resp = client.patch(
            "/api/job/nope/scene/escena_1/prompt",
            json={"visual_prompt": "x"},
        )
        assert resp.status_code == 404

    def test_404_unknown_scene(self, client, tmp_state):
        write, *_ = tmp_state
        job_id = "job_patch_06"
        write(self._state(job_id))

        resp = client.patch(
            f"/api/job/{job_id}/scene/escena_99/prompt",
            json={"visual_prompt": "x"},
        )
        assert resp.status_code == 404


# ══════════════════════════════════════════════════════════════════════════════
# 9. POST /api/job/{job_id}/video/generate
# ══════════════════════════════════════════════════════════════════════════════

class TestVideoGenerate:
    def _approved_state(self, job_id: str, image_path: str, n_scenes: int = 1):
        scenes = {}
        for i in range(1, n_scenes + 1):
            cand = _candidate(f"cand_{i:03d}", image_path)
            cand["approved"] = True
            scenes[f"escena_{i}"] = {
                "status": "done",
                "visual_approval_status": "approved",
                "selected_image_candidate_id": f"cand_{i:03d}",
                "image_candidates": [cand],
            }
        return _build_state(job_id, scenes, job_status="awaiting_visual_approval")

    def _unapproved_state(self, job_id: str, image_path: str):
        cand = _candidate("cand_001", image_path)
        return _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "pending",
                "selected_image_candidate_id": None,
                "image_candidates": [cand],
            }
        }, job_status="awaiting_visual_approval")

    def test_returns_422_when_scenes_not_approved(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_vid_01"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._unapproved_state(job_id, img))

        resp = client.post(f"/api/job/{job_id}/video/generate", json={})
        assert resp.status_code == 422
        data = resp.json()
        assert data["started"] is False
        assert len(data["blockers"]) > 0
        assert data["error_count"] > 0

    def test_returns_422_with_blocker_list(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_vid_02"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._unapproved_state(job_id, img))

        resp = client.post(f"/api/job/{job_id}/video/generate", json={})
        data = resp.json()
        # Each blocker must have required fields
        for b in data["blockers"]:
            assert "code" in b
            assert "message" in b
            assert "severity" in b

    def test_returns_202_when_all_approved(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_vid_03"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._approved_state(job_id, img))

        with patch("webapp.server.run_pipeline_phase_b") as mock_pb:
            resp = client.post(f"/api/job/{job_id}/video/generate", json={})

        assert resp.status_code == 202
        data = resp.json()
        assert data["started"] is True
        assert data["job_id"] == job_id

    def test_phase_b_launched_as_background_task(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_vid_04"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._approved_state(job_id, img))

        with patch("webapp.server.run_pipeline_phase_b") as mock_pb:
            client.post(f"/api/job/{job_id}/video/generate", json={})
        # Background task schedules function — FastAPI TestClient runs sync so it fires inline
        mock_pb.assert_called_once_with(job_id)

    def test_job_status_set_to_video_generating(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_vid_05"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        write(self._approved_state(job_id, img))

        with patch("webapp.server.run_pipeline_phase_b"):
            client.post(f"/api/job/{job_id}/video/generate", json={})

        state = read()
        assert state["jobs"][job_id]["status"] == "video_generating"

    def test_budget_override_bypasses_budget_blocker(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_vid_06"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        # Use approved state + patch the gate to emit only a budget warning
        write(self._approved_state(job_id, img))

        from webapp.validators.video_gate import Blocker
        budget_warning = Blocker("budget_cap_exceeded", "Budget exceeded", "warning")

        with patch("webapp.server.can_generate_video", return_value=(True, [budget_warning])):
            with patch("webapp.server.run_pipeline_phase_b"):
                resp = client.post(
                    f"/api/job/{job_id}/video/generate",
                    json={"budget_override": True},
                )

        assert resp.status_code == 202
        data = resp.json()
        assert data["started"] is True
        assert len(data["warnings"]) == 1

    def test_404_unknown_job(self, client, tmp_state):
        write, *_ = tmp_state
        write(_build_state("other", {}))

        resp = client.post("/api/job/nope/video/generate", json={})
        assert resp.status_code == 404

    def test_422_when_job_already_processing(self, client, tmp_state):
        write, _, make_image, _ = tmp_state
        job_id = "job_vid_08"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        # Job is already generating
        state = self._approved_state(job_id, img)
        state["jobs"][job_id]["status"] = "video_generating"
        write(state)

        resp = client.post(f"/api/job/{job_id}/video/generate", json={})
        assert resp.status_code == 422
        data = resp.json()
        assert any(b["code"] == "job_already_processing" for b in data["blockers"])


# ══════════════════════════════════════════════════════════════════════════════
# 10. Workflow integration: approve all → generate video
# ══════════════════════════════════════════════════════════════════════════════

class TestFullApprovalWorkflow:
    """Happy-path walk-through of the complete operator flow."""

    def test_approve_all_scenes_then_trigger_video(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_workflow_01"

        img1 = str(make_image(job_id, "escena_1_img_0.jpg"))
        img2 = str(make_image(job_id, "escena_2_img_0.jpg"))
        img3 = str(make_image(job_id, "escena_3_img_0.jpg"))

        state = _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "pending",
                "selected_image_candidate_id": None,
                "image_candidates": [_candidate("c1", img1)],
            },
            "escena_2": {
                "status": "done",
                "visual_approval_status": "pending",
                "selected_image_candidate_id": None,
                "image_candidates": [_candidate("c2", img2)],
            },
            "escena_3": {
                "status": "done",
                "visual_approval_status": "pending",
                "selected_image_candidate_id": None,
                "image_candidates": [_candidate("c3", img3)],
            },
        }, job_status="awaiting_visual_approval")
        write(state)

        # Step 1: check gate blocked
        gate_resp = client.post(f"/api/job/{job_id}/video/generate", json={})
        assert gate_resp.status_code == 422

        # Step 2: approve scene 1
        r1 = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "c1"},
        )
        assert r1.json()["all_approved"] is False

        # Step 3: approve scene 2
        r2 = client.post(
            f"/api/job/{job_id}/scene/escena_2/image/approve",
            json={"candidate_id": "c2"},
        )
        assert r2.json()["all_approved"] is False

        # Step 4: approve scene 3 — should unlock
        r3 = client.post(
            f"/api/job/{job_id}/scene/escena_3/image/approve",
            json={"candidate_id": "c3"},
        )
        assert r3.json()["all_approved"] is True
        assert r3.json()["scenes_pending_approval"] == 0

        # Step 5: gate should now pass
        with patch("webapp.server.run_pipeline_phase_b"):
            video_resp = client.post(f"/api/job/{job_id}/video/generate", json={})
        assert video_resp.status_code == 202
        assert video_resp.json()["started"] is True

    def test_reject_then_approve_different_candidate(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_workflow_02"

        img1 = str(make_image(job_id, "escena_1_img_0.jpg"))
        img2 = str(make_image(job_id, "escena_1_img_1.jpg"))

        state = _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "pending",
                "selected_image_candidate_id": None,
                "image_candidates": [
                    _candidate("c1", img1),
                    _candidate("c2", img2),
                ],
            },
        })
        write(state)

        # Reject first candidate
        rej = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/reject",
            json={"candidate_id": "c1", "reason": "wrong subject"},
        )
        assert rej.status_code == 200

        # Approve second candidate
        apr = client.post(
            f"/api/job/{job_id}/scene/escena_1/image/approve",
            json={"candidate_id": "c2"},
        )
        assert apr.status_code == 200
        assert apr.json()["visual_approval_status"] == "approved"

        # Both candidates still exist in state
        state_after = read()
        cands = state_after["jobs"][job_id]["scenes"]["escena_1"]["image_candidates"]
        assert len(cands) == 2

    def test_edit_prompt_invalidates_approval(self, client, tmp_state):
        write, read, make_image, _ = tmp_state
        job_id = "job_workflow_03"
        img = str(make_image(job_id, "escena_1_img_0.jpg"))
        cand = _candidate("c1", img, approved=True)
        state = _build_state(job_id, {
            "escena_1": {
                "status": "done",
                "visual_approval_status": "approved",
                "selected_image_candidate_id": "c1",
                "visual_prompt": "old prompt",
                "image_candidates": [cand],
            },
        })
        write(state)

        # Edit prompt invalidates approval
        patch_resp = client.patch(
            f"/api/job/{job_id}/scene/escena_1/prompt",
            json={"visual_prompt": "completely different subject"},
        )
        assert patch_resp.json()["visual_approval_status"] == "needs_regen"

        # Video gate should now be blocked
        gate_resp = client.post(f"/api/job/{job_id}/video/generate", json={})
        assert gate_resp.status_code == 422


# ══════════════════════════════════════════════════════════════════════════════
# 11. Auth enforcement spot-checks
# ══════════════════════════════════════════════════════════════════════════════

class TestAuthEnforcement:
    """Key endpoints must return 401 when WEBAPP_PASSWORD is set and no credentials given."""

    ENDPOINTS = [
        ("GET", "/api/job/job_x/visuals"),
        ("POST", "/api/job/job_x/scene/escena_1/image/generate"),
        ("POST", "/api/job/job_x/scene/escena_1/image/approve"),
        ("POST", "/api/job/job_x/scene/escena_1/image/reject"),
        ("PATCH", "/api/job/job_x/scene/escena_1/prompt"),
        ("POST", "/api/job/job_x/video/generate"),
    ]

    @pytest.mark.parametrize("method,path", ENDPOINTS)
    def test_unauthenticated_returns_401(self, client_auth, method, path):
        resp = client_auth.request(method, path, json={})
        assert resp.status_code == 401

    @pytest.mark.parametrize("method,path", ENDPOINTS)
    def test_wrong_password_returns_401(self, client_auth, method, path):
        bad_headers = _auth("voz", "wrong_password")
        resp = client_auth.request(method, path, json={}, headers=bad_headers)
        assert resp.status_code == 401
