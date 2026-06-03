"""VideoConfig — master configuration for one video generation job.

Centralizes every knob that controls the pipeline so that:
- server.py can snapshot job settings at dispatch time (already does this via
  _options dict; this replaces that ad-hoc dict with a typed, validated object).
- Validadores auto-fix contradictions silently (logged as WARNING) or block
  generation before any expensive API call is made.
- CLI / tests can construct the same config object without duplicating logic.

Usage:
    cfg = VideoConfig(narrative_mode="voiceover_only", vertical=True, scene_count=5)
    cfg = validate_and_fix(cfg)   # applies VALIDATION_RULES in order
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from model_router import VIDEO_MODELS, AUDIO_MODELS

logger = logging.getLogger(__name__)


@dataclass
class VideoConfig:
    # ---- Narrative ----
    narrative_mode: str = "anchor_camera"
    # anchor_camera     → ancla visible hablando a cámara en escenas 1 y N
    # voiceover_only    → sin ancla; todas las escenas son B-roll con narración off
    # hybrid_reportage  → ancla en escena 1 y N; B-roll con voz en off en el medio

    # ---- Visual style ----
    style: str = "caricature"
    # documentary | caricature | comic_book | retro_noir | loonytunes

    # ---- Platform / format ----
    platform: str = "tiktok"
    # tiktok | reels | shorts | youtube
    vertical: bool = True

    # ---- Scenes ----
    scene_count: int = 3            # 3-8 inclusive
    scene_duration_secs: int = 8    # Seedance clip duration per scene (secs)

    # ---- Audio ----
    voice_model: str = "minimax"    # minimax | xtts-v2 | elevenlabs
    voice_id: str = ""              # empty = use anchor default
    xtts_language: str = "es"       # BCP-47 language code for XTTS output
    xtts_cleanup_voice: bool = False  # denoise reference audio (for mic recordings)

    # ---- Video model ----
    video_model: str = "seedance-2-pro"
    # seedance-1-pro | seedance-2-pro | disabled (still images only)
    enable_video: bool = True

    # ---- Post-processing ----
    enable_lip_sync: bool = False
    generate_cover: bool = True     # generate static TikTok cover via FLUX

    # ---- Overlays / subtitles ----
    generate_subtitles: bool = True
    subtitle_style: str = "tiktok_bold"   # tiktok_bold | news_clean | cinematic | minimal | urgent
    show_source_label: bool = True
    source_label_text: str = ""           # "Fuente: X"; empty = skip
    cta_text: str = ""                    # call-to-action last scene; empty = skip
    render_overlays: bool = True          # burn overlays into final export

    # ---- Audio / Music (M13) ----
    background_music_enabled: bool = False
    music_style: str = "news"             # news | cinematic | urgent | emotional | neutral
    music_volume_db: float = -24.0        # background music level (dB)
    voice_volume_db: float = 0.0          # narration voice level (dB)
    ducking_enabled: bool = True          # lower music when voice is present
    ducking_reduction_db: float = -10.0   # extra db reduction when ducking
    target_loudness_lufs: float = -14.0   # EBU R128 target loudness
    true_peak_db: float = -1.5            # true peak ceiling

    # ---- Presets / approval (M14) ----
    require_manual_approval: bool = False   # if True, job moves to needs_review after done
    quality_preset: str = ""               # "high_quality" | "" (reserved for future checks)
    applied_preset: str = ""               # ID of the preset used, for auditability

    # ---- Virality gate ----
    virality_min_score: int = 65          # mínimo para band "borderline" → done; <65 → needs_review

    # ---- Internal (derived / set by validate_and_fix) ----
    _video_aspect_ratio: str = field(default="", init=False, repr=False)

    def __post_init__(self) -> None:
        self._sync_derived()

    def _sync_derived(self) -> None:
        self._video_aspect_ratio = "9:16" if self.vertical else "16:9"

    @property
    def video_aspect_ratio(self) -> str:
        return self._video_aspect_ratio

    def to_options_dict(self) -> Dict[str, Any]:
        """Serialize to the flat dict that server.py stores in state.json."""
        return {
            "style": self.style,
            "lipsync": self.enable_lip_sync,
            "vertical": self.vertical,
            "platform": self.platform,
            "narrative_mode": self.narrative_mode,
            "scene_count": self.scene_count,
            "scene_duration_secs": self.scene_duration_secs,
            "voice_model": self.voice_model,
            "voice_id": self.voice_id,
            "xtts_language": self.xtts_language,
            "xtts_cleanup_voice": self.xtts_cleanup_voice,
            "video_model": self.video_model,
            "enable_video": self.enable_video,
            "generate_cover": self.generate_cover,
            "generate_subtitles": self.generate_subtitles,
            "subtitle_style": self.subtitle_style,
            "show_source_label": self.show_source_label,
            "source_label_text": self.source_label_text,
            "cta_text": self.cta_text,
            "render_overlays": self.render_overlays,
            "background_music_enabled": self.background_music_enabled,
            "music_style": self.music_style,
            "music_volume_db": self.music_volume_db,
            "voice_volume_db": self.voice_volume_db,
            "ducking_enabled": self.ducking_enabled,
            "ducking_reduction_db": self.ducking_reduction_db,
            "target_loudness_lufs": self.target_loudness_lufs,
            "true_peak_db": self.true_peak_db,
            # M14
            "require_manual_approval": self.require_manual_approval,
            "quality_preset": self.quality_preset,
            "applied_preset": self.applied_preset,
        }

    @classmethod
    def from_options_dict(cls, opts: Dict[str, Any]) -> "VideoConfig":
        """Reconstruct from the dict stored in state.json._options."""
        return cls(
            narrative_mode=opts.get("narrative_mode", "anchor_camera"),
            style=opts.get("style", "caricature"),
            platform=opts.get("platform", "tiktok"),
            vertical=bool(opts.get("vertical", True)),
            scene_count=int(opts.get("scene_count", 3)),
            scene_duration_secs=int(opts.get("scene_duration_secs", 8)),
            voice_model=opts.get("voice_model", "minimax"),
            voice_id=opts.get("voice_id", ""),
            xtts_language=opts.get("xtts_language", "es"),
            xtts_cleanup_voice=bool(opts.get("xtts_cleanup_voice", False)),
            video_model=opts.get("video_model", "seedance-2-pro"),
            enable_video=bool(opts.get("enable_video", True)),
            enable_lip_sync=bool(opts.get("lipsync", False)),
            generate_cover=bool(opts.get("generate_cover", True)),
            generate_subtitles=bool(opts.get("generate_subtitles", True)),
            subtitle_style=opts.get("subtitle_style", "tiktok_bold"),
            show_source_label=bool(opts.get("show_source_label", True)),
            source_label_text=opts.get("source_label_text", ""),
            cta_text=opts.get("cta_text", ""),
            render_overlays=bool(opts.get("render_overlays", True)),
            background_music_enabled=bool(opts.get("background_music_enabled", False)),
            music_style=opts.get("music_style", "news"),
            music_volume_db=float(opts.get("music_volume_db", -24.0)),
            voice_volume_db=float(opts.get("voice_volume_db", 0.0)),
            ducking_enabled=bool(opts.get("ducking_enabled", True)),
            ducking_reduction_db=float(opts.get("ducking_reduction_db", -10.0)),
            target_loudness_lufs=float(opts.get("target_loudness_lufs", -14.0)),
            true_peak_db=float(opts.get("true_peak_db", -1.5)),
            require_manual_approval=bool(opts.get("require_manual_approval", False)),
            quality_preset=opts.get("quality_preset", ""),
            applied_preset=opts.get("applied_preset", ""),
            virality_min_score=int(opts.get("virality_min_score", 65)),
        )


# ---------- Validation rules ----------

@dataclass
class ValidationResult:
    rule: str
    fired: bool
    action: str       # "auto_fix" | "block"
    message: str


def _rule(
    rule_id: str,
    condition: Callable[[VideoConfig], bool],
    action: str,
    message: str,
    fix: Optional[Callable[[VideoConfig], None]] = None,
) -> Callable[[VideoConfig], ValidationResult]:
    def _check(cfg: VideoConfig) -> ValidationResult:
        if condition(cfg):
            if action == "auto_fix" and fix:
                fix(cfg)
                cfg._sync_derived()
            return ValidationResult(rule=rule_id, fired=True, action=action, message=message)
        return ValidationResult(rule=rule_id, fired=False, action=action, message="")
    return _check


VALIDATION_RULES: List[Callable[[VideoConfig], ValidationResult]] = [
    # voiceover_only cannot use lip-sync (there's no face to sync)
    _rule(
        "voiceover_only_no_lipsync",
        lambda c: c.narrative_mode == "voiceover_only" and c.enable_lip_sync,
        "auto_fix",
        "voiceover_only no puede usar lip-sync. Desactivado automáticamente.",
        lambda c: setattr(c, "enable_lip_sync", False),
    ),
    # TikTok / Reels / Shorts require vertical canvas
    _rule(
        "short_form_requires_vertical",
        lambda c: c.platform in ("tiktok", "reels", "shorts") and not c.vertical,
        "auto_fix",
        "TikTok/Reels/Shorts requieren vertical=True. Corregido automáticamente.",
        lambda c: setattr(c, "vertical", True),
    ),
    # YouTube defaults to horizontal
    _rule(
        "youtube_recommends_horizontal",
        lambda c: c.platform == "youtube" and c.vertical,
        "auto_fix",
        "YouTube: cambiando a horizontal (16:9). Pasa vertical=True explícitamente para override.",
        lambda c: setattr(c, "vertical", False),
    ),
    # scene_count must be 3-8
    _rule(
        "scene_count_range",
        lambda c: not (3 <= c.scene_count <= 8),
        "block",
        "scene_count debe estar entre 3 y 8.",
    ),
    # ElevenLabs is registered but not implemented — block before any API spend
    _rule(
        "elevenlabs_not_implemented",
        lambda c: c.voice_model == "elevenlabs",
        "block",
        "ElevenLabs está registrado pero todavía no está implementado en este pipeline. Usa minimax por ahora.",
    ),
    # voice_model validation (runs after elevenlabs block)
    _rule(
        "voice_model_known",
        lambda c: c.voice_model not in ("minimax", "gemini-tts", "elevenlabs"),
        "auto_fix",
        "voice_model desconocido; usando minimax.",
        lambda c: setattr(c, "voice_model", "minimax"),
    ),
    # narrative_mode validation
    _rule(
        "narrative_mode_known",
        lambda c: c.narrative_mode not in ("anchor_camera", "voiceover_only", "hybrid_reportage"),
        "auto_fix",
        "narrative_mode desconocido; usando anchor_camera.",
        lambda c: setattr(c, "narrative_mode", "anchor_camera"),
    ),
    # video_model validation
    _rule(
        "video_model_known",
        lambda c: c.video_model not in ("seedance-1-pro", "seedance-2-pro", "veo-3-lite", "disabled"),
        "auto_fix",
        "video_model desconocido; usando seedance-2-pro.",
        lambda c: setattr(c, "video_model", "seedance-2-pro"),
    ),
    # disabled video_model implies enable_video=False
    _rule(
        "disabled_model_implies_no_video",
        lambda c: c.video_model == "disabled" and c.enable_video,
        "auto_fix",
        "video_model=disabled implica enable_video=False. Corregido.",
        lambda c: setattr(c, "enable_video", False),
    ),
    # disabled video_model cannot use lip-sync
    _rule(
        "disabled_video_no_lipsync",
        lambda c: c.video_model == "disabled" and c.enable_lip_sync,
        "auto_fix",
        "video_model=disabled: lip-sync desactivado (no hay clips de video).",
        lambda c: setattr(c, "enable_lip_sync", False),
    ),
    # scene_duration_secs must be 3-15
    _rule(
        "scene_duration_range",
        lambda c: not (3 <= c.scene_duration_secs <= 15),
        "auto_fix",
        "scene_duration_secs fuera de rango (3-15). Usando 8s.",
        lambda c: setattr(c, "scene_duration_secs", 8),
    ),
    # total video length advisory
    _rule(
        "scene_count_duration_warning",
        lambda c: c.scene_count * c.scene_duration_secs > 90,
        "warn",
        f"Video estimado >90s. Considera reducir scene_count o scene_duration_secs.",
    ),
    # scene_duration_secs must not exceed the model's max_duration_secs
    _rule(
        "scene_duration_exceeds_model_max",
        lambda c: (
            c.video_model in VIDEO_MODELS and
            c.scene_duration_secs > VIDEO_MODELS[c.video_model].max_duration_secs
        ),
        "auto_fix",
        "scene_duration_secs excede el máximo del modelo; ajustando al máximo.",
        lambda c: setattr(
            c, "scene_duration_secs",
            VIDEO_MODELS.get(c.video_model, VIDEO_MODELS["seedance-1-pro"]).max_duration_secs,
        ),
    ),
    # experimental models emit a warning so users know availability is not guaranteed
    _rule(
        "experimental_model_warning",
        lambda c: (
            c.video_model in VIDEO_MODELS and
            VIDEO_MODELS[c.video_model].experimental
        ),
        "warn",
        "El modelo de video seleccionado es experimental. Si falla, el pipeline usará seedance-1-pro automáticamente.",
    ),
]

# Style names are validated at ScriptWriter init, but we expose a helper
# so VideoConfig can be checked independently (e.g. in tests or the API).
_KNOWN_STYLES = {"documentary", "caricature", "comic_book", "retro_noir", "loonytunes"}


def validate_style(style: str) -> None:
    """Raise ValidationError if style is not in STYLE_VARIANTS."""
    if style not in _KNOWN_STYLES:
        raise ValidationError(
            f"[style_known] Estilo desconocido: {style!r}. "
            f"Válidos: {sorted(_KNOWN_STYLES)}"
        )


def truncate_cover_text(text: str, max_words: int = 6) -> str:
    """Truncate cover overlay text to at most max_words words."""
    words = (text or "").strip().split()
    if len(words) <= max_words:
        return text
    truncated = " ".join(words[:max_words])
    logger.warning(
        f"[cover_text_word_limit] Cover text truncado a {max_words} palabras: {truncated!r}"
    )
    return truncated


class ValidationError(ValueError):
    """Raised when a blocking validation rule fires."""
    pass


def validate_and_fix(cfg: VideoConfig) -> VideoConfig:
    """Apply all VALIDATION_RULES in order.

    - auto_fix rules mutate cfg in place and log a WARNING.
    - warn rules only log a WARNING, no mutation.
    - block rules raise ValidationError (caller should surface this to user).

    Returns the (possibly mutated) config.
    """
    for rule_fn in VALIDATION_RULES:
        result = rule_fn(cfg)
        if result.fired:
            if result.action == "block":
                raise ValidationError(f"[{result.rule}] {result.message}")
            # both "auto_fix" and "warn" emit a WARNING
            logger.warning(f"[video_config:{result.rule}] {result.message}")
    return cfg


def scene_duration_from_target(target_s: int, scene_count: int) -> int:
    """Deriva duración por escena de la duración objetivo, con clamps 3–15s."""
    if scene_count <= 0:
        return 8
    return max(3, min(15, round(target_s / scene_count)))
