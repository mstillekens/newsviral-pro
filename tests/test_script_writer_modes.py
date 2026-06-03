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


def test_classify_news_type():
    from script_writer import classify_news_type
    def it(title):
        return NewsItem(title=title, url="u", source="", published_at="", snippet="", body="", region_hits=[])
    assert classify_news_type(it("Clausuran 37 hoteles en Cancún")) == "breaking"
    assert classify_news_type(it("¿Por qué subió el predial en Chetumal?")) == "explainer"
    assert classify_news_type(it("El peso cierra: esto te cuesta más")) == "economica"


def test_hook_guidance_in_system_prompt():
    scenes = _build_scenes(3)
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3, narrative_mode="anchor_camera")
    captured = {}
    def _capture(**kw):
        captured["system"] = kw.get("system", "")
        return _mock_claude_response(scenes)
    with patch.object(sw.client.messages, "create", side_effect=_capture):
        sw.write(_make_item(title="Clausuran 37 hoteles en Cancún"))
    assert "GANCHO SUGERIDO" in captured["system"]


import script_writer as _sw

def test_system_templates_mention_on_screen_text():
    for tpl in (_sw._ANCHOR_CAMERA_SYSTEM, _sw._VOICEOVER_ONLY_SYSTEM, _sw._HYBRID_REPORTAGE_SYSTEM):
        assert "on_screen_text" in tpl


def test_scene_template_includes_on_screen_text():
    from script_writer import _build_scene_template
    tpl = _build_scene_template(3, "anchor_camera")
    assert "on_screen_text" in tpl
    # Escena 1 debe pedir el gancho on-screen
    assert tpl.count("on_screen_text") == 3


def test_write_normalizes_scenes_adds_on_screen_text():
    # Claude devuelve solo 4 claves, sin on_screen_text
    scenes = _build_scenes(3)
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3, narrative_mode="anchor_camera")
    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())
    assert "on_screen_text" in script.scenes["escena_1"]
    assert isinstance(script.scenes["escena_1"]["duration_seconds"], int)


def _capture_system(sw, scenes, **write_kwargs):
    cap = {}
    def _c(**kw):
        cap["system"] = kw.get("system", "")
        return _mock_claude_response(scenes)
    with patch.object(sw.client.messages, "create", side_effect=_c):
        sw.write(_make_item(), **write_kwargs)
    return cap["system"]


def test_low_credibility_forces_tentative_language():
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3)
    sys_low = _capture_system(sw, _build_scenes(3), credibility=0.3)
    assert "tentativo" in sys_low.lower() or "reportan que" in sys_low.lower()


def test_high_credibility_allows_absolute_language():
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3)
    sys_high = _capture_system(sw, _build_scenes(3), credibility=0.9)
    assert "confirmado" in sys_high.lower()


def test_credible_source_enables_absolute_language_end_to_end():
    """Punta a punta: una fuente creíble (vía credibility_for_item, lo que el
    dispatch pone en item_dict['_credibility']) habilita lenguaje absoluto."""
    from credibility import credibility_for_item
    cred = credibility_for_item({"url": "https://sipse.com/noticia-cancun"})
    assert cred >= 0.7
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3)
    sys_prompt = _capture_system(sw, _build_scenes(3), credibility=cred)
    assert "confirmado" in sys_prompt.lower()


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
