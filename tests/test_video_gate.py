"""Unit tests for webapp/validators/video_gate.py.

All tests use in-memory job dicts — no Replicate calls, no real files except
where an actual on-disk image is required (image_file_missing test).
"""
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest
from PIL import Image

from webapp.validators.video_gate import (
    Blocker,
    can_generate_video,
    estimate_job_cost,
    JOB_BUDGET_CAP_USD,
    SEEDANCE_COST_PER_SECOND,
    DEFAULT_SCENE_DURATION_SECS,
    HIGH_COST_WARNING_USD,
)


# ---------- Helpers ----------

def _candidate(
    candidate_id: str = "cand_001",
    image_path: str = "/valid/path.jpg",
    quality_approved: bool = True,
    blur_score: float = 500.0,
    darkness_score: float = 128.0,
    resolution_w: int = 1080,
    resolution_h: int = 1920,
    file_size_kb: float = 200.0,
    is_placeholder: bool = False,
    has_text_artifacts: bool = False,
) -> Dict[str, Any]:
    """Minimal valid image candidate dict."""
    return {
        "candidate_id": candidate_id,
        "image_path": image_path,
        "quality_checks": {
            "approved_for_video": quality_approved,
            "blur_score": blur_score,
            "darkness_score": darkness_score,
            "resolution_w": resolution_w,
            "resolution_h": resolution_h,
            "file_size_kb": file_size_kb,
            "is_placeholder": is_placeholder,
            "has_text_artifacts": has_text_artifacts,
        },
    }


def _approved_scene(
    scene_id: str = "escena_1",
    image_path: str = "/valid/path.jpg",
    candidate_id: str = "cand_001",
    duration: int = DEFAULT_SCENE_DURATION_SECS,
    **candidate_kwargs,
) -> Dict[str, Any]:
    """Fully approved scene dict with a selected candidate."""
    return {
        "status": "approved",
        "visual_approval_status": "approved",
        "selected_image_candidate_id": candidate_id,
        "duration_secs_configured": duration,
        "image_candidates": [
            _candidate(
                candidate_id=candidate_id,
                image_path=image_path,
                **candidate_kwargs,
            )
        ],
    }


def _pending_scene() -> Dict[str, Any]:
    return {
        "status": "pending",
        "visual_approval_status": "pending",
        "selected_image_candidate_id": None,
        "image_candidates": [],
    }


def _job(
    scenes: Dict[str, Any] = None,
    status: str = "awaiting_visual_approval",
    options: Dict[str, Any] = None,
) -> Dict[str, Any]:
    """Minimal job dict."""
    return {
        "status": status,
        "scenes": scenes or {},
        "options": options or {"video_model": "seedance-1-pro", "voice_model": "minimax"},
    }


# ---------- Tests: Job-level blockers ----------

class TestJobLevelChecks:

    def test_job_already_done_blocks(self):
        job = _job(status="done")
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "job_already_processing" for b in blockers)

    def test_job_video_generating_blocks(self):
        job = _job(status="video_generating")
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "job_already_processing" for b in blockers)

    def test_job_composing_blocks(self):
        job = _job(status="composing")
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "job_already_processing" for b in blockers)

    def test_no_scenes_blocks(self):
        job = _job(scenes={})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "no_scenes" for b in blockers)

    def test_scenes_none_blocks(self):
        job = _job(scenes=None)
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "no_scenes" for b in blockers)


# ---------- Tests: Scene-level blockers ----------

class TestSceneLevelChecks:

    def test_scene_not_approved_blocks(self, tmp_path):
        scenes = {"escena_1": _pending_scene()}
        job = _job(scenes=scenes)
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "scene_not_approved" for b in blockers)
        # blocker must identify which scene
        assert any(b.scene_id == "escena_1" for b in blockers)

    def test_scene_rejected_blocks(self):
        scene = _pending_scene()
        scene["visual_approval_status"] = "rejected"
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "scene_not_approved" for b in blockers)

    def test_scene_needs_regen_blocks(self):
        scene = _pending_scene()
        scene["visual_approval_status"] = "needs_regen"
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "scene_not_approved" for b in blockers)

    def test_approved_but_no_candidate_id_blocks(self):
        scene = _pending_scene()
        scene["visual_approval_status"] = "approved"
        scene["selected_image_candidate_id"] = None
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "no_selected_candidate" for b in blockers)

    def test_candidate_id_not_in_list_blocks(self):
        scene = _pending_scene()
        scene["visual_approval_status"] = "approved"
        scene["selected_image_candidate_id"] = "ghost_cand"
        scene["image_candidates"] = [_candidate(candidate_id="other_cand")]
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "candidate_not_found" for b in blockers)

    def test_image_file_missing_blocks(self, tmp_path):
        path = str(tmp_path / "nonexistent.jpg")
        scene = _approved_scene(image_path=path)
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "image_file_missing" for b in blockers)
        assert any(b.scene_id == "escena_1" for b in blockers)

    def test_skipped_scene_not_evaluated(self, tmp_path):
        """Scenes with status='skipped' are bypassed — gate should pass."""
        good_path = str(tmp_path / "good.jpg")
        Image.new("RGB", (10, 10), (100, 100, 100)).save(good_path)
        scene_ok = _approved_scene(image_path=good_path)
        scene_skip = {"status": "skipped", "visual_approval_status": "pending"}
        job = _job(scenes={"escena_1": scene_ok, "escena_2": scene_skip})
        ok, blockers = can_generate_video(job)
        errors = [b for b in blockers if b.severity == "error"]
        assert ok, f"Skipped scene should not block. Errors: {errors}"

    def test_locked_scene_not_evaluated(self, tmp_path):
        """Scenes with status='locked' are also bypassed."""
        good_path = str(tmp_path / "good.jpg")
        Image.new("RGB", (10, 10), (100, 100, 100)).save(good_path)
        scene_ok = _approved_scene(image_path=good_path)
        scene_lock = {"status": "locked", "visual_approval_status": "pending"}
        job = _job(scenes={"escena_1": scene_ok, "escena_2": scene_lock})
        ok, blockers = can_generate_video(job)
        errors = [b for b in blockers if b.severity == "error"]
        assert ok, f"Locked scene should not block. Errors: {errors}"


# ---------- Tests: Quality gate checks ----------

class TestQualityGateChecks:

    def test_low_resolution_blocks(self, tmp_path):
        path = str(tmp_path / "low_res.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(
            image_path=path,
            resolution_w=400,
            resolution_h=300,
        )
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "low_resolution" for b in blockers)

    def test_file_too_small_blocks(self, tmp_path):
        path = str(tmp_path / "tiny.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(
            image_path=path,
            file_size_kb=5.0,  # below IMAGE_MIN_SIZE_KB
        )
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "file_too_small" for b in blockers)

    def test_placeholder_image_blocks(self, tmp_path):
        path = str(tmp_path / "test_asset.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(image_path=path, is_placeholder=True)
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "placeholder_image" for b in blockers)

    def test_text_artifacts_block(self, tmp_path):
        path = str(tmp_path / "screenshot.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(image_path=path, has_text_artifacts=True)
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "text_artifacts" for b in blockers)

    def test_dark_image_blocks(self, tmp_path):
        path = str(tmp_path / "dark.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(image_path=path, darkness_score=10.0)
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "image_too_dark" for b in blockers)

    def test_blank_or_solid_image_blocks(self, tmp_path):
        path = str(tmp_path / "solid.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(image_path=path, blur_score=5.0)
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "image_blank_or_solid" for b in blockers)

    def test_empty_quality_checks_passes_without_blocking(self, tmp_path):
        """Old-schema candidates without quality_checks should not be blocked."""
        path = str(tmp_path / "old_schema.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(image_path=path)
        # Wipe quality_checks — simulates pre-Visual-Selection candidate
        scene["image_candidates"][0]["quality_checks"] = {}
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        errors = [b for b in blockers if b.severity == "error"]
        assert ok, f"Empty quality_checks should not block. Errors: {errors}"

    def test_parasite_logo_is_warning_not_error(self, tmp_path):
        """has_parasite_logos → warning only, not error."""
        path = str(tmp_path / "logo.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(image_path=path)
        scene["image_candidates"][0]["quality_checks"]["has_parasite_logos"] = True
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        logo_blockers = [b for b in blockers if b.code == "parasite_logo_warning"]
        assert len(logo_blockers) == 1
        assert logo_blockers[0].severity == "warning"
        # Gate should still pass
        errors = [b for b in blockers if b.severity == "error"]
        assert ok, f"Parasite logo should be warning only. Errors: {errors}"


# ---------- Tests: Budget gate ----------

class TestBudgetGate:

    def test_cost_over_cap_blocks(self, tmp_path):
        """Many long scenes should push cost over the default $20 cap."""
        # Each scene = 8s × $0.08 = $0.64 video
        # Also adds FLUX + audio per scene
        # 30 scenes × $0.64 ≈ $19.2 video alone; adding flux/audio pushes it over
        scenes = {}
        for i in range(30):
            path = str(tmp_path / f"img_{i}.jpg")
            Image.new("RGB", (10, 10)).save(path)
            scenes[f"escena_{i+1}"] = _approved_scene(
                scene_id=f"escena_{i+1}",
                candidate_id=f"cand_{i}",
                image_path=path,
                duration=8,
            )
        job = _job(scenes=scenes)
        ok, blockers = can_generate_video(job, budget_override=False)
        assert not ok
        assert any(b.code == "budget_cap_exceeded" for b in blockers)

    def test_budget_override_skips_cap(self, tmp_path):
        """budget_override=True allows over-cap jobs to proceed."""
        scenes = {}
        for i in range(30):
            path = str(tmp_path / f"img_{i}.jpg")
            Image.new("RGB", (10, 10)).save(path)
            scenes[f"escena_{i+1}"] = _approved_scene(
                scene_id=f"escena_{i+1}",
                candidate_id=f"cand_{i}",
                image_path=path,
                duration=8,
            )
        job = _job(scenes=scenes)
        ok, blockers = can_generate_video(job, budget_override=True)
        budget_errors = [b for b in blockers if b.code == "budget_cap_exceeded"]
        assert not budget_errors, "budget_override should suppress budget_cap_exceeded"

    def test_custom_budget_cap_respected(self, tmp_path):
        """Per-job budget_cap_usd in options is honoured."""
        path = str(tmp_path / "img.jpg")
        Image.new("RGB", (10, 10)).save(path)
        # A single 8-second scene costs ~$0.64 video + ~$0.05 flux + ~$0.01 audio ≈ $0.70
        # Set cap to $0.01 so it should definitely block
        scene = _approved_scene(image_path=path)
        job = _job(
            scenes={"escena_1": scene},
            options={"video_model": "seedance-1-pro", "voice_model": "minimax",
                     "budget_cap_usd": 0.01},
        )
        ok, blockers = can_generate_video(job)
        assert not ok
        assert any(b.code == "budget_cap_exceeded" for b in blockers)

    def test_high_cost_warning_non_blocking(self, tmp_path):
        """Cost between HIGH_COST_WARNING_USD and JOB_BUDGET_CAP_USD → warning only."""
        # 17 scenes × 8s × $0.08 = $10.88 video — above $10 warning threshold
        # but total with flux+audio may still be under $50 cap override
        # Use budget_cap_usd=50 to ensure we don't hit the hard cap
        scenes = {}
        for i in range(17):
            path = str(tmp_path / f"img_{i}.jpg")
            Image.new("RGB", (10, 10)).save(path)
            scenes[f"escena_{i+1}"] = _approved_scene(
                scene_id=f"escena_{i+1}",
                candidate_id=f"cand_{i}",
                image_path=path,
                duration=8,
            )
        job = _job(
            scenes=scenes,
            options={"video_model": "seedance-1-pro", "voice_model": "minimax",
                     "budget_cap_usd": 50.0},
        )
        ok, blockers = can_generate_video(job)
        high_cost = [b for b in blockers if b.code == "high_cost_warning"]
        assert len(high_cost) == 1
        assert high_cost[0].severity == "warning"


# ---------- Tests: Happy path ----------

class TestHappyPath:

    def test_single_approved_scene_passes(self, tmp_path):
        path = str(tmp_path / "valid.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(image_path=path)
        job = _job(scenes={"escena_1": scene})
        ok, blockers = can_generate_video(job)
        errors = [b for b in blockers if b.severity == "error"]
        assert ok, f"Single valid scene should pass. Errors: {errors}"

    def test_three_approved_scenes_pass(self, tmp_path):
        scenes = {}
        for i in range(1, 4):
            path = str(tmp_path / f"img_{i}.jpg")
            Image.new("RGB", (10, 10)).save(path)
            scenes[f"escena_{i}"] = _approved_scene(
                scene_id=f"escena_{i}",
                candidate_id=f"cand_{i}",
                image_path=path,
            )
        job = _job(scenes=scenes)
        ok, blockers = can_generate_video(job)
        errors = [b for b in blockers if b.severity == "error"]
        assert ok, f"Three valid scenes should pass. Errors: {errors}"

    def test_mixed_approved_and_skipped_passes(self, tmp_path):
        path = str(tmp_path / "img.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scenes = {
            "escena_1": _approved_scene(image_path=path),
            "escena_2": {"status": "skipped", "visual_approval_status": "pending"},
            "escena_3": _approved_scene(
                scene_id="escena_3", candidate_id="cand_3", image_path=path
            ),
        }
        job = _job(scenes=scenes)
        ok, blockers = can_generate_video(job)
        errors = [b for b in blockers if b.severity == "error"]
        assert ok, f"Skipped scene in the middle should not block. Errors: {errors}"

    def test_gate_returns_tuple(self, tmp_path):
        path = str(tmp_path / "img.jpg")
        Image.new("RGB", (10, 10)).save(path)
        scene = _approved_scene(image_path=path)
        job = _job(scenes={"escena_1": scene})
        result = can_generate_video(job)
        assert isinstance(result, tuple)
        ok, blockers = result
        assert isinstance(ok, bool)
        assert isinstance(blockers, list)

    def test_blockers_are_blocker_instances(self, tmp_path):
        scenes = {"escena_1": _pending_scene()}
        job = _job(scenes=scenes)
        _, blockers = can_generate_video(job)
        for b in blockers:
            assert isinstance(b, Blocker)
            assert hasattr(b, "code")
            assert hasattr(b, "message")
            assert hasattr(b, "severity")


# ---------- Tests: Blocker dataclass ----------

class TestBlockerDataclass:

    def test_to_dict_has_required_fields(self):
        b = Blocker(
            code="test_code",
            message="Test message",
            severity="error",
            scene_id="escena_1",
        )
        d = b.to_dict()
        assert d["code"] == "test_code"
        assert d["message"] == "Test message"
        assert d["severity"] == "error"
        assert d["scene_id"] == "escena_1"

    def test_default_severity_is_error(self):
        b = Blocker(code="x", message="y")
        assert b.severity == "error"

    def test_default_scene_id_is_none(self):
        b = Blocker(code="x", message="y")
        assert b.scene_id is None


# ---------- Tests: estimate_job_cost ----------

class TestEstimateJobCost:

    def test_returns_dict_with_expected_keys(self):
        job = _job(scenes={"e1": _pending_scene(), "e2": _pending_scene()})
        cost = estimate_job_cost(job)
        assert isinstance(cost, dict)
        # Must have at least a total key
        assert any("total" in k.lower() for k in cost)

    def test_cost_increases_with_scene_count(self):
        job_3 = _job(
            scenes={f"e{i}": _pending_scene() for i in range(3)},
            options={"video_model": "seedance-1-pro", "voice_model": "minimax",
                     "scene_count": 3},
        )
        job_6 = _job(
            scenes={f"e{i}": _pending_scene() for i in range(6)},
            options={"video_model": "seedance-1-pro", "voice_model": "minimax",
                     "scene_count": 6},
        )
        cost_3 = estimate_job_cost(job_3)
        cost_6 = estimate_job_cost(job_6)
        # Find total field regardless of exact key name
        def _total(d: dict) -> float:
            for k, v in d.items():
                if "total" in k.lower():
                    return float(v)
            return sum(float(v) for v in d.values() if isinstance(v, (int, float)))
        assert _total(cost_6) > _total(cost_3)
