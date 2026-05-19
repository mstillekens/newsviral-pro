"""Tests for news_clusterer — enrichment, clustering, intelligence."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from news_clusterer import (
    EnrichedScoredItem,
    compute_radar_stats,
    detect_category,
    detect_citizen_relevance,
    detect_urgency,
    detect_video_potential,
    enrich_scored_items,
    extract_key_terms,
    generate_score_reason,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_scored(title, snippet="", source="test_source", region_hits=None, score=0.5, url=None):
    """Build a mock ScoredItem with the minimal interface enrich_scored_items needs."""
    item = MagicMock()
    item.title = title
    item.snippet = snippet
    item.source = source
    item.region_hits = region_hits or []
    item.url = url or f"http://example.com/{hash(title)}"
    item.published_at = "2026-05-18T12:00:00"

    scored = MagicMock()
    scored.item = item
    scored.score = score
    scored.breakdown = {"freshness_score": 0.3, "region_score": 0.1}
    return scored


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def test_extract_key_terms_removes_stopwords():
    terms = extract_key_terms("el turismo en cancún cayó este año")
    assert "cancun" in terms or "cancún" in terms or any("cancun" in t for t in terms)
    assert "el" not in terms
    assert "este" not in terms


def test_extract_key_terms_min_len():
    terms = extract_key_terms("robo en la ciudad")
    assert "en" not in terms
    assert "la" not in terms
    # "robo" has 4 chars — should be included
    assert "robo" in terms


# ---------------------------------------------------------------------------
# Intelligence classifiers
# ---------------------------------------------------------------------------

def test_detect_urgency_alta():
    assert detect_urgency("Balacera deja tres muertos en Cancún", "") == "alta"


def test_detect_urgency_media():
    assert detect_urgency("Accidente en carretera federal 307", "") == "media"


def test_detect_urgency_baja():
    assert detect_urgency("Festival de jazz en Tulum este fin de semana", "") == "baja"


def test_detect_citizen_relevance_alta():
    # Region hit + multiple keywords
    rel = detect_citizen_relevance(
        "Corte de agua afecta colonia de Cancún",
        "Sin servicio de agua potable por 48 horas en la colonia",
        ["Cancún"],
    )
    assert rel == "alta"


def test_detect_citizen_relevance_baja():
    rel = detect_citizen_relevance("Conferencia internacional de arte", "", [])
    assert rel == "baja"


def test_detect_category_seguridad():
    cat = detect_category("Balacera entre carteles deja heridos en QR", "")
    assert "seguridad" in cat


def test_detect_category_turismo():
    cat = detect_category("Llegan 500 cruceros a Cancún este verano", "turistas llenan playas")
    assert "turismo" in cat


def test_detect_category_general():
    cat = detect_category("Algo ocurrió en algún lugar", "")
    assert cat == "general"


def test_detect_video_potential_alto():
    pot = detect_video_potential("alta", 5, ["Cancún"], "Balacera viral impactante", "")
    assert pot == "alto"


def test_detect_video_potential_bajo():
    pot = detect_video_potential("baja", 1, [], "Reunión de trabajo municipal", "")
    assert pot == "bajo"


# ---------------------------------------------------------------------------
# enrich_scored_items — clustering
# ---------------------------------------------------------------------------

def test_empty_input():
    result = enrich_scored_items([])
    assert result == []


def test_single_item_no_cluster():
    scored = [_make_scored("Festival de jazz en Tulum este fin de semana")]
    enriched = enrich_scored_items(scored)
    assert len(enriched) == 1
    e = enriched[0]
    assert e.cluster_size == 1
    assert e.related_items == []
    assert isinstance(e, EnrichedScoredItem)


def test_similar_items_clustered():
    """Two items sharing 2+ key terms should end up in the same cluster."""
    s1 = _make_scored("Balacera en Cancún deja dos muertos", source="Novedades QR")
    s2 = _make_scored("Balacera en Cancún: confirman dos fallecidos", source="Por Esto")
    enriched = enrich_scored_items([s1, s2])
    assert len(enriched) == 2
    # Both should share the same cluster_id
    assert enriched[0].cluster_id == enriched[1].cluster_id
    # cluster_size should be 2
    assert enriched[0].cluster_size == 2
    assert enriched[1].cluster_size == 2


def test_dissimilar_items_separate_clusters():
    s1 = _make_scored("Festival de jazz en Tulum")
    s2 = _make_scored("Huracán categoría 4 amenaza Caribe")
    enriched = enrich_scored_items([s1, s2])
    assert enriched[0].cluster_id != enriched[1].cluster_id


def test_coverage_sources_populated():
    s1 = _make_scored("Balacera en Cancún deja muertos", source="Novedades QR")
    s2 = _make_scored("Balacera en Cancún: víctimas confirmadas", source="Por Esto")
    enriched = enrich_scored_items([s1, s2])
    assert set(enriched[0].coverage_sources) == {"Novedades QR", "Por Esto"}


def test_related_items_populated():
    s1 = _make_scored("Balacera en Cancún deja muertos", source="Novedades QR", url="http://a.com/1")
    s2 = _make_scored("Balacera en Cancún: víctimas confirmadas", source="Por Esto", url="http://b.com/2")
    enriched = enrich_scored_items([s1, s2])
    # Each item should have the other as related
    e0_related_urls = {r["url"] for r in enriched[0].related_items}
    e1_related_urls = {r["url"] for r in enriched[1].related_items}
    assert "http://a.com/1" in e1_related_urls or "http://b.com/2" in e0_related_urls


def test_score_breakdown_has_cluster_and_urgency():
    scored = [_make_scored("Balacera en Cancún deja muertos")]
    enriched = enrich_scored_items(scored)
    bd = enriched[0].score_breakdown
    assert "cluster_score" in bd
    assert "urgency_score" in bd
    assert "social_signal_score" in bd


def test_score_reason_non_empty():
    scored = [_make_scored("Robo a turistas en hotel de Cancún", region_hits=["Cancún"])]
    enriched = enrich_scored_items(scored)
    assert len(enriched[0].score_reason) > 0


def test_sorted_by_score_descending():
    s1 = _make_scored("Nota baja relevancia", score=0.2)
    s2 = _make_scored("Huracán categoría 5 emergencia inundaciones", score=0.9)
    enriched = enrich_scored_items([s1, s2])
    assert enriched[0].score >= enriched[1].score


def test_cluster_boost_increases_score():
    """Items in multi-source clusters should have higher boosted score than base."""
    base_score = 0.4
    s1 = _make_scored("Balacera en Cancún deja muertos", score=base_score, source="A")
    s2 = _make_scored("Balacera en Cancún: víctimas", score=base_score, source="B")
    enriched = enrich_scored_items([s1, s2])
    # cluster_score for size=2 is 0.08, boost is 0.08*0.5 = 0.04 → score should rise
    for e in enriched:
        assert e.score >= base_score


# ---------------------------------------------------------------------------
# compute_radar_stats
# ---------------------------------------------------------------------------

def test_radar_stats_empty():
    stats = compute_radar_stats([])
    assert stats["total_items"] == 0
    assert stats["total_clusters"] == 0


def test_radar_stats_counts():
    s1 = _make_scored("Balacera en Cancún deja muertos", source="A")
    s2 = _make_scored("Balacera en Cancún: víctimas", source="B")
    s3 = _make_scored("Festival de jazz en Tulum", source="C")
    enriched = enrich_scored_items([s1, s2, s3])
    stats = compute_radar_stats(enriched)
    assert stats["total_items"] == 3
    assert stats["total_sources"] >= 3
    # 2 of the 3 are clustered together
    assert stats["total_grouped"] >= 1


def test_radar_stats_top_clusters_limited():
    items = [_make_scored(f"Noticia {i}") for i in range(10)]
    enriched = enrich_scored_items(items)
    stats = compute_radar_stats(enriched)
    assert len(stats["top_clusters"]) <= 4
