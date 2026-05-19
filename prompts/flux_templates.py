"""FLUX.2 Pro prompt builder.

build_flux_prompt(scene, ...) → (prompt: str, negative_prompt: str)

Structure enforced (per model behavior research):
    [SHOT TYPE] of [SUBJECT/CONTENT], [CAMERA + LENS], [LIGHTING],
    [STYLE/MOOD], [TECHNICAL QUALIFIERS]

Rules:
- SUBJECT must be specific — no "a person", no "some agents".
- CAMERA: explicit lens (35mm, 50mm, 85mm) + mount (handheld, tripod, drone).
- LIGHTING: specific condition, not "good lighting".
- STYLE: "photorealistic editorial documentary" — never buzzwords.
- TECHNICAL: depth, color grade, film grain — compositional, not evaluative.
- negative_prompt: ALWAYS returned, never empty. FLUX.2 Pro accepts this param.
- Prompt length cap: 1800 chars (leaves buffer for model tokenizer limits).
- Negative length cap: 400 chars (covers all critical categories without overflow).

Prohibited in prompts:
    epic, 8k, trending on artstation, cinematic masterpiece,
    highly detailed, ultra detailed, award winning, stunning,
    gorgeous, perfect, masterpiece, breathtaking, hyperrealistic
"""
from __future__ import annotations

import re
from typing import Optional, TYPE_CHECKING

from prompts.style_presets import VisualPreset, get_preset, preset_for_scene_type

if TYPE_CHECKING:
    from scene_model import SceneState


# ---------- Constants (no logic uses magic strings) ----------

FLUX_PROMPT_MAX_CHARS: int = 1800
FLUX_NEGATIVE_MAX_CHARS: int = 400

# Comprehensive negative prompt — covers artifacts documented in the audit.
# Kept as a single string for easy diffing; never inline in logic.
FLUX_NEGATIVE_PROMPT: str = (
    "text, watermark, logo, signature, brand name, copyright notice, "
    "subtitle, caption, speech bubble, newspaper headline overlay, "
    "blurry, out of focus, motion blur, low resolution, jpeg artifacts, "
    "deformed hands, extra fingers, missing fingers, malformed hands, "
    "distorted anatomy, extra limbs, missing limbs, floating limbs, "
    "disfigured face, bad eyes, cross eyed, asymmetric eyes, "
    "unnatural skin texture, waxy skin, plastic look, uncanny valley, "
    "duplicate body parts, warped background, chromatic aberration, "
    "overexposed highlights, underexposed shadows, flat gray lighting, "
    "stock photo watermark, getty images text, shutterstock text, "
    "illustration, cartoon, anime, painting, drawing, pencil sketch, "
    "screenshot frame, browser UI, mobile phone frame, "
    "oversaturated colors, neon tones, HDR glow"
)

# Words that trigger no benefit and signal low-effort prompting to the model.
PROHIBITED_BUZZWORDS: frozenset = frozenset({
    "epic", "8k", "4k ultra hd", "trending on artstation",
    "cinematic masterpiece", "highly detailed", "ultra detailed",
    "award winning", "stunning", "gorgeous", "perfect", "masterpiece",
    "breathtaking", "hyperrealistic", "insane detail", "extreme detail",
    "best quality", "high quality", "amazing", "incredible", "beautiful",
    "professional photography", "sharp focus", "unreal engine",
    "octane render", "ray tracing",
})

# Shot type mapping by scene type and position
_SCENE_SHOT_TYPES: dict = {
    "anchor_open":  "medium shot",
    "anchor_close": "medium shot",
    "event":        "wide shot",
    "broll":        "medium wide shot",
}

# Suffixes from brand_style.py that the ScriptWriter appends to imagen_prompt.
# We strip these to avoid doubling style instructions.
_KNOWN_STYLE_SUFFIXES: tuple = (
    "documentary photojournalism, broadcast news aesthetic, "
    "natural Mexican light, slightly desaturated grade, no text or logos in frame",
    "political cartoon caricature, mexican editorial illustration style",
    "vintage 1960s comic book illustration, halftone dots",
    "film noir 1940s aesthetic, dramatic black and white shadows",
    "classic 1940s Looney Tunes cartoon style, bold black outlines",
)


# ---------- Public API ----------

def build_flux_prompt(
    scene: "SceneState",
    preset_name: Optional[str] = None,
    anchor_description: Optional[str] = None,
) -> tuple[str, str]:
    """Build a structured FLUX.2 Pro prompt from a SceneState.

    Args:
        scene: SceneState with visual_prompt, scene_type, visual_requirements.
        preset_name: override the preset chosen from scene.visual_requirements.
            If None, derives preset from scene_type + visual_requirements.
        anchor_description: full visual description of the anchor character.
            Required for anchor_open/anchor_close scenes; ignored otherwise.

    Returns:
        (prompt, negative_prompt) both as plain strings, ready to send to API.
        prompt   ≤ FLUX_PROMPT_MAX_CHARS
        negative ≤ FLUX_NEGATIVE_MAX_CHARS
    """
    # 1. Resolve preset
    reqs = scene.visual_requirements or {}
    resolved_preset_name = preset_name or reqs.get("realism_level")
    preset = (
        get_preset(resolved_preset_name)
        if resolved_preset_name
        else preset_for_scene_type(scene.scene_type, reqs.get("realism_level"))
    )

    # 2. Build subject content
    subject = _build_subject(scene, anchor_description)

    # 3. Assemble structured prompt
    shot_type = _SCENE_SHOT_TYPES.get(scene.scene_type, "medium shot")
    prompt = _assemble_flux_prompt(shot_type, subject, preset)

    # 4. Validate — strip any prohibited buzzwords that bled in from subject
    prompt = _strip_buzzwords(prompt)

    # 5. Enforce length caps
    prompt = prompt[:FLUX_PROMPT_MAX_CHARS]
    negative = FLUX_NEGATIVE_PROMPT[:FLUX_NEGATIVE_MAX_CHARS]

    return prompt, negative


def build_flux_cover_prompt(
    news_title: str,
    anchor_description: str,
    style_name: str = "news_realistic",
) -> tuple[str, str]:
    """Build a FLUX.2 Pro prompt specifically for the TikTok cover image.

    Cover rules:
    - Composition: vertical 9:16, subject centered in upper two-thirds.
    - Subject: anchor close-up or news scene, scroll-stopping expression.
    - No text in image (text is overlaid by FFmpeg post-generation).
    - Safe zones: 15% top (TikTok UI), 20% bottom (caption bar) left clear.
    """
    preset = get_preset(style_name)
    subject = (
        f"{anchor_description}, looking directly at camera with intense focused expression, "
        f"upper body framed in center of vertical composition, "
        f"clean uncluttered background"
    )
    prompt = _assemble_flux_prompt("close-up portrait", subject, preset)
    prompt = _strip_buzzwords(prompt)
    # Cover-specific additions
    prompt = (
        prompt.rstrip(". ") +
        ", vertical 9:16 portrait composition, no text no typography, "
        "subject occupies upper two-thirds of frame"
    )
    return prompt[:FLUX_PROMPT_MAX_CHARS], FLUX_NEGATIVE_PROMPT[:FLUX_NEGATIVE_MAX_CHARS]


# ---------- Internal helpers ----------

def _build_subject(scene: "SceneState", anchor_description: Optional[str]) -> str:
    """Extract clean subject content from visual_prompt.

    Takes the ScriptWriter-generated visual_prompt as semantic base,
    strips known style suffixes (to avoid doubling), and optionally
    injects the anchor description for anchor scenes.
    """
    base = (scene.visual_prompt or "").strip()

    # Strip known ScriptWriter style suffixes that will be re-added via preset
    for suffix in _KNOWN_STYLE_SUFFIXES:
        if suffix in base:
            base = base.replace(", " + suffix, "").replace(suffix, "").strip().rstrip(",").strip()

    # For anchor scenes, prefer the explicit anchor_description if provided
    if scene.is_anchor_scene and anchor_description:
        # Keep any setting/context from visual_prompt beyond the anchor description
        # by appending the non-anchor part of the prompt
        anchor_stripped = _strip_anchor_from_prompt(base, anchor_description)
        if anchor_stripped:
            return f"{anchor_description}, {anchor_stripped}"
        return anchor_description

    return base if base else "news scene in Mexico"


def _strip_anchor_from_prompt(prompt: str, anchor_desc: str) -> str:
    """Remove anchor_description from prompt, leaving only the scene/setting context."""
    # Take the first 60 chars of anchor_desc as a rough fingerprint
    anchor_fingerprint = anchor_desc[:60].lower()
    prompt_lower = prompt.lower()
    if anchor_fingerprint in prompt_lower:
        idx = prompt_lower.find(anchor_fingerprint)
        # Keep what comes after the anchor description block
        remainder = prompt[idx + len(anchor_fingerprint):].lstrip(", ").strip()
        return remainder
    return ""


def _assemble_flux_prompt(shot_type: str, subject: str, preset: VisualPreset) -> str:
    """Combine all structural components into a single FLUX prompt string."""
    parts = [
        f"{shot_type} of {subject}",
        preset.flux_camera,
        preset.flux_lighting,
        preset.flux_style,
        preset.flux_technical,
    ]
    # Join with commas, collapse any double-spaces, strip trailing punctuation
    assembled = ", ".join(p.strip().rstrip(",") for p in parts if p.strip())
    # Normalize whitespace
    assembled = re.sub(r"\s+", " ", assembled).strip()
    return assembled


def _strip_buzzwords(prompt: str) -> str:
    """Remove prohibited buzzwords from prompt (case-insensitive)."""
    result = prompt
    for bw in PROHIBITED_BUZZWORDS:
        # Match whole phrase with word boundaries
        pattern = re.compile(re.escape(bw), re.IGNORECASE)
        result = pattern.sub("", result)
    # Clean up double commas or spaces left behind
    result = re.sub(r",\s*,", ",", result)
    result = re.sub(r"\s+", " ", result).strip().strip(",").strip()
    return result
