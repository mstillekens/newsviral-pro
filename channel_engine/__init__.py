"""Channel Engine — sistema multi-canal para NewsViral PRO.

Cada canal es un archivo YAML en channels/<channel_id>.yaml que define
nicho, región, voz, estilo visual, fuentes RSS y comportamiento del pipeline.

Uso rápido:
    from channel_engine import load_channel, get_registry

    ch = load_channel("qroo_noticias")
    brand = ch.to_brand_style()
    anchor = ch.resolve_anchor()
"""
from channel_engine.config import ChannelConfig, load_channel
from channel_engine.registry import ChannelRegistry, get_registry

__all__ = ["ChannelConfig", "load_channel", "ChannelRegistry", "get_registry"]
