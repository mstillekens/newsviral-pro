"""Seedance 2.0 motion prompt builder.

build_seedance_prompt(scene, approved_image) → str

Key principle: Seedance animates an input IMAGE guided by the motion prompt.
The prompt describes MOVEMENT and CAMERA BEHAVIOR only — not the content of
the image. Content is already fixed in the approved image.

Structure enforced:
    [CAMERA MOVEMENT], [SUBJECT MOTION], [ENVIRONMENT MOTION],
    [PACING], [STYLE]

Rules (enforced at build time):
- CAMERA MOVEMENT: exactly ONE movement verb. Multiple movements cause morphing.
    Allowed: static lock-off, slow push in, slow pull back, slow pan left,
             slow pan right, handheld documentary sway, low-altitude drone forward,
             gentle dolly, gentle tilt down, gentle tilt up
    Blocked: fast, rapid, dynamic, whip pan, spinning, extreme zoom
- SUBJECT MOTION: ONE physical action described as a verb phrase.
    Good: "anchor leans slightly forward"
    Bad:  "anchor tilts head + raises hand + squints + leans back" (4 actions)
- ENVIRONMENT MOTION: subtle atmospheric effect — wind, water, distant traffic.
    Never: explosion, lightning, smoke storm, shaking ground
- PACING: always one of {slow, gentle, documentary pace, formal measured pace}.
    Never: fast, dynamic, urgent, energetic
- STYLE: echoes the approved_image source style for coherence.
- Prompt length cap: 350 chars (Seedance's effective context window is shorter
    than FLUX — longer prompts produce inconsistent motion).

Duration guidance (returned as a separate hint, not embedded in prompt):
    - 5s: static scenes, minimal motion (portrait, establishing aerial)
    - 8s: scenes with one clear subject motion
    - >8s: high risk of drift and morphing in Seedance 2.0 — avoid
"""
from __future__ import annotations

import re
from typing import Optional, TYPE_CHECKING

from prompts.style_presets import get_preset, preset_for_scene_type

if TYPE_CHECKING:
    from scene_model import SceneState, ImageCandidate


# ---------- Constants ----------

SEEDANCE_PROMPT_MAX_CHARS: int = 350

# Single allowed movements — must be used as-is or as a fragment of a longer phrase
ALLOWED_CAMERA_MOVEMENTS: tuple = (
    "static lock-off",
    "slow push in",
    "slow pull back",
    "slow pan left",
    "slow pan right",
    "gentle dolly",
    "gentle tilt down",
    "gentle tilt up",
    "handheld documentary sway",
    "low-altitude drone forward",
    "low-altitude drone slow forward",
)

# These trigger warping, morphing, or unrealistic motion in Seedance 2.0
PROHIBITED_MOTION_PHRASES: frozenset = frozenset({
    "fast", "rapid", "quick", "sudden", "dynamic", "energetic",
    "whip pan", "spinning", "rotate", "360", "extreme zoom",
    "zoom in fast", "zoom out fast", "dramatic zoom",
    "explosion", "lightning", "earthquake", "shaking ground",
    "crash", "fire burst", "smoke storm", "flash",
    "lens flare burst", "strobe", "flicker",
    "hyper lapse", "time lapse",
    "aggressively", "violently", "urgently",
})

# Default environment motion by preset name
_PRESET_ENV_MOTION: dict = {
    "news_realistic":        "distant street activity in background",
    "cinematic_documentary": "gentle wind moving leaves or fabric",
    "aerial_drone":          "distant vehicles moving, ocean surface ripple",
    "street_reportage":      "pedestrians passing at rear",
    "newsroom":              "background screens with subtle content change",
    "emergency_coverage":    "emergency vehicle lights in distance",
    "government_press":      "press corps subtle movement in background",
    "tourism_environment":   "tropical vegetation swaying in breeze",
}


# ---------- Public API ----------

def build_seedance_prompt(
    scene: "SceneState",
    approved_image: Optional["ImageCandidate"] = None,
    preset_name: Optional[str] = None,
    duration_hint: int = 8,
) -> str:
    """Build a structured Seedance 2.0 motion prompt.

    Args:
        scene: SceneState with motion_prompt, scene_type, visual_requirements.
        approved_image: the ImageCandidate that will be passed as `image` to
            Seedance. Used to derive style coherence hints.
        preset_name: override preset. If None, derives from scene.
        duration_hint: intended duration in seconds (5 or 8). Used to choose
            movement complexity — shorter clips get simpler instructions.

    Returns:
        Single string motion prompt ≤ SEEDANCE_PROMPT_MAX_CHARS.
    """
    # 1. Resolve preset
    reqs = scene.visual_requirements or {}
    resolved_preset_name = preset_name or reqs.get("realism_level")
    preset = (
        get_preset(resolved_preset_name)
        if resolved_preset_name
        else preset_for_scene_type(scene.scene_type, reqs.get("realism_level"))
    )

    # 2. Extract ONE camera movement from existing motion_prompt
    camera_movement = _extract_primary_camera_movement(
        scene.motion_prompt or "", preset.seedance_camera_movement
    )

    # 3. Extract ONE subject action
    subject_action = _extract_primary_subject_action(
        scene.motion_prompt or "", scene.scene_type
    )

    # 4. Environment motion
    env_motion = _PRESET_ENV_MOTION.get(preset.name, "subtle ambient activity in background")
    if duration_hint <= 5:
        # Short clips: skip env motion to keep instructions minimal
        env_motion = ""

    # 5. Assemble
    parts = [camera_movement, subject_action]
    if env_motion:
        parts.append(env_motion)
    parts.append(preset.seedance_pacing)
    parts.append(preset.seedance_style)

    prompt = ", ".join(p.strip().rstrip(",") for p in parts if p.strip())
    prompt = re.sub(r"\s+", " ", prompt).strip()

    # 6. Validate — remove prohibited phrases
    prompt = _strip_prohibited_motion(prompt)

    return prompt[:SEEDANCE_PROMPT_MAX_CHARS]


def recommend_duration(scene: "SceneState", preset_name: Optional[str] = None) -> int:
    """Return recommended clip duration in seconds for Seedance 2.0.

    Rules:
    - anchor_open / anchor_close: 8s (talking head with gesture)
    - aerial / drone presets: 8s (aerial glide)
    - static establishing shot: 5s
    - all others: use scene.duration_secs_configured, capped at 8s
    """
    if scene.is_anchor_scene:
        return 8
    reqs = scene.visual_requirements or {}
    p_name = preset_name or reqs.get("realism_level", "news_realistic")
    if p_name == "aerial_drone":
        return 8
    configured = getattr(scene, "duration_secs_configured", 8)
    return min(int(configured), 8)


# ---------- Internal helpers ----------

def _extract_primary_camera_movement(motion_prompt: str, fallback: str) -> str:
    """Extract the first recognizable camera movement from a raw motion_prompt.

    The ScriptWriter may produce "slow pan across X, then zoom into Y, then..."
    We want only the first movement clause.
    """
    if not motion_prompt.strip():
        return fallback

    # Split on comma or 'and' to get the first clause
    first_clause = re.split(r",\s*|\band\b", motion_prompt, maxsplit=1)[0].strip().lower()

    # Check if first clause matches or starts with any allowed movement
    for allowed in ALLOWED_CAMERA_MOVEMENTS:
        if first_clause.startswith(allowed.lower()):
            return first_clause  # return original case fragment from prompt

    # If no allowed movement detected, use preset fallback
    return fallback


def _extract_primary_subject_action(motion_prompt: str, scene_type: str) -> str:
    """Extract or construct a single subject action from motion_prompt.

    The ScriptWriter often packs multiple actions: "anchor tilts head,
    raises hand, squints, leans back". We take only the FIRST action
    and enforce it describes a single motion.
    """
    if not motion_prompt.strip():
        return _default_subject_action(scene_type)

    # Split on comma to get clauses
    clauses = [c.strip() for c in motion_prompt.split(",") if c.strip()]

    # Skip camera-type clauses (already handled above)
    camera_keywords = {"pan", "push", "pull", "dolly", "tilt", "drone", "zoom",
                       "handheld", "lock-off", "camera", "shot", "sway"}
    subject_clauses = [
        c for c in clauses
        if not any(kw in c.lower() for kw in camera_keywords)
    ]

    if not subject_clauses:
        return _default_subject_action(scene_type)

    # Take the first non-camera clause as the subject action
    action = subject_clauses[0]

    # Strip any prohibited motion from this action too
    action = _strip_prohibited_motion(action)
    return action if action else _default_subject_action(scene_type)


def _default_subject_action(scene_type: str) -> str:
    """Return a safe default subject action for each scene type."""
    defaults = {
        "anchor_open":  "anchor speaks directly to camera with natural hand gesture",
        "anchor_close": "anchor speaks directly to camera with slight forward lean",
        "event":        "subject moves naturally through the scene",
        "broll":        "scene elements shift naturally with ambient motion",
    }
    return defaults.get(scene_type, "subject moves naturally through the scene")


def _strip_prohibited_motion(prompt: str) -> str:
    """Remove prohibited motion phrases from prompt (case-insensitive)."""
    result = prompt
    for phrase in PROHIBITED_MOTION_PHRASES:
        pattern = re.compile(r"\b" + re.escape(phrase) + r"\b", re.IGNORECASE)
        result = pattern.sub("", result)
    # Clean up double commas and whitespace
    result = re.sub(r",\s*,", ",", result)
    result = re.sub(r"\s+", " ", result).strip().strip(",").strip()
    return result
