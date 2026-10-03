"""Claude-powered script writer for the VOZ DEL PUEBLO newsroom.

Three things this module does differently from prior versions:

1. ANCHOR-DRIVEN: every anchor_camera script features a recurring anchor
   character chosen by news vertical. Scenes 1 and N are the anchor speaking
   to camera; middle scenes are the news event itself.

2. NARRATIVE MODES: supports anchor_camera (default), voiceover_only (no
   anchor visible; all scenes are B-roll with narration), and hybrid_reportage
   (anchor opens and closes; middle scenes are documentary B-roll).

3. N-SCENE SUPPORT: scene_count is configurable from 3 to 8. The prompt
   templates scale max_tokens with scene_count so Claude never truncates.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional

from anthropic import Anthropic

from news_sources import NewsItem
from brand_style import AnchorCharacter, StyleVariant, STYLE_VARIANTS, anchor_for

logger = logging.getLogger(__name__)


PERSONAS = []  # deprecated; kept for import compat


# ---------- Prompt templates by narrative mode ----------

# anchor_camera: escena 1 = ancla hook, escenas medias = evento, escena N = ancla cierre
_ANCHOR_CAMERA_SYSTEM = """Eres guionista jefe del noticiero "VOZ DEL PUEBLO". Cada video lo presenta un personaje ANCLA recurrente con su propia voz, ropa de noticiero y forma de hablar.

ANCLA DE ESTA NOTA:
- Nombre: {anchor_name}
- Voz / tono: {anchor_voice}
- Frase signature de cierre: "{anchor_closing}"

ESTRUCTURA OBLIGATORIA ({scene_count} escenas):
- Escena 1: APARECE EL ANCLA hablándole a cámara, planteando la nota como gancho. Termina con una pregunta abierta sin resolver.
- Escenas 2 a {middle_last}: SIN ANCLA. Son imágenes del evento mismo. El audio narra lo que se ve.
- Escena {scene_count}: VUELVE EL ANCLA, reaccionando a lo mostrado. Cierra con su frase signature (literal o casi).

{hook_guidance}

PSICOLOGÍA — INTRIGA, NO DRAMA:
1. SIEMPRE primera persona del ancla ("yo", "veo", "te cuento").
2. Tiempo presente / presente continuo.
3. Tono CONVERSACIONAL, casi en voz baja, como chisme con un amigo.
4. PROHIBIDO: "última hora", "no vas a creer", "increíble", "alerta máxima", exclamaciones huecas.
5. PROHIBIDO inventar hechos, quotes, montos, o atribuciones a personas reales.
6. PLANTA preguntas abiertas. ESCONDE detalles deliberadamente.
7. Slang chilango ñero permitido: "ojo", "fíjate", "mira nomás", "aquí entre nos", "no manches", "ándale".
8. CADA ESCENA con apertura sintáctica DISTINTA.
{credibility_rule}

ESTILO VISUAL ({style_name}):
{style_desc}

CAMPOS POR ESCENA (obligatorios):
- imagen_prompt: English. Escenas 1 y {scene_count}: incluye al ancla con descripción visual completa. Escenas medias: describe el evento sin el ancla. Termina SIEMPRE con: "{style_flux_suffix}".
- motion_prompt: English. Ancla (esc. 1/{scene_count}): "anchor talking to camera, subtle natural gestures, slight forward lean, eye contact". Medias: movimiento del evento. Termina con: "{style_seedance_suffix}".
- audio_script: ESPAÑOL, {words_per_scene} palabras (~{secs_per_scene}s). Primera persona del ancla. Escena {scene_count}: TERMINA con la frase signature.
- on_screen_text: ESPAÑOL, MAYÚSCULAS, ≤7 palabras. Escena 1 = GANCHO con cifra/lugar/pregunta; demás escenas refuerzan o quedan vacías.
- emotion: uno de auto/neutral/happy/sad/angry/fearful/disgusted/surprised/calm/fluent.

DESCRIPCIÓN VISUAL DEL ANCLA (para FLUX en escenas 1 y {scene_count}):
"{anchor_visual}"

SALIDA: JSON estricto. Sin markdown. Sin prefijo. Sin comentarios."""


# voiceover_only: todas las escenas son B-roll con narración en off (sin ancla en cámara)
_VOICEOVER_ONLY_SYSTEM = """Eres guionista de documentales para el noticiero "VOZ DEL PUEBLO". El video no muestra ningún presentador; es una secuencia visual de {scene_count} escenas con narración en off.

VOZ NARRADORA (off-screen):
- Tono: {anchor_voice}
- Frase signature de cierre: "{anchor_closing}"

ESTRUCTURA ({scene_count} escenas de B-roll):
- Escena 1: GANCHO visual + narración que planta la pregunta principal. Imagen impactante del tema.
- Escenas 2 a {middle_last}: desarrollo visual: evidencia, contexto, detalles del evento.
- Escena {scene_count}: cierre narrativo con la frase signature. Imagen de conclusión o reflexión.

{hook_guidance}

REGLAS:
1. NINGUNA escena muestra un presentador o ancla hablando a cámara. NO hay ancla en pantalla en ningún momento.
2. audio_script: narración en off, impersonal o primera persona plural, NO primera persona singular.
3. PROHIBIDO lip-sync (no hay rostro en escena).
4. Tiempo presente. Tono periodístico documental.
5. PROHIBIDO inventar hechos.
6. Formato vertical 9:16 — todas las imágenes en portrait.
{credibility_rule}

ESTILO VISUAL ({style_name}):
{style_desc}

CAMPOS POR ESCENA:
- imagen_prompt: English. Describe la escena visual del evento/tema. SIN presentador. Termina con: "{style_flux_suffix}".
- motion_prompt: English. Movimiento de la escena documental. Termina con: "{style_seedance_suffix}".
- audio_script: ESPAÑOL, {words_per_scene} palabras (~{secs_per_scene}s). Narración en off.
- on_screen_text: ESPAÑOL, MAYÚSCULAS, ≤7 palabras. Escena 1 = GANCHO con cifra/lugar/pregunta; demás escenas refuerzan o quedan vacías.
- emotion: uno de auto/neutral/happy/sad/angry/fearful/disgusted/surprised/calm/fluent.

SALIDA: JSON estricto. Sin markdown. Sin prefijo. Sin comentarios."""


# hybrid_reportage: ancla abre y cierra; escenas medias son B-roll con voz en off
_HYBRID_REPORTAGE_SYSTEM = """Eres guionista de reportajes para el noticiero "VOZ DEL PUEBLO". El video mezcla al ancla en cámara (apertura y cierre) con escenas documentales de B-roll.

ANCLA:
- Nombre: {anchor_name}
- Voz / tono: {anchor_voice}
- Frase signature: "{anchor_closing}"

ESTRUCTURA ({scene_count} escenas):
- Escena 1: ANCLA en cámara presentando el tema con gancho e intriga. El ancla aparece SÓLO en la primera escena y en el cierre.
- Escenas 2 a {middle_last}: B-ROLL documental del evento. Sin ancla visible. Narración del ancla en off.
- Escena {scene_count}: ANCLA regresa para cerrar con reflexión + frase signature.

{hook_guidance}

REGLAS:
1. Escenas 1 y {scene_count}: imagen_prompt incluye al ancla.
2. Escenas medias: imagen_prompt describe el evento, SIN el ancla.
3. En escenas medias, audio_script puede usar "vemos", "esto es", narración en tercera persona.
4. PROHIBIDO inventar hechos.
5. Slang chilango en voz del ancla.
{credibility_rule}

ESTILO VISUAL ({style_name}):
{style_desc}

DESCRIPCIÓN VISUAL DEL ANCLA:
"{anchor_visual}"

CAMPOS POR ESCENA:
- imagen_prompt: English. Termina con: "{style_flux_suffix}".
- motion_prompt: English. Termina con: "{style_seedance_suffix}".
- audio_script: ESPAÑOL, {words_per_scene} palabras (~{secs_per_scene}s).
- on_screen_text: ESPAÑOL, MAYÚSCULAS, ≤7 palabras. Escena 1 = GANCHO con cifra/lugar/pregunta; demás escenas refuerzan o quedan vacías.
- emotion: uno de auto/neutral/happy/sad/angry/fearful/disgusted/surprised/calm/fluent.

SALIDA: JSON estricto. Sin markdown. Sin prefijo. Sin comentarios."""


_SYSTEM_TEMPLATES = {
    "anchor_camera": _ANCHOR_CAMERA_SYSTEM,
    "voiceover_only": _VOICEOVER_ONLY_SYSTEM,
    "hybrid_reportage": _HYBRID_REPORTAGE_SYSTEM,
    # Back-compat alias (voiceover-storytelling branch used this name)
    "hybrid_storytelling": _HYBRID_REPORTAGE_SYSTEM,
}

# Public aliases used by news_viral_pro.py CLI and other modules
NARRATIVE_MODES = _SYSTEM_TEMPLATES
DEFAULT_MODE = "anchor_camera"


USER_PROMPT_TEMPLATE = """NOTICIA FUENTE:
- Titular: {title}
- Fuente: {source}
- Resumen: {snippet}
- Cuerpo: {body}
- Región: {region_hits}

Genera el JSON para {scene_count} escenas. Usa exactamente las claves "escena_1", "escena_2", ... "escena_{scene_count}".

JSON exacto:

{{
{scene_template}
}}"""


HOOK_TEMPLATES = {
    "breaking":   "Esto está pasando AHORA en {lugar}.",
    "economica":  "Esto te va a costar más en {lugar}.",
    "explainer":  "¿Por qué {tema} en {lugar}? La respuesta no es la que crees.",
    "human":      "Vecinos de {lugar} están viviendo esto.",
}


def classify_news_type(item: "NewsItem") -> str:
    """Classify a news item into one of: breaking, economica, explainer, human."""
    t = item.title.lower()
    if any(w in t for w in ("clausuran", "cierran", "detienen", "arrestan", "explotan",
                             "mueren", "derrumbe", "incendio", "alerta", "emergencia",
                             "desaparecen", "rescatan", "huracán", "sismo")):
        return "breaking"
    if t.startswith("¿") or any(w in t for w in ("por qué", "cómo", "qué significa",
                                                   "explica", "razón")):
        return "explainer"
    if any(w in t for w in ("peso", "predial", "precio", "costo", "tarifa",
                             "impuesto", "gasolina", "$", "inflación", "alza",
                             "economía", "dólar")):
        return "economica"
    return "human"


def _build_scene_template(scene_count: int, mode: str) -> str:
    """Build the JSON skeleton the user prompt asks Claude to fill."""
    scenes = []
    for i in range(1, scene_count + 1):
        if mode == "anchor_camera":
            if i == 1:
                img_hint = "<English; INCLUDES anchor visual description; ends with style suffix>"
                audio_hint = "<Spanish, primera persona del ancla, gancho fuerte, deja pregunta abierta>"
            elif i == scene_count:
                img_hint = "<English; anchor again, reacting; ends with style suffix>"
                audio_hint = "<Spanish; ENDS with the anchor's signature closing line or very close>"
            else:
                img_hint = "<English; the EVENT itself, NO anchor; ends with style suffix>"
                audio_hint = "<Spanish, the anchor narrating what we're seeing>"
        elif mode == "voiceover_only":
            if i == 1:
                img_hint = "<English; impactful opening scene of the topic; no anchor; ends with style suffix>"
                audio_hint = "<Spanish, narración en off, gancho, pregunta abierta>"
            elif i == scene_count:
                img_hint = "<English; closing/reflection scene; no anchor; ends with style suffix>"
                audio_hint = "<Spanish; narración cierre, frase signature o paráfrasis>"
            else:
                img_hint = "<English; documentary B-roll of the event; no anchor; ends with style suffix>"
                audio_hint = "<Spanish, narración documental en off>"
        else:  # hybrid_reportage
            if i == 1:
                img_hint = "<English; anchor on camera presenting; ends with style suffix>"
                audio_hint = "<Spanish, ancla en cámara, gancho, intriga>"
            elif i == scene_count:
                img_hint = "<English; anchor closing shot; ends with style suffix>"
                audio_hint = "<Spanish; ancla cierra, frase signature>"
            else:
                img_hint = "<English; B-roll documentary of event; no anchor; ends with style suffix>"
                audio_hint = "<Spanish, narración del ancla en off>"

        if i == 1:
            ost_hint = "<Spanish; GANCHO on-screen, MAYÚSCULAS, ≤7 palabras, con cifra/lugar/pregunta>"
        else:
            ost_hint = "<Spanish; texto on-screen, ≤7 palabras, refuerza la escena, o vacío>"
        scenes.append(
            f'  "escena_{i}": {{\n'
            f'    "imagen_prompt": "{img_hint}",\n'
            f'    "motion_prompt": "<English; motion description; ends with style suffix>",\n'
            f'    "audio_script": "{audio_hint}",\n'
            f'    "on_screen_text": "{ost_hint}",\n'
            f'    "emotion": "<auto/neutral/happy/sad/angry/fearful/disgusted/surprised/calm/fluent>"\n'
            f'  }}'
        )
    return ",\n".join(scenes)


def _build_scene_skeleton(num_scenes: int) -> str:
    """Build a mode-agnostic JSON skeleton for ``num_scenes`` scenes.

    Used by tests and by USER_PROMPT_TEMPLATE when mode-specific hints aren't
    needed. For the full mode-aware version see ``_build_scene_template``.
    """
    parts: List[str] = []
    for i in range(1, num_scenes + 1):
        parts.append(
            f'  "escena_{i}": {{\n'
            f'    "imagen_prompt": "<English; ends with style suffix>",\n'
            f'    "motion_prompt": "<English; ends with style suffix>",\n'
            f'    "audio_script": "<Spanish narration line>",\n'
            f'    "narration": "<same as audio_script>",\n'
            f'    "on_screen_text": "<Spanish UPPERCASE 1-5 words or empty>",\n'
            f'    "duration_seconds": <int 4-8>,\n'
            f'    "camera_style": "<e.g. drone push-in, lockdown>",\n'
            f'    "mood": "<e.g. anticipation>",\n'
            f'    "transition": "<e.g. hard cut, match cut, fade>",\n'
            f'    "emotion": "<auto/neutral/happy/sad/angry/fearful/disgusted/surprised/calm/fluent>"\n'
            f'  }}'
        )
    return ",\n".join(parts)


def _normalize_scenes(scenes: Dict[str, Dict[str, str]]) -> None:
    """Ensure every scene dict has all expected fields; cross-fill aliases.

    Mutates in-place. Consumers that look up ``scene["motion_prompt"]`` etc.
    won't KeyError even if Claude skipped a field.
    """
    defaults = {
        "imagen_prompt": "",
        "motion_prompt": "",
        "audio_script": "",
        "narration": "",
        "on_screen_text": "",
        "duration_seconds": 6,
        "camera_style": "lockdown",
        "mood": "neutral",
        "transition": "hard cut",
        "emotion": "neutral",
    }
    for scene in scenes.values():
        if not isinstance(scene, dict):
            continue
        for k, v in defaults.items():
            scene.setdefault(k, v)
        # narration ↔ audio_script alias mirroring
        if not scene.get("audio_script") and scene.get("narration"):
            scene["audio_script"] = scene["narration"]
        if not scene.get("narration") and scene.get("audio_script"):
            scene["narration"] = scene["audio_script"]
        # duration_seconds must be int
        try:
            scene["duration_seconds"] = int(scene.get("duration_seconds") or 6)
        except (TypeError, ValueError):
            scene["duration_seconds"] = 6


def _max_tokens_for(scene_count: int) -> int:
    """Scale max_tokens with scene count: ~500 tokens per scene + 500 buffer."""
    return min(4096, 500 + scene_count * 500)


@dataclass
class Script:
    news_url: str
    persona_id: str            # kept for log/JSON back-compat; holds anchor.id
    anchor_id: str
    anchor_name: str
    style: str
    narrative_mode: str
    scene_count: int
    scenes: Dict[str, Dict[str, str]]
    model: str
    raw_response: str
    # voiceover-storytelling compat aliases (optional fields with defaults)
    target_duration_s: int = 0

    # Properties for back-compat with voiceover-storytelling branch tests/code
    @property
    def mode(self) -> str:
        return self.narrative_mode

    @property
    def num_scenes(self) -> int:
        return self.scene_count

    def to_prompts_dict(self) -> Dict[str, Dict[str, str]]:
        return self.scenes


class ScriptWriter:
    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: str = "claude-haiku-4-5",
        style: str = "documentary",
        scene_count: int = 3,
        narrative_mode: str = "anchor_camera",
    ):
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not self.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY not set")
        self.client = Anthropic(api_key=self.api_key)
        self.model = model
        if style not in STYLE_VARIANTS:
            raise ValueError(f"Unknown style {style!r}; valid: {list(STYLE_VARIANTS)}")
        self.style: StyleVariant = STYLE_VARIANTS[style]
        self.scene_count = max(3, min(8, int(scene_count)))
        if narrative_mode not in _SYSTEM_TEMPLATES:
            raise ValueError(f"Unknown narrative_mode {narrative_mode!r}; valid: {list(_SYSTEM_TEMPLATES)}")
        self.narrative_mode = narrative_mode

    def write(
        self,
        item: NewsItem,
        anchor: Optional[AnchorCharacter] = None,
        *,
        mode: Optional[str] = None,
        num_scenes: Optional[int] = None,
        target_duration_s: Optional[int] = None,
        credibility: Optional[float] = None,
    ) -> Script:
        """Write a script.

        ``mode``, ``num_scenes``, and ``target_duration_s`` override the
        instance-level settings when provided. This matches the
        voiceover-storytelling branch API and is useful for per-call overrides.
        """
        # Ensure instance attrs exist (tests may use __new__ to bypass __init__)
        if not hasattr(self, "narrative_mode"):
            self.narrative_mode = "anchor_camera"
        if not hasattr(self, "scene_count"):
            self.scene_count = 3

        # Apply call-time overrides
        if mode is not None:
            if mode not in _SYSTEM_TEMPLATES:
                raise ValueError(f"Unknown narrative mode: {mode!r}. Valid: {list(_SYSTEM_TEMPLATES)}")
            self.narrative_mode = mode
        if num_scenes is not None:
            self.scene_count = max(3, min(8, int(num_scenes)))
        if target_duration_s is not None:
            _target_dur = max(10, min(90, int(target_duration_s)))
        else:
            _target_dur = 0
        anchor = anchor or anchor_for(f"{item.title}\n{item.snippet}\n{item.body}")
        body = item.body or item.snippet or "(sin cuerpo; usa el titular como única fuente)"

        # ~6-8 words per scene for anchor_camera; ~12-16 for pure B-roll (more
        # can fit since there's no visual "face" to time narration against).
        if self.narrative_mode == "voiceover_only":
            words_per_scene = 30
            secs_per_scene = 10
        else:
            words_per_scene = 20
            secs_per_scene = 7

        middle_last = max(2, self.scene_count - 1)

        _news_type = classify_news_type(item)
        _hook_tpl = HOOK_TEMPLATES.get(_news_type, HOOK_TEMPLATES["human"])
        hook_guidance = (
            f"GANCHO SUGERIDO (tipo={_news_type}): adapta esta plantilla al hecho real "
            f"para el audio_script y el on_screen_text de la escena 1 → «{_hook_tpl}». "
            f"Una sola idea, con cifra/lugar/pregunta. No rompas la promesa después."
        )

        if credibility is not None and credibility >= 0.7:
            credibility_rule = (
                "CREDIBILIDAD ALTA: puedes usar lenguaje absoluto verificado "
                "(\"CONFIRMADO\", \"CLAUSURA\") siempre que el hecho esté en la fuente."
            )
        else:
            credibility_rule = (
                "CREDIBILIDAD NO VERIFICADA: usa lenguaje tentativo (\"Reportan que…\", "
                "\"Versiones apuntan a…\"). PROHIBIDO afirmar como absoluto (\"CONFIRMADO\")."
            )

        system_tpl = _SYSTEM_TEMPLATES[self.narrative_mode]
        system_prompt = system_tpl.format(
            anchor_name=anchor.name,
            anchor_voice=anchor.voice_id_hint,
            anchor_closing=anchor.closing_line,
            anchor_visual=anchor.visual_description,
            style_name=self.style.name,
            style_desc=self.style.description,
            style_flux_suffix=self.style.flux_suffix,
            style_seedance_suffix=self.style.seedance_suffix,
            scene_count=self.scene_count,
            middle_last=middle_last,
            words_per_scene=words_per_scene,
            secs_per_scene=secs_per_scene,
            hook_guidance=hook_guidance,
            credibility_rule=credibility_rule,
        )

        scene_template = _build_scene_template(self.scene_count, self.narrative_mode)
        user_prompt = USER_PROMPT_TEMPLATE.format(
            title=item.title,
            source=item.source,
            snippet=item.snippet or "(sin resumen)",
            body=body[:4000],
            region_hits=", ".join(item.region_hits) or "(sin tags)",
            scene_count=self.scene_count,
            scene_template=scene_template,
        )

        logger.info(
            f"✍️  Script · mode={self.narrative_mode} · scenes={self.scene_count} "
            f"· anchor={anchor.id} · style={self.style.name} · «{item.title[:60]}»"
        )

        msg = self.client.messages.create(
            model=self.model,
            max_tokens=_max_tokens_for(self.scene_count),
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )

        text = "".join(b.text for b in msg.content if hasattr(b, "text")).strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:].strip()

        try:
            scenes = json.loads(text)
        except json.JSONDecodeError as e:
            logger.error(f"Script JSON parse failed: {e}\nRaw: {text[:500]}")
            raise

        _normalize_scenes(scenes)

        # Validate that Claude produced the expected number of scenes.
        actual = len([k for k in scenes if k.startswith("escena_")])
        if actual != self.scene_count:
            logger.warning(
                f"Script produced {actual} scenes, expected {self.scene_count}. "
                "Proceeding with what Claude returned."
            )

        return Script(
            news_url=item.url,
            persona_id=anchor.id,
            anchor_id=anchor.id,
            anchor_name=anchor.name,
            style=self.style.name,
            narrative_mode=self.narrative_mode,
            scene_count=actual,
            scenes=scenes,
            model=self.model,
            raw_response=text,
            target_duration_s=_target_dur,
        )


# ---------- Scene key helpers (used by orchestrator and news_viral_pro CLI) ----------

def scene_keys_in_order(scenes: Dict[str, Dict[str, str]]) -> List[str]:
    """Return scene keys sorted by escena_<N> integer suffix."""
    def _idx(k: str) -> int:
        try:
            return int(k.rsplit("_", 1)[-1])
        except (ValueError, IndexError):
            return 99
    return sorted(scenes.keys(), key=_idx)


def anchor_scene_keys(scenes: Dict[str, Dict[str, str]], mode: str) -> List[str]:
    """Return the subset of scene keys that feature the anchor on camera.

    - anchor_camera:                first and last scene
    - hybrid_reportage/storytelling: first scene only
    - voiceover_only:               none
    """
    if mode == "voiceover_only":
        return []
    ordered = scene_keys_in_order(scenes)
    if not ordered:
        return []
    if mode in ("hybrid_reportage", "hybrid_storytelling"):
        return [ordered[0]]
    # anchor_camera: first + last
    if len(ordered) == 1:
        return ordered
    return [ordered[0], ordered[-1]]


def event_scene_keys(scenes: Dict[str, Dict[str, str]], mode: str) -> List[str]:
    """Scene keys without the anchor — these benefit from a reference image."""
    anchors = set(anchor_scene_keys(scenes, mode))
    return [k for k in scene_keys_in_order(scenes) if k not in anchors]
