"""ChannelConfig — schema Pydantic del YAML de canal.

Cada canal vive en channels/<channel_id>.yaml.
El pipeline lee este config en lugar de leer env-vars y settings hardcodeados.

Retrocompatible: si no hay canal activo, el pipeline usa los defaults
que coinciden con el comportamiento actual (qroo_noticias).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Literal, Optional

import yaml
from pydantic import BaseModel, Field, model_validator

CHANNELS_DIR = Path(__file__).resolve().parent.parent / "channels"

# ── Submodelos ──────────────────────────────────────────────────────────────

class NewsSource(BaseModel):
    type: Literal["rss", "gdelt", "reddit", "google_news"] = "rss"
    url: Optional[str] = None           # para type=rss
    query: Optional[str] = None         # para type=gdelt / google_news
    subreddit: Optional[str] = None     # para type=reddit
    source_country: str = "MX"
    label: str = ""                     # nombre legible para logs


class AnchorConfig(BaseModel):
    id: str = "compa_caribe"
    name: str = "El Compa Caribe"
    portrait_path: Optional[str] = None
    voice_provider: Literal["minimax", "elevenlabs", "cartesia", "xtts"] = "minimax"
    voice_id: str = "Calm_Woman"
    tts_model: str = "minimax_hd"
    closing_phrase: str = "Hasta la próxima."
    gender: Literal["male", "female"] = "male"


class BrandConfig(BaseModel):
    primary_color: str = "#1B4332"       # verde Voz del Pueblo
    secondary_color: str = "#FFFFFF"
    accent_color: str = "#E8250D"        # rojo ÚLTIMA HORA
    font: Optional[str] = None           # None = autodetect
    logo_path: str = "assets/logo.png"
    visual_style: Literal[
        "documentary", "caricature", "comic_book", "retro_noir", "loonytunes"
    ] = "caricature"
    bg_music_path: Optional[str] = None  # None = MusicGen generativo


class PipelineConfig(BaseModel):
    scenes: int = Field(default=6, ge=3, le=8)
    duration_target_s: int = Field(default=25, ge=15, le=90)
    narrative_mode: Literal[
        "anchor_camera", "voiceover_only", "hybrid_storytelling"
    ] = "anchor_camera"
    video_model: str = "seedance-1-pro"
    image_model: str = "flux-pro"
    pexels_first: bool = True            # intentar stock gratuito antes de Seedance
    min_score: int = Field(default=60, ge=0, le=100)
    keywords_boost: List[str] = Field(default_factory=list)


class FeaturesConfig(BaseModel):
    lip_sync: bool = False
    vertical: bool = True               # 9:16 por defecto (social-first)
    subtitles: bool = True
    music: bool = False
    political_filter: bool = True


class ExportConfig(BaseModel):
    lufs_target: int = -14
    true_peak_dbtp: float = -1.5
    formats: List[str] = Field(default_factory=lambda: ["mp4_1080p"])
    max_per_video_usd: float = 2.00
    virality_min_score: int = 65


# ── Config principal ─────────────────────────────────────────────────────────

class ChannelConfig(BaseModel):
    # Identidad
    channel_id: str
    display_name: str
    tagline: str = ""
    region: str = "Quintana Roo"
    niche: str = "noticias"
    language: str = "es-MX"

    # Template de calidad (determina defaults de las subsecciones)
    template: Literal[
        "nowthis_motion_graphics",
        "tv_regional",
        "creator_niche",
    ] = "tv_regional"

    # Subsecciones
    anchor: AnchorConfig = Field(default_factory=AnchorConfig)
    brand: BrandConfig = Field(default_factory=BrandConfig)
    news: Dict = Field(default_factory=dict)     # sources + keywords raw
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)
    features: FeaturesConfig = Field(default_factory=FeaturesConfig)
    export: ExportConfig = Field(default_factory=ExportConfig)

    # Fuentes de noticias (parseadas de news.sources)
    _sources: List[NewsSource] = []

    @model_validator(mode="after")
    def apply_template_defaults(self) -> "ChannelConfig":
        """Aplica defaults de template si no se especificaron explícitamente."""
        t = self.template
        if t == "nowthis_motion_graphics":
            if self.pipeline.narrative_mode == "anchor_camera":
                self.pipeline.narrative_mode = "voiceover_only"
            if self.pipeline.scenes == 6:
                pass  # 6 es correcto para NowThis
            self.features.lip_sync = False
            self.brand.visual_style = self.brand.visual_style  # respeta lo del YAML
        elif t == "creator_niche":
            if self.pipeline.scenes > 4:
                self.pipeline.scenes = 4
            self.pipeline.image_model = "flux-schnell"
        return self

    # ── Helpers de integración con código existente ───────────────────────

    def to_brand_style(self):
        """Crea un BrandStyle del pipeline existente desde este config."""
        from brand_style import BrandStyle, STYLE_VARIANTS
        variant = STYLE_VARIANTS.get(self.brand.visual_style)
        overrides = {}
        if self.features.vertical:
            return BrandStyle.vertical(
                style_name=self.brand.visual_style,
                style_variant=variant,
            )
        return BrandStyle(
            style_name=self.brand.visual_style,
            style_variant=variant,
        )

    def resolve_anchor(self):
        """Retorna el AnchorCharacter del pipeline existente para este canal."""
        from brand_style import ANCHORS, _anchor_by_id
        return _anchor_by_id(self.anchor.id)

    def get_news_sources(self) -> List[NewsSource]:
        """Parsea news.sources del YAML a lista de NewsSource."""
        raw = self.news.get("sources", [])
        return [NewsSource(**s) for s in raw]

    def get_rss_feeds(self) -> List[tuple]:
        """Retorna lista de (label, url) para feedparser — compatible con INTL_RSS_FEEDS."""
        feeds = []
        for s in self.get_news_sources():
            if s.type == "rss" and s.url:
                label = s.label or self.display_name
                feeds.append((label, s.url))
        return feeds

    def get_reddit_subs(self) -> List[str]:
        subs = []
        for s in self.get_news_sources():
            if s.type == "reddit" and s.subreddit:
                subs.append(s.subreddit)
        return subs

    def get_keywords_boost(self) -> List[str]:
        return (
            self.pipeline.keywords_boost
            or self.news.get("keywords_boost", [])
        )

    def to_pipeline_kwargs(self) -> dict:
        """Dict listo para pasar a run_video_pipeline / ReplicateConfig."""
        return {
            "narrative_mode": self.pipeline.narrative_mode,
            "video_model": self.pipeline.video_model,
            "vertical": self.features.vertical,
            "lip_sync": self.features.lip_sync,
            "visual_style": self.brand.visual_style,
            "scenes": self.pipeline.scenes,
            "duration_target_s": self.pipeline.duration_target_s,
            "lufs_target": self.export.lufs_target,
            "pexels_first": self.pipeline.pexels_first,
            "virality_min_score": self.export.virality_min_score,
        }

    @property
    def cost_budget_usd(self) -> float:
        return self.export.max_per_video_usd


# ── Loader ───────────────────────────────────────────────────────────────────

def load_channel(channel_id: str) -> ChannelConfig:
    """Carga channels/<channel_id>.yaml y retorna ChannelConfig validado."""
    path = CHANNELS_DIR / f"{channel_id}.yaml"
    if not path.exists():
        raise FileNotFoundError(
            f"Canal '{channel_id}' no encontrado en {CHANNELS_DIR}. "
            f"Canales disponibles: {list_channels()}"
        )
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return ChannelConfig(**raw)


def list_channels() -> List[str]:
    """Lista los channel_ids disponibles en channels/."""
    return sorted(p.stem for p in CHANNELS_DIR.glob("*.yaml"))


def load_channel_safe(channel_id: str) -> Optional[ChannelConfig]:
    """Como load_channel pero retorna None en lugar de lanzar excepción."""
    try:
        return load_channel(channel_id)
    except Exception:
        return None
