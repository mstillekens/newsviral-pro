"""Credibilidad 0-1 de un item de noticia, para el gating de lenguaje del guion.

El script writer (`ScriptWriter.write(..., credibility=...)`) permite lenguaje
absoluto ("CONFIRMADO") solo si `credibility >= 0.7`; si no, usa lenguaje
tentativo ("Reportan que…"). Esta función deriva ese valor del dominio de la
fuente usando la heurística existente `news_enrichment._credibility`.
"""
from __future__ import annotations


def credibility_for_item(item_data: dict) -> float:
    """0-1; outlets conocidos creíbles ≥0.7, desconocidos ~0.4. Nunca lanza."""
    try:
        from news_enrichment import _credibility
        return float(_credibility((item_data or {}).get("url", "")))
    except Exception:
        return 0.4
