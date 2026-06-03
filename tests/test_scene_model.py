"""Tests for SceneState dataclass — serialization, status transitions, builder."""
import pytest
from datetime import datetime

from scene_model import (
    SceneState,
    build_scenes_from_script,
    scenes_to_state_dict,
    scenes_from_state_dict,
    VALID_SCENE_STATUSES,
)


# ---------- SceneState basics ----------

def test_scene_state_defaults():
    s = SceneState(scene_id="escena_1", scene_index=0)
    assert s.status == "pending"
    assert s.is_anchor_scene is False
    assert s.approved is False
    assert s.version == 1


def test_scene_state_round_trip():
    s = SceneState(
        scene_id="escena_2",
        scene_index=1,
        status="done",
        visual_prompt="test prompt",
        voiceover_text="hello world",
        quality_score=87.5,
    )
    d = s.to_dict()
    restored = SceneState.from_dict(d)
    assert restored.scene_id == "escena_2"
    assert restored.status == "done"
    assert restored.quality_score == 87.5


def test_scene_state_from_dict_ignores_unknown_keys():
    d = SceneState(scene_id="escena_1", scene_index=0).to_dict()
    d["unknown_future_field"] = "some value"
    restored = SceneState.from_dict(d)
    assert restored.scene_id == "escena_1"


def test_mark_status_updates_timestamp():
    s = SceneState(scene_id="escena_1", scene_index=0)
    old_ts = s.updated_at
    s.mark_status("generating_image")
    assert s.status == "generating_image"
    assert s.updated_at >= old_ts


def test_mark_status_records_error():
    s = SceneState(scene_id="escena_1", scene_index=0)
    s.mark_status("failed", error="Replicate 500")
    assert s.error == "Replicate 500"
    assert s.status == "failed"


# ---------- build_scenes_from_script ----------

def _make_scenes(n: int):
    return {
        f"escena_{i+1}": {
            "imagen_prompt": f"visual {i+1}",
            "motion_prompt": f"motion {i+1}",
            "audio_script": f"audio {i+1}",
            "emotion": "neutral",
        }
        for i in range(n)
    }


def test_build_scenes_anchor_camera_first_and_last_are_anchor():
    scenes = build_scenes_from_script(_make_scenes(4), narrative_mode="anchor_camera")
    assert scenes[0].is_anchor_scene is True
    assert scenes[1].is_anchor_scene is False
    assert scenes[2].is_anchor_scene is False
    assert scenes[3].is_anchor_scene is True


def test_build_scenes_voiceover_only_no_anchors():
    scenes = build_scenes_from_script(_make_scenes(4), narrative_mode="voiceover_only")
    assert all(not s.is_anchor_scene for s in scenes)
    assert all(s.scene_type == "broll" for s in scenes)


def test_build_scenes_hybrid_reportage():
    scenes = build_scenes_from_script(_make_scenes(5), narrative_mode="hybrid_reportage")
    assert scenes[0].is_anchor_scene is True
    assert scenes[4].is_anchor_scene is True
    for s in scenes[1:4]:
        assert s.scene_type == "broll"


def test_build_scenes_correct_count():
    for n in (3, 5, 8):
        scenes = build_scenes_from_script(_make_scenes(n))
        assert len(scenes) == n


def test_build_scenes_inherits_config():
    scenes = build_scenes_from_script(
        _make_scenes(3),
        video_model="seedance-2-pro",
        voice_model="minimax",
        duration_secs=10,
    )
    for s in scenes:
        assert s.video_model == "seedance-2-pro"
        assert s.duration_secs_configured == 10


def test_build_scenes_populates_prompts():
    raw = _make_scenes(3)
    scenes = build_scenes_from_script(raw)
    assert scenes[0].visual_prompt == "visual 1"
    assert scenes[0].voiceover_text == "audio 1"
    assert scenes[0].motion_prompt == "motion 1"


# ---------- Serialization round-trip ----------

def test_scenes_to_and_from_state_dict():
    original = build_scenes_from_script(_make_scenes(3))
    d = scenes_to_state_dict(original)
    assert "escena_1" in d
    restored = scenes_from_state_dict(d)
    assert len(restored) == 3
    assert restored[0].scene_id == "escena_1"


def test_scenes_state_dict_keys_are_scene_ids():
    scenes = build_scenes_from_script(_make_scenes(4))
    d = scenes_to_state_dict(scenes)
    assert set(d.keys()) == {"escena_1", "escena_2", "escena_3", "escena_4"}


def test_build_scenes_maps_on_screen_text():
    from scene_model import build_scenes_from_script
    scenes = {
        "escena_1": {
            "imagen_prompt": "x", "motion_prompt": "y",
            "audio_script": "z", "emotion": "neutral",
            "on_screen_text": "PLAYA CERRADA EN TULUM",
        }
    }
    states = build_scenes_from_script(scenes, narrative_mode="voiceover_only")
    assert states[0].on_screen_text == "PLAYA CERRADA EN TULUM"
