"""Tests V2: Script.continuous_narration y scene_boundaries."""
import pytest
from script_writer import Script
from dataclasses import fields


def _make_script(scene_narrations: list) -> Script:
    scenes = {
        f"escena_{i+1}": {
            "imagen_prompt": "test",
            "motion_prompt": "test",
            "audio_script": narr,
            "on_screen_text": "",
            "duration_seconds": 6,
            "camera_style": "anchor_camera",
            "mood": "neutral",
            "transition": "cut",
            "emotion": "auto",
        }
        for i, narr in enumerate(scene_narrations)
    }
    return Script(
        news_url="http://test.com",
        persona_id="don_polibruh",
        anchor_id="don_polibruh",
        anchor_name="Don Poliburo",
        style="documentary",
        narrative_mode="anchor_camera",
        scene_count=len(scene_narrations),
        scenes=scenes,
        model="claude-haiku-4-5",
        raw_response="{}",
    )


def test_continuous_narration_joins_scenes():
    s = _make_script([
        "Esta noche el gobernador anunció medidas.",
        "En el mercado Benito Juárez los precios.",
        "Eso es todo lo que sabemos por ahora.",
    ])
    assert "gobernador" in s.continuous_narration
    assert "mercado" in s.continuous_narration
    assert "sabemos" in s.continuous_narration


def test_continuous_narration_single_string():
    s = _make_script(["Hola mundo.", "Adiós mundo."])
    assert isinstance(s.continuous_narration, str)
    # Must not contain scene markers
    assert "##" not in s.continuous_narration


def test_scene_boundaries_length_matches_scene_count():
    s = _make_script(["texto uno", "texto dos", "texto tres"])
    assert len(s.scene_boundaries) == 3


def test_scene_boundaries_contains_per_scene_text():
    s = _make_script(["primera narración aquí", "segunda narración aquí"])
    assert s.scene_boundaries[0] == "primera narración aquí"
    assert s.scene_boundaries[1] == "segunda narración aquí"


def test_empty_scenes_gives_empty_continuous():
    s = _make_script([])
    assert s.continuous_narration == ""
    assert s.scene_boundaries == []
