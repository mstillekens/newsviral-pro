"""Tests for M11 scene editor — edit, approve, lock, regen, recompose."""
import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from scene_model import (
    SceneState,
    archive_current_version,
    bump_version,
    build_scenes_from_script,
    scenes_to_state_dict,
)
from scene_editor import (
    SceneEditorError,
    apply_approve,
    apply_lock,
    apply_scene_update,
    apply_unlock,
    build_elementos_from_scenes,
    check_recompose_readiness,
    prepare_for_regeneration,
    save_scene_to_job,
)


# ---------- Fixtures ----------

def _make_scene(
    scene_id="escena_1",
    index=0,
    status="done",
    locked=False,
    approved=False,
    video_output_path="v.mp4",
    audio_output_path="a.mp3",
    image_output_path="i.jpg",
    quality_score=80.0,
    version=1,
):
    s = SceneState(
        scene_id=scene_id,
        scene_index=index,
        status=status,
        locked=locked,
        approved=approved,
        video_output_path=video_output_path,
        audio_output_path=audio_output_path,
        image_output_path=image_output_path,
        quality_score=quality_score,
        version=version,
        visual_prompt="original visual prompt",
        motion_prompt="original motion",
        voiceover_text="original voiceover",
        video_model="seedance-1-pro",
        duration_secs_configured=8,
    )
    return s


def _make_job(*scenes: SceneState) -> dict:
    return {"scenes": scenes_to_state_dict(list(scenes)), "title": "Test Job", "events": []}


# ══════════ apply_scene_update ══════════

def test_scene_update_marks_needs_regen():
    scene = _make_scene(status="done")
    job = _make_job(scene)
    updated = apply_scene_update(job, "escena_1", {"visual_prompt": "new prompt"})
    assert updated.status == "needs_regen"
    assert updated.visual_prompt == "new prompt"


def test_locked_scene_cannot_be_updated():
    scene = _make_scene(locked=True)
    job = _make_job(scene)
    with pytest.raises(SceneEditorError, match="locked"):
        apply_scene_update(job, "escena_1", {"visual_prompt": "new"})


def test_update_only_known_fields():
    scene = _make_scene(status="done")
    job = _make_job(scene)
    # unknown fields are silently ignored
    updated = apply_scene_update(job, "escena_1", {
        "visual_prompt": "legit",
        "unknown_field_xyz": "should be ignored",
    })
    assert updated.visual_prompt == "legit"
    assert not hasattr(updated, "unknown_field_xyz")


def test_update_duration_clamps():
    scene = _make_scene(status="done")
    job = _make_job(scene)
    updated = apply_scene_update(job, "escena_1", {"duration_secs_configured": 99})
    assert updated.duration_secs_configured == 15  # clamped to max


def test_update_duration_clamps_low():
    scene = _make_scene(status="done")
    job = _make_job(scene)
    updated = apply_scene_update(job, "escena_1", {"duration_secs_configured": 0})
    assert updated.duration_secs_configured == 3  # clamped to min


def test_update_unknown_video_model_ignored():
    scene = _make_scene(status="done")
    job = _make_job(scene)
    updated = apply_scene_update(job, "escena_1", {"video_model": "fake-model-xyz"})
    # Should remain unchanged
    assert updated.video_model == "seedance-1-pro"


def test_update_pending_scene_stays_pending():
    """A pending scene (no outputs yet) should not be marked needs_regen."""
    scene = _make_scene(status="pending", video_output_path=None, audio_output_path=None)
    job = _make_job(scene)
    updated = apply_scene_update(job, "escena_1", {"visual_prompt": "new"})
    assert updated.status == "pending"


def test_update_no_change_does_not_mark_needs_regen():
    scene = _make_scene(status="done")
    job = _make_job(scene)
    # Same value → no change
    updated = apply_scene_update(job, "escena_1", {
        "visual_prompt": "original visual prompt"
    })
    assert updated.status == "done"


# ══════════ apply_approve ══════════

def test_approve_scene_sets_approved_true():
    scene = _make_scene(approved=False)
    job = _make_job(scene)
    updated = apply_approve(job, "escena_1")
    assert updated.approved is True


def test_approve_already_approved_is_idempotent():
    scene = _make_scene(approved=True)
    job = _make_job(scene)
    updated = apply_approve(job, "escena_1")
    assert updated.approved is True


def test_approve_low_quality_logs_warning(caplog):
    import logging
    scene = _make_scene(quality_score=30.0, approved=False)
    job = _make_job(scene)
    with caplog.at_level(logging.WARNING, logger="scene_editor"):
        apply_approve(job, "escena_1", force=False)
    assert any("quality" in r.message.lower() for r in caplog.records)


# ══════════ apply_lock / apply_unlock ══════════

def test_lock_scene_sets_locked_true():
    scene = _make_scene(locked=False)
    job = _make_job(scene)
    updated = apply_lock(job, "escena_1")
    assert updated.locked is True


def test_lock_scene_prevents_regeneration():
    scene = _make_scene(locked=True)
    job = _make_job(scene)
    with pytest.raises(SceneEditorError, match="locked"):
        prepare_for_regeneration(job, "escena_1")


def test_unlock_scene_sets_locked_false():
    scene = _make_scene(locked=True)
    job = _make_job(scene)
    updated = apply_unlock(job, "escena_1")
    assert updated.locked is False


def test_unlock_allows_subsequent_regen():
    scene = _make_scene(locked=True)
    job = _make_job(scene)
    unlocked = apply_unlock(job, "escena_1")
    save_scene_to_job(job, unlocked)
    # Should not raise
    prepped = prepare_for_regeneration(job, "escena_1")
    assert prepped.status == "pending"


# ══════════ versioning ══════════

def test_regenerate_scene_creates_new_version():
    scene = _make_scene(version=1, video_output_path="v1.mp4")
    job = _make_job(scene)
    prepped = prepare_for_regeneration(job, "escena_1", notes="manual regen")
    assert prepped.version == 2
    assert len(prepped.versions) == 1
    assert prepped.versions[0]["version"] == 1


def test_scene_versions_are_preserved():
    scene = _make_scene(version=1, video_output_path="v1.mp4")
    job = _make_job(scene)
    # First regen
    prepped = prepare_for_regeneration(job, "escena_1")
    save_scene_to_job(job, prepped)
    # Simulate new outputs
    scene2 = SceneState.from_dict(job["scenes"]["escena_1"])
    scene2.video_output_path = "v2.mp4"
    scene2.status = "done"
    save_scene_to_job(job, scene2)
    # Second regen — must preserve both versions
    prepped2 = prepare_for_regeneration(job, "escena_1")
    assert prepped2.version == 3
    assert len(prepped2.versions) == 2
    assert prepped2.versions[0]["version"] == 1
    assert prepped2.versions[1]["version"] == 2


def test_regen_clears_previous_outputs():
    scene = _make_scene(video_output_path="old.mp4", audio_output_path="old.mp3")
    job = _make_job(scene)
    prepped = prepare_for_regeneration(job, "escena_1")
    assert prepped.video_output_path is None
    assert prepped.audio_output_path is None


def test_regen_archives_error_field():
    scene = _make_scene()
    scene.error = "previous error"
    job = _make_job(scene)
    prepped = prepare_for_regeneration(job, "escena_1")
    # The archived version should have the old error
    assert prepped.versions[0]["error"] == "previous error"
    # The new version starts clean
    assert prepped.error is None


# ══════════ check_recompose_readiness ══════════

def test_recompose_blocks_when_scene_video_missing():
    s1 = _make_scene("escena_1", 0, video_output_path="v.mp4", audio_output_path="a.mp3")
    s2 = _make_scene("escena_2", 1, video_output_path=None, audio_output_path="a2.mp3")
    job = _make_job(s1, s2)
    result = check_recompose_readiness(job)
    assert result["can_recompose"] is False
    assert "escena_2" in result["missing"]


def test_recompose_blocks_when_audio_missing():
    s1 = _make_scene("escena_1", 0, video_output_path="v.mp4", audio_output_path=None)
    job = _make_job(s1)
    result = check_recompose_readiness(job)
    assert result["can_recompose"] is False
    assert "escena_1" in result["missing"]


def test_recompose_ok_when_all_outputs_present():
    s1 = _make_scene("escena_1", 0, video_output_path="v.mp4", audio_output_path="a.mp3")
    s2 = _make_scene("escena_2", 1, video_output_path="v2.mp4", audio_output_path="a2.mp3")
    job = _make_job(s1, s2)
    result = check_recompose_readiness(job)
    assert result["can_recompose"] is True


def test_recompose_warns_unapproved_but_allows():
    s1 = _make_scene("escena_1", 0, approved=False,
                     video_output_path="v.mp4", audio_output_path="a.mp3")
    job = _make_job(s1)
    result = check_recompose_readiness(job)
    assert result["can_recompose"] is True
    assert len(result["warnings"]) > 0
    assert "escena_1" in result["unapproved"]


def test_recompose_disabled_model_needs_no_video():
    s = _make_scene("escena_1", 0, video_output_path=None, audio_output_path="a.mp3")
    s.video_model = "disabled"
    job = _make_job(s)
    result = check_recompose_readiness(job)
    assert result["can_recompose"] is True


# ══════════ build_elementos_from_scenes ══════════

def test_build_elementos_includes_all_scenes():
    s1 = _make_scene("escena_1", 0, video_output_path="v1.mp4", audio_output_path="a1.mp3")
    s2 = _make_scene("escena_2", 1, video_output_path="v2.mp4", audio_output_path="a2.mp3")
    job = _make_job(s1, s2)
    el = build_elementos_from_scenes(job)
    assert "escena_1" in el["videos"]
    assert "escena_2" in el["videos"]
    assert el["audios"]["escena_1"] == "a1.mp3"


def test_build_elementos_uses_failed_sentinel_when_no_video():
    s = _make_scene("escena_1", 0, video_output_path=None, image_output_path=None)
    s.audio_output_path = "a.mp3"
    job = _make_job(s)
    el = build_elementos_from_scenes(job)
    assert el["videos"]["escena_1"] == "FAILED"


def test_build_elementos_uses_silent_sentinel_when_no_audio():
    s = _make_scene("escena_1", 0, audio_output_path=None)
    job = _make_job(s)
    el = build_elementos_from_scenes(job)
    assert el["audios"]["escena_1"] == "SILENT"


def test_build_elementos_prefers_video_over_image():
    s = _make_scene("escena_1", 0, video_output_path="v.mp4", image_output_path="i.jpg")
    job = _make_job(s)
    el = build_elementos_from_scenes(job)
    assert "escena_1" in el["videos"]
    # imagenes should be empty if we have videos
    assert len(el["imagenes"]) == 0


# ══════════ save_scene_to_job ══════════

def test_save_scene_to_job_persists_changes():
    scene = _make_scene()
    job = _make_job(scene)
    scene.visual_prompt = "changed"
    save_scene_to_job(job, scene)
    assert job["scenes"]["escena_1"]["visual_prompt"] == "changed"


def test_save_scene_creates_scenes_dict_if_missing():
    job = {"title": "Test", "events": []}
    scene = _make_scene()
    save_scene_to_job(job, scene)
    assert "scenes" in job
    assert "escena_1" in job["scenes"]
