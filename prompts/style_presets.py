"""Visual style presets for FLUX.2 Pro and Seedance 2.0.

Each preset controls camera, lighting, style and motion defaults for a
specific journalistic context (street reportage, aerial, newsroom, etc.).

Add a new preset by creating a VisualPreset entry in STYLE_PRESETS.
All fields are required — no optional fields to prevent silent omissions.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class VisualPreset:
    """Immutable specification of visual style for one journalism context."""

    name: str
    description: str                  # shown in UI preset selector

    # ── FLUX.2 Pro fields ──────────────────────────────────────────────────
    flux_shot_type: str               # first token in prompt: "medium shot", "wide shot", etc.
    flux_camera: str                  # "35mm lens, handheld documentary"
    flux_lighting: str                # "overcast diffused tropical daylight"
    flux_style: str                   # "photorealistic editorial documentary"
    flux_technical: str               # "shallow depth of field, natural color grade"

    # ── Seedance 2.0 fields ────────────────────────────────────────────────
    seedance_camera_movement: str     # ONE movement: "slow push in"
    seedance_pacing: str              # "documentary pace" | "slow" | "formal measured pace"
    seedance_env_motion: str          # subtle background life: "distant traffic at rear"
    seedance_style: str               # must echo flux_style for visual coherence

    # ── Context hints ──────────────────────────────────────────────────────
    typical_subjects: List[str]       # what scenes this preset fits well
    avoid_subjects: List[str]         # what this preset handles poorly


STYLE_PRESETS: Dict[str, VisualPreset] = {

    "news_realistic": VisualPreset(
        name="news_realistic",
        description="Reportaje TV estándar — b-roll noticiero, luz natural, cámara al hombro.",
        # FLUX
        flux_shot_type="medium shot",
        flux_camera="35mm lens, shoulder-mounted documentary camera",
        flux_lighting="overcast diffused tropical daylight, soft shadows",
        flux_style="photorealistic editorial documentary, broadcast news b-roll",
        flux_technical="shallow depth of field, natural Mexican color grade, no color grading filters",
        # Seedance
        seedance_camera_movement="slow push in",
        seedance_pacing="natural documentary pace",
        seedance_env_motion="distant street activity in background",
        seedance_style="documentary realism, broadcast news b-roll",
        # Hints
        typical_subjects=["street scenes", "interviews", "community events", "press conferences"],
        avoid_subjects=["aerial shots", "extreme close-ups", "studio backgrounds"],
    ),

    "cinematic_documentary": VisualPreset(
        name="cinematic_documentary",
        description="Documental cinemático — calidad de largometraje, luz golden hour, profundidad narrativa.",
        # FLUX
        flux_shot_type="medium wide shot",
        flux_camera="50mm lens, tripod with subtle drift",
        flux_lighting="natural golden hour light, warm side lighting",
        flux_style="cinematic documentary photography, DCI color grade",
        flux_technical="high dynamic range, very shallow depth of field, subtle film grain",
        # Seedance
        seedance_camera_movement="slow dolly forward",
        seedance_pacing="deliberate documentary pace",
        seedance_env_motion="gentle wind moving leaves or fabric",
        seedance_style="cinematic documentary, narrative filmmaking",
        # Hints
        typical_subjects=["community portraits", "environmental issues", "cultural events", "long-form stories"],
        avoid_subjects=["breaking news", "fast-moving events", "studio settings"],
    ),

    "aerial_drone": VisualPreset(
        name="aerial_drone",
        description="Toma aérea con dron — perspectiva cenital, geografía, operativos, infraestructura.",
        # FLUX
        flux_shot_type="aerial wide shot",
        flux_camera="wide angle 24mm equivalent, low-altitude drone",
        flux_lighting="harsh midday tropical sun or overcast flat light",
        flux_style="aerial photojournalism, satellite-like editorial clarity",
        flux_technical="deep depth of field, bird's eye view, no lens distortion",
        # Seedance
        seedance_camera_movement="low-altitude drone slow forward glide",
        seedance_pacing="slow gliding aerial pace",
        seedance_env_motion="distant vehicles moving on roads, ocean waves",
        seedance_style="aerial documentary realism",
        # Hints
        typical_subjects=["ports", "border areas", "disaster zones", "infrastructure", "protests"],
        avoid_subjects=["close-up interviews", "interior scenes", "newsroom"],
    ),

    "street_reportage": VisualPreset(
        name="street_reportage",
        description="Periodismo callejero — nivel de calle, reportero en la escena, handheld urgente.",
        # FLUX
        flux_shot_type="medium close-up",
        flux_camera="35mm lens, handheld shoulder camera, slight tilt",
        flux_lighting="mixed natural and urban ambient light, harsh midday shadows",
        flux_style="photorealistic street reportage, documentary photography",
        flux_technical="selective focus on foreground subject, natural color palette",
        # Seedance
        seedance_camera_movement="handheld documentary sway",
        seedance_pacing="natural walking documentary pace",
        seedance_env_motion="pedestrians passing in background, urban sounds implied",
        seedance_style="street reportage realism, handheld documentary",
        # Hints
        typical_subjects=["markets", "protests", "street interviews", "crime scenes", "urban events"],
        avoid_subjects=["aerial scenes", "controlled press environments", "studio"],
    ),

    "newsroom": VisualPreset(
        name="newsroom",
        description="Estudio de noticias o conferencia de prensa — control, orden, fondo limpio.",
        # FLUX
        flux_shot_type="medium shot",
        flux_camera="85mm telephoto lens, tripod, slight telephoto compression",
        flux_lighting="fluorescent studio lighting, controlled even exposure",
        flux_style="broadcast news photography, clean studio aesthetic",
        flux_technical="sharp focus, neutral color grade, controlled depth of field",
        # Seedance
        seedance_camera_movement="static lock-off with gentle drift",
        seedance_pacing="formal composed pace",
        seedance_env_motion="background screens or monitors with subtle activity",
        seedance_style="broadcast studio realism, news production",
        # Hints
        typical_subjects=["anchor interviews", "press conferences", "official statements", "panel discussions"],
        avoid_subjects=["outdoor events", "aerial shots", "street scenes"],
    ),

    "emergency_coverage": VisualPreset(
        name="emergency_coverage",
        description="Cobertura de emergencia — crisis, desastre, operativo, urgencia documental.",
        # FLUX
        flux_shot_type="wide shot",
        flux_camera="35mm lens, handheld urgent, slightly unsteady framing",
        flux_lighting="harsh emergency lighting, overcast or night-time blue cast",
        flux_style="breaking news photojournalism, crisis reportage",
        flux_technical="high contrast, desaturated color grade, sense of urgency",
        # Seedance
        seedance_camera_movement="slow handheld push in",
        seedance_pacing="urgent documentary pace",
        seedance_env_motion="emergency vehicles lights in distance, bystanders moving",
        seedance_style="breaking news documentary realism",
        # Hints
        typical_subjects=["disasters", "accidents", "police operations", "fires", "medical emergencies"],
        avoid_subjects=["calm community events", "studio interviews", "tourism"],
    ),

    "government_press": VisualPreset(
        name="government_press",
        description="Eventos oficiales — conferencias, actos de gobierno, inauguraciones.",
        # FLUX
        flux_shot_type="medium wide shot",
        flux_camera="70mm lens, tripod, slight telephoto compression",
        flux_lighting="indoor press room lighting, controlled warm-cool mix",
        flux_style="official press photography, formal editorial",
        flux_technical="muted color grade, crisp focus, institutional aesthetic",
        # Seedance
        seedance_camera_movement="slow pan left to right",
        seedance_pacing="formal measured pace",
        seedance_env_motion="press corps movement in foreground, subtle audience activity",
        seedance_style="official press photography realism",
        # Hints
        typical_subjects=["government officials", "ceremonies", "legislation", "official statements", "politics"],
        avoid_subjects=["street scenes", "disasters", "informal community events"],
    ),

    "tourism_environment": VisualPreset(
        name="tourism_environment",
        description="Naturaleza, medio ambiente, turismo — paisaje, biodiversidad, territorio.",
        # FLUX
        flux_shot_type="wide establishing shot",
        flux_camera="24mm wide angle lens, tripod or stabilized",
        flux_lighting="natural golden hour or lush overcast tropical daylight",
        flux_style="editorial nature photography, environmental journalism",
        flux_technical="high dynamic range, rich greens and blues, deep focus landscape",
        # Seedance
        seedance_camera_movement="slow pull back",
        seedance_pacing="slow contemplative pace",
        seedance_env_motion="tropical vegetation swaying, water surface movement",
        seedance_style="nature documentary realism, environmental photography",
        # Hints
        typical_subjects=["beaches", "jungle", "wildlife", "environmental damage", "conservation", "Quintana Roo"],
        avoid_subjects=["urban events", "press conferences", "studio"],
    ),
}


def get_preset(name: str) -> VisualPreset:
    """Return preset by name, falling back to news_realistic if not found."""
    return STYLE_PRESETS.get(name, STYLE_PRESETS["news_realistic"])


def preset_for_scene_type(scene_type: str, realism_level: Optional[str] = None) -> VisualPreset:
    """Choose the best preset given scene_type and optional realism_level hint."""
    if realism_level and realism_level in STYLE_PRESETS:
        return STYLE_PRESETS[realism_level]
    mapping = {
        "anchor_open":  "newsroom",
        "anchor_close": "newsroom",
        "event":        "news_realistic",
        "broll":        "news_realistic",
    }
    return STYLE_PRESETS.get(mapping.get(scene_type, "news_realistic"), STYLE_PRESETS["news_realistic"])
