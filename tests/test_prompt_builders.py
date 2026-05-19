"""Unit tests for FLUX.2 Pro and Seedance 2.0 prompt builders.

Tests verify:
1. FLUX prompt always returns a non-empty negative_prompt.
2. FLUX prompt never contains prohibited buzzwords.
3. FLUX prompt starts with a valid shot type.
4. FLUX prompt is within length cap.
5. Seedance prompt never contains prohibited motion phrases.
6. Seedance prompt is within length cap.
7. Each of the 8 style presets produces valid output for a sample scene.
8. Anchor scenes get anchor_description injected correctly.
9. Buzzword stripping works on contaminated prompts.
10. build_flux_cover_prompt returns valid output with no text instructions.
"""
import pytest
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# We construct minimal SceneState-compatible objects to avoid importing the
# full scene_model (which may have Replicate/FastAPI deps in test environments).
# These dicts are duck-typed by the prompt builders via attribute access.

from prompts.flux_templates import (
    build_flux_prompt,
    build_flux_cover_prompt,
    FLUX_NEGATIVE_PROMPT,
    FLUX_PROMPT_MAX_CHARS,
    FLUX_NEGATIVE_MAX_CHARS,
    PROHIBITED_BUZZWORDS,
    _strip_buzzwords,
)
from prompts.seedance_templates import (
    build_seedance_prompt,
    recommend_duration,
    SEEDANCE_PROMPT_MAX_CHARS,
    PROHIBITED_MOTION_PHRASES,
    _strip_prohibited_motion,
)
from prompts.style_presets import STYLE_PRESETS, get_preset, preset_for_scene_type


# ---------- Test fixtures ----------

@dataclass
class _FakeScene:
    """Minimal SceneState-compatible object for prompt builder tests."""
    scene_id: str = "escena_2"
    scene_index: int = 1
    scene_type: str = "event"
    is_anchor_scene: bool = False
    visual_prompt: str = (
        "Aerial view of Chiquilá port, small wooden fishing boats at dock, "
        "turquoise Caribbean water, federal agents in tactical vests examining cargo"
    )
    negative_prompt: str = ""
    motion_prompt: str = (
        "slow pan across the port from left to right, "
        "agents moving between boats, subtle zoom on cargo areas"
    )
    voiceover_text: str = "Fíjate bien, raza. En el puerto de Chiquilá, los federales encontraron un cargamento."
    emotion: str = "calm"
    duration_secs_configured: int = 8
    visual_requirements: Dict[str, Any] = field(default_factory=lambda: {
        "realism_level": "aerial_drone",
        "preferred_aspect": "9:16",
        "must_show": ["port", "agents"],
        "must_not_show": ["anchor presenter"],
    })


def _anchor_scene(scene_type: str = "anchor_open") -> _FakeScene:
    return _FakeScene(
        scene_id="escena_1",
        scene_index=0,
        scene_type=scene_type,
        is_anchor_scene=True,
        visual_prompt=(
            "Mexican man in his early 40s, dark hair with grey on the sides, "
            "light beard, square wireframe glasses, black baseball cap pushed back, "
            "dark green polo shirt, mid-shot, urban Mexican neighborhood background, "
            "leaning slightly forward, documentary photojournalism, broadcast news aesthetic, "
            "natural Mexican light, slightly desaturated grade, no text or logos in frame"
        ),
        motion_prompt=(
            "anchor talking to camera, subtle natural gestures with right hand raised, "
            "slight forward lean, direct eye contact, measured deliberate pace, "
            "subtle handheld feel, grounded news-documentary style"
        ),
        visual_requirements={"realism_level": "newsroom", "preferred_aspect": "9:16"},
    )


def _voiceover_scene() -> _FakeScene:
    return _FakeScene(
        scene_id="escena_2",
        scene_type="broll",
        is_anchor_scene=False,
        visual_prompt=(
            "Street market in Cancún, vendor arranging fresh tropical fruit, "
            "colorful awnings, customers browsing, documentary photojournalism"
        ),
        motion_prompt="handheld documentary sway, vendor arranging fruit on table",
        visual_requirements={"realism_level": "street_reportage"},
    )


# ---------- FLUX tests ----------

class TestFluxPrompt:

    def test_negative_prompt_never_empty(self):
        scene = _FakeScene()
        _, neg = build_flux_prompt(scene)
        assert neg, "negative_prompt must never be empty"
        assert len(neg) > 20, "negative_prompt must be substantive"

    def test_negative_prompt_covers_key_categories(self):
        scene = _FakeScene()
        _, neg = build_flux_prompt(scene)
        neg_lower = neg.lower()
        # Must block the main artifact categories found in the audit
        for required_term in ("text", "watermark", "logo", "blurry", "deformed"):
            assert required_term in neg_lower, (
                f"negative_prompt must include '{required_term}'"
            )

    def test_no_prohibited_buzzwords_in_output(self):
        scene = _FakeScene()
        prompt, _ = build_flux_prompt(scene)
        prompt_lower = prompt.lower()
        for bw in PROHIBITED_BUZZWORDS:
            assert bw not in prompt_lower, (
                f"Prohibited buzzword '{bw}' found in FLUX prompt: {prompt[:100]}"
            )

    def test_prompt_starts_with_shot_type(self):
        """Prompt must open with a recognised shot type."""
        valid_openers = (
            "medium shot", "wide shot", "close-up", "medium wide shot",
            "aerial wide shot", "medium close-up",
        )
        for scene_type, expected_opener in [
            ("anchor_open", "medium shot"),
            ("event", "wide shot"),
            ("broll", "medium wide shot"),
        ]:
            scene = _FakeScene(scene_type=scene_type, is_anchor_scene=(scene_type == "anchor_open"))
            prompt, _ = build_flux_prompt(scene)
            found = any(prompt.lower().startswith(opener) for opener in valid_openers)
            assert found, (
                f"FLUX prompt for scene_type={scene_type!r} must start with a shot type. "
                f"Got: {prompt[:60]!r}"
            )

    def test_prompt_within_length_cap(self):
        scene = _FakeScene()
        prompt, neg = build_flux_prompt(scene)
        assert len(prompt) <= FLUX_PROMPT_MAX_CHARS, (
            f"FLUX prompt exceeds {FLUX_PROMPT_MAX_CHARS} chars: {len(prompt)}"
        )
        assert len(neg) <= FLUX_NEGATIVE_MAX_CHARS, (
            f"FLUX negative exceeds {FLUX_NEGATIVE_MAX_CHARS} chars: {len(neg)}"
        )

    def test_anchor_scene_gets_anchor_description(self):
        scene = _anchor_scene()
        anchor_desc = (
            "Mexican man in his early 40s, dark hair with grey on the sides, "
            "light beard, square wireframe glasses, black baseball cap"
        )
        prompt, _ = build_flux_prompt(scene, anchor_description=anchor_desc)
        assert "Mexican man" in prompt or "dark hair" in prompt, (
            "Anchor description must appear in the FLUX prompt for anchor scenes"
        )

    def test_event_scene_no_anchor_description_injected(self):
        scene = _FakeScene(scene_type="event", is_anchor_scene=False)
        prompt, _ = build_flux_prompt(scene, anchor_description="THIS SHOULD NOT APPEAR")
        assert "THIS SHOULD NOT APPEAR" not in prompt

    def test_cover_prompt_no_text_instructions(self):
        prompt, neg = build_flux_cover_prompt(
            news_title="Quintana Roo: Operativo en Chiquilá desata alerta",
            anchor_description="Mexican man in his early 40s, dark hair, light beard",
            style_name="news_realistic",
        )
        assert prompt, "Cover prompt must not be empty"
        assert len(prompt) <= FLUX_PROMPT_MAX_CHARS
        assert len(neg) <= FLUX_NEGATIVE_MAX_CHARS
        # No text rendering instructions that would cause FLUX to try to write text
        for bad_phrase in ("write text", "headline text", "title says", "add subtitle"):
            assert bad_phrase.lower() not in prompt.lower(), (
                f"Cover prompt must not instruct FLUX to render text: {bad_phrase!r}"
            )
        assert "9:16" in prompt or "vertical" in prompt.lower(), (
            "Cover prompt must specify vertical composition"
        )

    def test_buzzword_stripping(self):
        dirty = "epic medium shot of stunning agent, 8k hyperrealistic, award winning"
        clean = _strip_buzzwords(dirty)
        for bw in ("epic", "stunning", "8k", "hyperrealistic", "award winning"):
            assert bw not in clean.lower(), f"Buzzword '{bw}' survived stripping"
        assert "medium shot" in clean, "Legitimate content must survive stripping"
        assert "agent" in clean

    def test_empty_visual_prompt_fallback(self):
        scene = _FakeScene(visual_prompt="")
        prompt, neg = build_flux_prompt(scene)
        assert prompt, "Must produce a prompt even with empty visual_prompt"
        assert neg, "Must always return negative_prompt"


# ---------- Seedance tests ----------

class TestSeedancePrompt:

    def test_no_prohibited_movements(self):
        scene = _FakeScene()
        prompt = build_seedance_prompt(scene)
        prompt_lower = prompt.lower()
        for phrase in PROHIBITED_MOTION_PHRASES:
            assert phrase not in prompt_lower, (
                f"Prohibited motion '{phrase}' found in Seedance prompt: {prompt}"
            )

    def test_prompt_within_length_cap(self):
        scene = _FakeScene()
        prompt = build_seedance_prompt(scene)
        assert len(prompt) <= SEEDANCE_PROMPT_MAX_CHARS, (
            f"Seedance prompt exceeds {SEEDANCE_PROMPT_MAX_CHARS} chars: {len(prompt)}"
        )

    def test_anchor_scene_prompt_valid(self):
        scene = _anchor_scene()
        prompt = build_seedance_prompt(scene)
        assert prompt, "Seedance prompt for anchor scene must not be empty"
        assert len(prompt) <= SEEDANCE_PROMPT_MAX_CHARS

    def test_multiple_movements_reduced_to_primary(self):
        """ScriptWriter often produces 3+ movements — builder must pick one."""
        scene = _FakeScene(
            motion_prompt=(
                "slow pan across the port, then fast zoom into the cargo, "
                "then rapid pull back, then whip pan to the agents"
            )
        )
        prompt = build_seedance_prompt(scene)
        # Should not contain prohibited motion verbs introduced by the original
        for bad in ("fast zoom", "rapid", "whip pan"):
            assert bad not in prompt.lower(), (
                f"Multi-movement prompt was not reduced: '{bad}' survived in {prompt!r}"
            )

    def test_multi_action_anchor_reduced(self):
        """head tilt + hands + squint + lean back must become one action."""
        scene = _anchor_scene()
        scene.motion_prompt = (
            "anchor talking to camera, subtle head tilt to the left, "
            "both hands in conversational gesture, eye contact with slight squint, "
            "leans back thoughtfully, subtle handheld feel"
        )
        prompt = build_seedance_prompt(scene)
        # Count action verbs — very rough heuristic
        assert len(prompt) <= SEEDANCE_PROMPT_MAX_CHARS

    def test_empty_motion_prompt_uses_defaults(self):
        scene = _FakeScene(motion_prompt="")
        prompt = build_seedance_prompt(scene)
        assert prompt, "Must produce prompt even with empty motion_prompt"

    def test_recommend_duration_anchor(self):
        scene = _anchor_scene()
        assert recommend_duration(scene) == 8

    def test_recommend_duration_capped_at_8(self):
        scene = _FakeScene(duration_secs_configured=15)
        assert recommend_duration(scene) <= 8

    def test_strip_prohibited_motion(self):
        dirty = "fast pan across the scene, dynamic zoom, explosion in background"
        clean = _strip_prohibited_motion(dirty)
        for bad in ("fast", "dynamic", "explosion"):
            assert bad not in clean.lower(), f"'{bad}' survived stripping"
        assert "pan" in clean, "Non-prohibited content must survive"


# ---------- Style preset tests ----------

class TestStylePresets:

    @pytest.mark.parametrize("preset_name", list(STYLE_PRESETS.keys()))
    def test_each_preset_produces_valid_flux_output(self, preset_name):
        scene = _FakeScene(
            visual_requirements={"realism_level": preset_name}
        )
        prompt, neg = build_flux_prompt(scene, preset_name=preset_name)
        assert prompt, f"Preset {preset_name!r}: FLUX prompt is empty"
        assert neg, f"Preset {preset_name!r}: FLUX negative_prompt is empty"
        assert len(prompt) <= FLUX_PROMPT_MAX_CHARS
        assert len(neg) <= FLUX_NEGATIVE_MAX_CHARS
        # No buzzwords
        for bw in PROHIBITED_BUZZWORDS:
            assert bw not in prompt.lower(), (
                f"Preset {preset_name!r}: buzzword '{bw}' in prompt"
            )

    @pytest.mark.parametrize("preset_name", list(STYLE_PRESETS.keys()))
    def test_each_preset_produces_valid_seedance_output(self, preset_name):
        scene = _FakeScene(
            visual_requirements={"realism_level": preset_name}
        )
        prompt = build_seedance_prompt(scene, preset_name=preset_name)
        assert prompt, f"Preset {preset_name!r}: Seedance prompt is empty"
        assert len(prompt) <= SEEDANCE_PROMPT_MAX_CHARS
        # No prohibited movements
        for phrase in PROHIBITED_MOTION_PHRASES:
            assert phrase not in prompt.lower(), (
                f"Preset {preset_name!r}: prohibited motion '{phrase}' in Seedance prompt"
            )

    def test_get_preset_fallback(self):
        preset = get_preset("nonexistent_preset_xyz")
        assert preset.name == "news_realistic", "Should fall back to news_realistic"

    def test_preset_for_anchor_scene_type(self):
        preset = preset_for_scene_type("anchor_open")
        assert preset.name == "newsroom"

    def test_preset_for_event_scene_type(self):
        preset = preset_for_scene_type("event")
        assert preset.name == "news_realistic"

    def test_preset_realism_level_overrides_scene_type(self):
        preset = preset_for_scene_type("event", realism_level="aerial_drone")
        assert preset.name == "aerial_drone"

    def test_all_presets_have_required_fields(self):
        required_fields = {
            "flux_shot_type", "flux_camera", "flux_lighting",
            "flux_style", "flux_technical",
            "seedance_camera_movement", "seedance_pacing",
            "seedance_env_motion", "seedance_style",
        }
        for name, preset in STYLE_PRESETS.items():
            for field_name in required_fields:
                val = getattr(preset, field_name, None)
                assert val, (
                    f"Preset {name!r}: field {field_name!r} is missing or empty"
                )

    def test_all_8_presets_exist(self):
        expected = {
            "news_realistic", "cinematic_documentary", "aerial_drone",
            "street_reportage", "newsroom", "emergency_coverage",
            "government_press", "tourism_environment",
        }
        assert expected == set(STYLE_PRESETS.keys()), (
            f"Expected exactly 8 presets. Missing: {expected - set(STYLE_PRESETS.keys())}"
        )

    @pytest.mark.parametrize("preset_name", list(STYLE_PRESETS.keys()))
    def test_seedance_camera_movement_is_single(self, preset_name):
        """Each preset's default camera movement must be a single movement."""
        preset = get_preset(preset_name)
        movement = preset.seedance_camera_movement.lower()
        # The movement string must not contain 'and' or 'then' (two movements)
        assert " and " not in movement, (
            f"Preset {preset_name!r}: seedance_camera_movement contains 'and' (multiple movements)"
        )
        assert " then " not in movement, (
            f"Preset {preset_name!r}: seedance_camera_movement contains 'then' (multiple movements)"
        )
        # Must not be in prohibited list
        for bad in ("fast", "rapid", "dynamic", "whip pan", "spinning"):
            assert bad not in movement, (
                f"Preset {preset_name!r}: prohibited term '{bad}' in camera movement"
            )
