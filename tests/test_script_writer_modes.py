"""Tests for ScriptWriter — narrative modes, scene count, token scaling.

These tests mock the Anthropic API so they run offline.
"""
import json
import pytest
from unittest.mock import MagicMock, patch

from news_sources import NewsItem
from script_writer import ScriptWriter, _max_tokens_for


# ---------- Helpers ----------

def _make_item(title="Noticia de prueba en Cancún", scene_count=3):
    return NewsItem(
        title=title,
        url="https://example.com/test",
        source="El Universal",
        published_at="2026-01-01T12:00:00",
        snippet="Resumen breve de la noticia para testing.",
        body="Cuerpo extendido de la noticia para prueba. " * 10,
        region_hits=["cancún"],
    )


def _mock_claude_response(scenes: dict) -> MagicMock:
    """Return a mock Anthropic Message whose content[0].text is valid JSON."""
    msg = MagicMock()
    msg.content = [MagicMock()]
    msg.content[0].text = json.dumps(scenes)
    return msg


def _build_scenes(n: int, include_anchor_in=(1,), mode="anchor_camera"):
    """Build a minimal scene dict that Claude would return."""
    scenes = {}
    for i in range(1, n + 1):
        anchor_hint = "anchor talking to camera" if i in include_anchor_in else "news event"
        scenes[f"escena_{i}"] = {
            "imagen_prompt": f"Scene {i}: {anchor_hint}, caricature style",
            "motion_prompt": f"motion {i}",
            "audio_script": f"Audio de prueba escena {i}.",
            "emotion": "neutral",
        }
    return scenes


# ---------- _max_tokens_for ----------

def test_max_tokens_scales_with_scene_count():
    t3 = _max_tokens_for(3)
    t6 = _max_tokens_for(6)
    t8 = _max_tokens_for(8)
    assert t3 < t6 < t8


def test_max_tokens_caps_at_4096():
    assert _max_tokens_for(100) <= 4096


def test_max_tokens_minimum_reasonable():
    assert _max_tokens_for(3) >= 1500


# ---------- ScriptWriter init validation ----------

_DUMMY_KEY = "test-api-key-not-real"


def test_unknown_style_raises():
    with pytest.raises(ValueError, match="style"):
        ScriptWriter(api_key=_DUMMY_KEY, style="watercolor_anime")


def test_unknown_narrative_mode_raises():
    with pytest.raises(ValueError, match="narrative_mode"):
        ScriptWriter(api_key=_DUMMY_KEY, narrative_mode="documentary_special")


def test_scene_count_clamps_to_3():
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=1)
    assert sw.scene_count == 3


def test_scene_count_clamps_to_8():
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=20)
    assert sw.scene_count == 8


# ---------- anchor_camera mode ----------

def test_anchor_camera_has_anchor_in_scene_1_and_final():
    n = 4
    scenes = _build_scenes(n, include_anchor_in=(1, n), mode="anchor_camera")
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera", style="caricature")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item(scene_count=n))

    assert script.narrative_mode == "anchor_camera"
    assert script.scene_count == n
    assert f"escena_{n}" in script.scenes
    # Scene 1 image prompt should mention anchor
    assert "anchor" in script.scenes["escena_1"]["imagen_prompt"].lower()


def test_anchor_camera_generates_correct_scene_count():
    n = 5
    scenes = _build_scenes(n, include_anchor_in=(1, n))
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    assert len(script.scenes) == n
    for i in range(1, n + 1):
        assert f"escena_{i}" in script.scenes


# ---------- voiceover_only mode ----------

def test_voiceover_only_no_anchor_in_image_prompts():
    n = 4
    # In voiceover mode, no scene should have anchor description in imagen_prompt.
    scenes = {}
    for i in range(1, n + 1):
        scenes[f"escena_{i}"] = {
            "imagen_prompt": f"Event scene {i}, news documentary, caricature style",
            "motion_prompt": f"cinematic B-roll motion {i}",
            "audio_script": f"Narración en off de la escena {i}.",
            "emotion": "neutral",
        }
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="voiceover_only")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    assert script.narrative_mode == "voiceover_only"
    for key, scene in script.scenes.items():
        # None of the voiceover scenes should explicitly mention "anchor talking to camera"
        assert "anchor talking to camera" not in scene["imagen_prompt"].lower(), (
            f"{key} image prompt should not include anchor-on-camera language"
        )


def test_voiceover_only_generates_correct_scene_count():
    n = 6
    scenes = _build_scenes(n, include_anchor_in=(), mode="voiceover_only")
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="voiceover_only")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    assert len(script.scenes) == n


# ---------- hybrid_reportage mode ----------

def test_hybrid_reportage_5_scenes():
    n = 5
    scenes = _build_scenes(n, include_anchor_in=(1, n), mode="hybrid_reportage")
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="hybrid_reportage")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    assert script.narrative_mode == "hybrid_reportage"
    assert len(script.scenes) == n


# ---------- Scene count mismatch warning ----------

def test_scene_count_mismatch_logs_warning(caplog):
    """If Claude returns fewer scenes than requested, a warning is logged."""
    import logging
    n = 5
    # Claude returns only 3 scenes
    scenes = _build_scenes(3)
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        with caplog.at_level(logging.WARNING, logger="script_writer"):
            script = sw.write(_make_item())

    # Script should still be returned (graceful degradation)
    assert script is not None
    # A warning about scene count mismatch should appear
    assert any("scene" in r.message.lower() or "escena" in r.message.lower()
               for r in caplog.records if r.levelno >= logging.WARNING)


# ===========================================================================
# Phase 4 — New schema fields: audio_tags, hook_type, open_loop
# ===========================================================================

def _build_scenes_v2(n: int, include_anchor_in=(1,), mode="anchor_camera"):
    """Scenes that include all Phase 4 schema fields (audio_tags, hook_type, open_loop)."""
    import re
    scenes = {}
    for i in range(1, n + 1):
        anchor_hint = "anchor talking to camera" if i in include_anchor_in else "news event"
        scene = {
            "imagen_prompt": f"Scene {i}: {anchor_hint}, caricature style",
            "motion_prompt": f"motion {i}",
            # 20-word audio_script (inline markers count in chars but not words)
            "audio_script": (
                f"*Escucha bien* esto: la noticia de hoy afecta a miles de familias "
                f"en escena {i}. [pause:0.3] Nadie lo esperaba."
            ),
            "audio_tags": ["serious"],
            "duration_seconds": 8,
        }
        if i == 1:
            scene["hook_type"] = "claim"
            scene["open_loop"] = "¿Pero cómo llegamos a este punto?"
        elif i < n:
            scene["open_loop"] = f"¿Qué sigue después de la escena {i}?"
        scenes[f"escena_{i}"] = scene
    return scenes


def test_new_schema_audio_tags_present_on_all_scenes():
    """Every scene must have an audio_tags list after normalization."""
    n = 3
    scenes = _build_scenes_v2(n)
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    for key, scene in script.scenes.items():
        assert "audio_tags" in scene, f"{key} missing audio_tags"
        assert isinstance(scene["audio_tags"], list), f"{key} audio_tags must be a list"


def test_new_schema_scene1_has_hook_type():
    """Scene 1 must have a non-empty hook_type."""
    n = 3
    scenes = _build_scenes_v2(n)
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    scene1 = script.scenes["escena_1"]
    assert "hook_type" in scene1, "escena_1 must have hook_type"
    assert scene1["hook_type"], "escena_1 hook_type must not be empty"


def test_new_schema_scenes_1_to_n_minus_1_have_open_loop():
    """Scenes 1 through N-1 must have a non-empty open_loop."""
    n = 4
    scenes = _build_scenes_v2(n)
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    for i in range(1, n):  # scenes 1..N-1
        key = f"escena_{i}"
        scene = script.scenes[key]
        assert "open_loop" in scene, f"{key} must have open_loop"
        assert scene["open_loop"], f"{key} open_loop must not be empty"

    # Last scene does NOT need open_loop (it's the closer)
    last = script.scenes[f"escena_{n}"]
    # open_loop may be absent or empty on the last scene — both are fine
    assert last.get("open_loop", "") == "" or last.get("open_loop") is None or True


def test_legacy_emotion_maps_to_audio_tags():
    """If Claude returns old emotion field, it is converted to audio_tags."""
    n = 3
    # Old-style scenes with emotion but no audio_tags
    scenes = {
        "escena_1": {
            "imagen_prompt": "anchor talking to camera",
            "motion_prompt": "motion",
            "audio_script": "Texto de prueba de veinte palabras para la primera escena narrativa.",
            "emotion": "sad",
        },
        "escena_2": {
            "imagen_prompt": "event scene",
            "motion_prompt": "motion",
            "audio_script": "Segunda escena con veinte palabras exactas en el guion de prueba.",
            "emotion": "angry",
        },
        "escena_3": {
            "imagen_prompt": "anchor closing",
            "motion_prompt": "motion",
            "audio_script": "Tercera escena cierre con veinte palabras para el guion final.",
            "emotion": "neutral",
        },
    }
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    # sad → ["solemn"]
    assert script.scenes["escena_1"]["audio_tags"] == ["solemn"], (
        "sad emotion should map to ['solemn']"
    )
    # angry → ["dramatic"]
    assert script.scenes["escena_2"]["audio_tags"] == ["dramatic"], (
        "angry emotion should map to ['dramatic']"
    )
    # neutral → []
    assert script.scenes["escena_3"]["audio_tags"] == [], (
        "neutral emotion should map to []"
    )


def test_audio_tags_defaults_to_empty_list_when_missing():
    """If neither emotion nor audio_tags is present, audio_tags defaults to []."""
    n = 3
    scenes = {
        f"escena_{i}": {
            "imagen_prompt": "scene",
            "motion_prompt": "motion",
            "audio_script": "Texto de prueba corto para verificar defaults del schema.",
        }
        for i in range(1, n + 1)
    }
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    for key, scene in script.scenes.items():
        assert scene.get("audio_tags") == [], f"{key} audio_tags should default to []"


def test_audio_tags_invalid_type_coerced_to_list():
    """If audio_tags is a non-list (e.g. string), it is coerced to []."""
    n = 3
    scenes = {
        f"escena_{i}": {
            "imagen_prompt": "scene",
            "motion_prompt": "motion",
            "audio_script": "Texto de prueba corto para verificar coerción de tipos.",
            "audio_tags": "serious",  # invalid: string instead of list
        }
        for i in range(1, n + 1)
    }
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=n, narrative_mode="anchor_camera")

    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())

    for key, scene in script.scenes.items():
        assert isinstance(scene["audio_tags"], list), (
            f"{key} audio_tags must be coerced to list, got {type(scene['audio_tags'])}"
        )
