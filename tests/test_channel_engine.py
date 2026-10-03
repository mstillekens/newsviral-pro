"""Tests del Channel Engine — config, registry, CLI."""
from __future__ import annotations

import pytest
from pathlib import Path

CHANNELS_DIR = Path(__file__).resolve().parent.parent / "channels"


# ── Config ───────────────────────────────────────────────────────────────────

def test_list_channels_returns_known_ids():
    from channel_engine.config import list_channels
    ids = list_channels()
    assert "qroo_noticias" in ids
    assert "deportes_mx" in ids
    assert "noticias_nacionales" in ids


def test_load_qroo_noticias():
    from channel_engine.config import load_channel
    ch = load_channel("qroo_noticias")
    assert ch.channel_id == "qroo_noticias"
    assert ch.niche == "noticias"
    assert ch.template == "tv_regional"
    assert ch.anchor.id == "compa_caribe"
    assert ch.brand.visual_style == "caricature"
    assert ch.features.vertical is True
    assert ch.pipeline.narrative_mode == "anchor_camera"


def test_load_deportes_mx():
    from channel_engine.config import load_channel
    ch = load_channel("deportes_mx")
    assert ch.channel_id == "deportes_mx"
    assert ch.niche == "deportes"
    assert ch.template == "nowthis_motion_graphics"
    assert ch.pipeline.narrative_mode == "voiceover_only"
    assert ch.features.lip_sync is False
    assert ch.features.music is True


def test_load_noticias_nacionales():
    from channel_engine.config import load_channel
    ch = load_channel("noticias_nacionales")
    assert ch.channel_id == "noticias_nacionales"
    assert ch.features.political_filter is True
    assert ch.pipeline.min_score == 65


def test_channel_not_found_raises():
    from channel_engine.config import load_channel
    with pytest.raises(FileNotFoundError):
        load_channel("canal_inexistente_xyz")


def test_load_channel_safe_returns_none():
    from channel_engine.config import load_channel_safe
    result = load_channel_safe("canal_inexistente_xyz")
    assert result is None


def test_get_rss_feeds():
    from channel_engine.config import load_channel
    ch = load_channel("qroo_noticias")
    feeds = ch.get_rss_feeds()
    assert isinstance(feeds, list)
    # Al menos SIPSE debe estar
    urls = [url for _, url in feeds]
    assert any("sipse" in url for url in urls)


def test_get_reddit_subs():
    from channel_engine.config import load_channel
    ch = load_channel("qroo_noticias")
    subs = ch.get_reddit_subs()
    assert "quintanaroo" in subs
    assert "cancun" in subs


def test_get_keywords_boost():
    from channel_engine.config import load_channel
    ch = load_channel("deportes_mx")
    kws = ch.get_keywords_boost()
    assert "liga mx" in kws


def test_to_pipeline_kwargs():
    from channel_engine.config import load_channel
    ch = load_channel("qroo_noticias")
    kwargs = ch.to_pipeline_kwargs()
    assert kwargs["narrative_mode"] == "anchor_camera"
    assert kwargs["vertical"] is True
    assert kwargs["visual_style"] == "caricature"
    assert "pexels_first" in kwargs


def test_cost_budget():
    from channel_engine.config import load_channel
    ch = load_channel("deportes_mx")
    assert ch.cost_budget_usd == 1.50


# ── Registry ─────────────────────────────────────────────────────────────────

def test_registry_loads_all_channels():
    from channel_engine.registry import ChannelRegistry
    reg = ChannelRegistry()
    assert len(reg) >= 3
    assert "qroo_noticias" in reg.list()


def test_registry_get():
    from channel_engine.registry import ChannelRegistry
    reg = ChannelRegistry()
    ch = reg.get("deportes_mx")
    assert ch is not None
    assert ch.channel_id == "deportes_mx"


def test_registry_get_missing_returns_none():
    from channel_engine.registry import ChannelRegistry
    reg = ChannelRegistry()
    assert reg.get("canal_fantasma") is None


def test_registry_get_or_default_returns_first_if_missing():
    from channel_engine.registry import ChannelRegistry
    reg = ChannelRegistry()
    ch = reg.get_or_default("canal_fantasma")
    assert ch is not None
    assert ch.channel_id in reg.list()


def test_singleton_get_registry():
    from channel_engine.registry import get_registry
    r1 = get_registry()
    r2 = get_registry()
    assert r1 is r2  # mismo objeto


def test_registry_reload():
    from channel_engine.registry import ChannelRegistry
    reg = ChannelRegistry()
    initial_count = len(reg)
    reg.reload()
    assert len(reg) == initial_count


# ── Template env ─────────────────────────────────────────────────────────────

def test_get_prompt_returns_none_when_no_template():
    """Sin templates personalizados debe retornar None silenciosamente."""
    from channel_engine.template_env import get_prompt_for
    result = get_prompt_for("canal_sin_templates", "script_hook", title="Test")
    assert result is None


# ── virality_min_score ────────────────────────────────────────────────────────

def test_export_has_virality_min_score_default():
    from channel_engine.config import ExportConfig
    assert ExportConfig().virality_min_score == 65
