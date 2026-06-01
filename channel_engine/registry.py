"""ChannelRegistry — singleton que mantiene todos los canales cargados en memoria.

Uso:
    reg = get_registry()
    ch = reg.get("qroo_noticias")
    all_ids = reg.list()
    reg.reload()   # recarga todos los YAMLs del disco
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

from channel_engine.config import ChannelConfig, load_channel, list_channels

logger = logging.getLogger(__name__)

_registry: Optional["ChannelRegistry"] = None


class ChannelRegistry:
    """Cache en memoria de todos los canales disponibles."""

    def __init__(self) -> None:
        self._channels: Dict[str, ChannelConfig] = {}
        self._load_all()

    def _load_all(self) -> None:
        ids = list_channels()
        if not ids:
            logger.warning("ChannelRegistry: no se encontraron canales en channels/")
            return
        for cid in ids:
            try:
                self._channels[cid] = load_channel(cid)
                logger.debug(f"Canal cargado: {cid}")
            except Exception as e:
                logger.error(f"Error cargando canal '{cid}': {e}")
        logger.info(f"ChannelRegistry: {len(self._channels)} canales cargados — {list(self._channels)}")

    def get(self, channel_id: str) -> Optional[ChannelConfig]:
        return self._channels.get(channel_id)

    def get_or_default(self, channel_id: Optional[str] = None) -> ChannelConfig:
        """Retorna el canal solicitado, o el primero disponible, o config por defecto."""
        if channel_id and channel_id in self._channels:
            return self._channels[channel_id]
        if self._channels:
            first = next(iter(self._channels.values()))
            if channel_id:
                logger.warning(f"Canal '{channel_id}' no encontrado — usando '{first.channel_id}'")
            return first
        # Fallback absoluto: config por defecto (retrocompatible con pre-Channel Engine)
        logger.warning("Sin canales configurados — usando config por defecto")
        return _default_channel()

    def list(self) -> List[str]:
        return list(self._channels.keys())

    def reload(self) -> None:
        """Recarga todos los YAMLs desde disco (útil en dev o tras editar un canal)."""
        self._channels.clear()
        self._load_all()

    def add(self, config: ChannelConfig) -> None:
        """Registra un canal en memoria (sin escribir al disco)."""
        self._channels[config.channel_id] = config

    def __len__(self) -> int:
        return len(self._channels)

    def __repr__(self) -> str:
        return f"<ChannelRegistry channels={self.list()}>"


def get_registry() -> ChannelRegistry:
    """Singleton — retorna la instancia global del registry."""
    global _registry
    if _registry is None:
        _registry = ChannelRegistry()
    return _registry


def _default_channel() -> ChannelConfig:
    """Config por defecto que replica el comportamiento actual hardcodeado."""
    from channel_engine.config import (
        ChannelConfig, AnchorConfig, BrandConfig,
        PipelineConfig, FeaturesConfig, ExportConfig,
    )
    return ChannelConfig(
        channel_id="default",
        display_name="NewsViral PRO",
        tagline="Voz del Pueblo",
        region="Quintana Roo",
        niche="noticias",
        template="tv_regional",
        anchor=AnchorConfig(id="compa_caribe"),
        brand=BrandConfig(visual_style="caricature"),
        pipeline=PipelineConfig(narrative_mode="anchor_camera"),
        features=FeaturesConfig(vertical=True),
    )
