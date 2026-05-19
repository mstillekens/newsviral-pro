"""news_clusterer.py — Enrich scored news items with clustering, coverage and intelligence.

Groups similar news items by shared key terms + region, then annotates each with:
  - cluster_id / cluster_title / cluster_size
  - coverage_sources (all outlets covering the story)
  - related_items (other items in same cluster)
  - urgency_level / citizen_relevance / video_potential
  - category (turismo / seguridad / política / ...)
  - score_reason (human-readable explanation in Spanish)
  - editorial_warning (if applicable)
  - enriched score_breakdown (adds urgency_score + cluster_score)

No heavy dependencies — runs on stdlib only.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STOPWORDS_ES: Set[str] = {
    "de", "la", "el", "en", "y", "a", "los", "del", "las", "un", "una",
    "por", "con", "para", "que", "no", "se", "es", "al", "su", "sus",
    "lo", "le", "les", "más", "pero", "si", "sobre", "entre", "cuando",
    "desde", "hasta", "este", "esta", "esto", "como", "ya", "hay", "fue",
    "son", "ser", "han", "ha", "he", "tras", "ante", "bajo", "sin", "ni",
    "o", "e", "u", "vs", "the", "of", "in", "and", "to",
}

URGENCY_KEYWORDS: List[str] = [
    "muertos", "muerto", "muerta", "asesinado", "asesinada", "homicidio",
    "heridos", "herido", "herida", "ataque", "tiroteo", "balacera",
    "urgente", "emergencia", "alerta", "crisis", "derrumbe", "accidente",
    "explosion", "explosión", "incendio", "tornado", "ciclón", "huracán",
    "secuestro", "desaparecido", "desaparecida", "rescate", "víctimas",
    "terremoto", "tsunami", "inundación", "inundaciones", "evacuación",
    "peligro", "advertencia", "cancelado", "suspendido", "colapso",
]

CITIZEN_RELEVANCE_KEYWORDS: List[str] = [
    "agua", "luz", "transporte", "tráfico", "vialidad", "servicio", "basura",
    "salud", "hospital", "clínica", "médico", "escuela", "educación",
    "empleo", "trabajo", "vivienda", "precio", "gasolina", "costo",
    "ciudadano", "colonia", "municipio", "delegación", "vecinos",
    "playa", "turismo", "turistas", "hotel", "aeropuerto",
    "policía", "seguridad", "robo", "crimen", "delito",
    "sargazo", "manglar", "contaminación", "ecología",
]

CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "turismo": ["turismo", "turista", "turistas", "hotel", "playa", "riviera",
                "crucero", "aeropuerto", "cancún", "tulum", "playa del carmen",
                "cozumel", "isla mujeres", "visitantes", "resort"],
    "seguridad": ["delito", "robo", "asalto", "secuestro", "homicidio", "asesinato",
                  "policía", "narcotráfico", "cartel", "detenido", "preso", "balacera",
                  "tiroteo", "víctimas", "crimen", "asesinado", "muertos", "heridos"],
    "política": ["gobierno", "alcaldía", "congreso", "diputado", "senador", "gobernador",
                 "secretaría", "presidencia", "municipal", "partido", "elecciones",
                 "candidato", "alcalde", "funcionario", "decreto", "legislatura"],
    "medio_ambiente": ["sargazo", "huracán", "ciclón", "tormenta", "contaminación",
                       "manglar", "arrecife", "coral", "pez", "fauna", "flora",
                       "inundación", "sequía", "clima", "temperatura", "cenote",
                       "reserva", "ecología", "ambiente"],
    "economía": ["inversión", "empresa", "empleo", "desempleo", "salario",
                 "economía", "precio", "inflación", "peso", "dólar", "comercio",
                 "negocio", "industria", "exportación", "importación"],
    "salud": ["salud", "hospital", "clínica", "médico", "enfermedad", "virus",
              "dengue", "covid", "vacuna", "epidemia", "brote", "paciente",
              "emergencia médica", "imss", "issste"],
    "infraestructura": ["carretera", "puente", "obra", "construcción", "avenida",
                        "tráfico", "vialidad", "transporte", "metro", "aeropuerto",
                        "puerto", "servicio", "electricidad", "agua", "drenaje"],
    "entretenimiento": ["festival", "concierto", "evento", "espectáculo", "cultura",
                        "arte", "música", "cine", "teatro", "deporte"],
}

VIDEO_STRONG_KEYWORDS: List[str] = [
    "viral", "impactante", "exclusivo", "primera vez", "histórico",
    "insólito", "increíble", "sorprendente", "récord",
] + URGENCY_KEYWORDS[:10]


# ---------------------------------------------------------------------------
# EnrichedScoredItem
# ---------------------------------------------------------------------------

@dataclass
class EnrichedScoredItem:
    # Original
    url: str
    title: str
    source: str
    published_at: str
    snippet: str
    region_hits: List[str]
    score: float
    score_breakdown: Dict[str, float]

    # Clustering
    cluster_id: str = ""
    cluster_title: str = ""
    cluster_size: int = 1
    coverage_sources: List[str] = field(default_factory=list)
    related_items: List[Dict[str, str]] = field(default_factory=list)

    # Intelligence
    region: str = ""
    category: str = ""
    urgency_level: str = "baja"          # alta | media | baja
    citizen_relevance: str = "baja"      # alta | media | baja
    video_potential: str = "bajo"        # alto | medio | bajo
    score_reason: str = ""
    editorial_warning: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "source": self.source,
            "published_at": self.published_at,
            "snippet": self.snippet,
            "region_hits": self.region_hits,
            "score": self.score,
            "score_breakdown": self.score_breakdown,
            "cluster_id": self.cluster_id,
            "cluster_title": self.cluster_title,
            "cluster_size": self.cluster_size,
            "coverage_sources": self.coverage_sources,
            "related_items": self.related_items,
            "region": self.region,
            "category": self.category,
            "urgency_level": self.urgency_level,
            "citizen_relevance": self.citizen_relevance,
            "video_potential": self.video_potential,
            "score_reason": self.score_reason,
            "editorial_warning": self.editorial_warning,
        }


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _normalize(text: str) -> str:
    """Lowercase + remove accents + keep only letters/spaces."""
    text = text.lower()
    # Remove accents
    text = "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return text


def extract_key_terms(text: str, min_len: int = 4) -> Set[str]:
    """Return significant words from text after stopword removal."""
    words = _normalize(text).split()
    return {w for w in words if len(w) >= min_len and w not in STOPWORDS_ES}


def _bigrams(terms: Set[str]) -> Set[str]:
    """Not used for overlap but helpful for cluster naming."""
    lst = sorted(terms)
    return {f"{lst[i]}_{lst[i+1]}" for i in range(len(lst) - 1)}


def _item_terms(title: str, snippet: str) -> Set[str]:
    return extract_key_terms(f"{title} {snippet}")


def _items_are_similar(
    terms_a: Set[str],
    regions_a: List[str],
    terms_b: Set[str],
    regions_b: List[str],
    threshold: int = 2,
) -> bool:
    """Two items are similar if they share >= threshold key terms."""
    shared = terms_a & terms_b
    if len(shared) >= threshold:
        return True
    # Same region AND at least 1 shared term
    if regions_a and regions_b:
        ra = {r.lower() for r in regions_a}
        rb = {r.lower() for r in regions_b}
        if ra & rb and len(shared) >= 1:
            return True
    return False


# ---------------------------------------------------------------------------
# Clustering (union-find)
# ---------------------------------------------------------------------------

def _union_find_cluster(items_terms: List[Set[str]], regions: List[List[str]]) -> List[int]:
    """Return cluster label per item (0-indexed)."""
    n = len(items_terms)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        px, py = find(x), find(y)
        if px != py:
            parent[px] = py

    for i in range(n):
        for j in range(i + 1, n):
            if _items_are_similar(items_terms[i], regions[i], items_terms[j], regions[j]):
                union(i, j)

    # Normalize labels: smallest index in group becomes label
    raw = [find(i) for i in range(n)]
    label_map: Dict[int, int] = {}
    counter = 0
    labels = []
    for r in raw:
        if r not in label_map:
            label_map[r] = counter
            counter += 1
        labels.append(label_map[r])
    return labels


def _cluster_id_from_title(title: str) -> str:
    """Stable short hex ID from title."""
    return hashlib.md5(title.lower().encode()).hexdigest()[:8]


def _cluster_title_from_terms(terms: Set[str], original_title: str) -> str:
    """Pick the most specific shared terms to summarize the cluster."""
    # Use first 5 non-trivial terms from the most important item's title
    words = [w for w in _normalize(original_title).split()
             if len(w) >= 4 and w not in STOPWORDS_ES]
    return " ".join(words[:5]).title() if words else original_title[:60]


# ---------------------------------------------------------------------------
# Intelligence classifiers
# ---------------------------------------------------------------------------

def detect_urgency(title: str, snippet: str) -> str:
    text = _normalize(f"{title} {snippet}")
    hits = sum(1 for kw in URGENCY_KEYWORDS if kw in text)
    if hits >= 2:
        return "alta"
    if hits == 1:
        return "media"
    return "baja"


def detect_citizen_relevance(title: str, snippet: str, region_hits: List[str]) -> str:
    text = _normalize(f"{title} {snippet}")
    hits = sum(1 for kw in CITIZEN_RELEVANCE_KEYWORDS if kw in text)
    region_bonus = 1 if region_hits else 0
    total = hits + region_bonus
    if total >= 3:
        return "alta"
    if total >= 1:
        return "media"
    return "baja"


def detect_category(title: str, snippet: str) -> str:
    text = _normalize(f"{title} {snippet}")
    scores: Dict[str, int] = {}
    for cat, keywords in CATEGORY_KEYWORDS.items():
        count = sum(1 for kw in keywords if kw in text)
        if count:
            scores[cat] = count
    if not scores:
        return "general"
    # Return top category; if tie, return both
    sorted_cats = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    if len(sorted_cats) >= 2 and sorted_cats[0][1] == sorted_cats[1][1]:
        return f"{sorted_cats[0][0]} / {sorted_cats[1][0]}"
    return sorted_cats[0][0]


def detect_video_potential(
    urgency: str,
    cluster_size: int,
    region_hits: List[str],
    title: str,
    snippet: str,
) -> str:
    text = _normalize(f"{title} {snippet}")
    strong_hits = sum(1 for kw in VIDEO_STRONG_KEYWORDS if kw in text)

    score = 0
    if urgency == "alta":
        score += 3
    elif urgency == "media":
        score += 1
    if cluster_size >= 4:
        score += 3
    elif cluster_size >= 2:
        score += 2
    if region_hits:
        score += 1
    score += strong_hits

    if score >= 5:
        return "alto"
    if score >= 2:
        return "medio"
    return "bajo"


def generate_score_reason(
    title: str,
    snippet: str,
    score: float,
    cluster_size: int,
    coverage_sources: List[str],
    urgency: str,
    category: str,
    region_hits: List[str],
) -> str:
    parts = []

    if cluster_size >= 4:
        parts.append(f"Cubierta por {cluster_size} medios distintos")
    elif cluster_size >= 2:
        parts.append(f"Aparece en {cluster_size} fuentes")

    if urgency == "alta":
        parts.append("alto impacto social")
    elif urgency == "media":
        parts.append("impacto moderado")

    if region_hits:
        regions_str = ", ".join(region_hits[:2])
        parts.append(f"relevante para {regions_str}")

    cat_labels = {
        "turismo": "relevancia turística",
        "seguridad": "nota de seguridad pública",
        "política": "nota política local",
        "medio_ambiente": "tema ambiental regional",
        "economía": "nota económica",
        "salud": "tema de salud pública",
        "infraestructura": "servicios e infraestructura",
    }
    if category in cat_labels:
        parts.append(cat_labels[category])

    score_pct = int(score * 100)
    if not parts:
        if score >= 0.7:
            return f"Score alto ({score_pct}) — buena relevancia general."
        return f"Score {score_pct} — cobertura estándar."

    reason = ". ".join(parts).capitalize() + f" (score {score_pct})."
    return reason


def build_editorial_warning(
    title: str,
    snippet: str,
    coverage_sources: List[str],
) -> str:
    text = _normalize(f"{title} {snippet}")
    warnings = []
    if "alleg" in text or "supuest" in text or "presunt" in text:
        warnings.append("Contiene términos no confirmados (presunto/supuesto)")
    if len(coverage_sources) == 1:
        warnings.append("Solo una fuente cubre este tema — verificar antes de publicar")
    return "; ".join(warnings)


# ---------------------------------------------------------------------------
# Main enrichment function
# ---------------------------------------------------------------------------

def enrich_scored_items(
    scored_items: List[Any],  # List[ScoredItem] from news_scorer
) -> List[EnrichedScoredItem]:
    """Take scorer output, cluster it, and return enriched items sorted by final score."""
    if not scored_items:
        return []

    # Extract terms and regions for each item
    all_terms = [_item_terms(s.item.title, s.item.snippet) for s in scored_items]
    all_regions = [s.item.region_hits for s in scored_items]

    # Cluster
    labels = _union_find_cluster(all_terms, all_regions)

    # Group by cluster label
    from collections import defaultdict
    clusters: Dict[int, List[int]] = defaultdict(list)
    for idx, label in enumerate(labels):
        clusters[label].append(idx)

    # Build enriched items
    enriched: List[EnrichedScoredItem] = []

    for idx, scored in enumerate(scored_items):
        cluster_label = labels[idx]
        cluster_indices = clusters[cluster_label]
        cluster_size = len(cluster_indices)

        # Coverage: all unique sources in this cluster
        coverage_sources = list({
            scored_items[i].item.source for i in cluster_indices
        })

        # Related items (others in same cluster)
        related_items = [
            {
                "url": scored_items[i].item.url,
                "title": scored_items[i].item.title,
                "source": scored_items[i].item.source,
            }
            for i in cluster_indices if i != idx
        ]

        # Cluster representative: highest-scoring item's title
        rep_idx = max(cluster_indices, key=lambda i: scored_items[i].score)
        cluster_title = _cluster_title_from_terms(
            all_terms[rep_idx], scored_items[rep_idx].item.title
        )
        cluster_id = _cluster_id_from_title(scored_items[rep_idx].item.title)

        # Region
        region = scored.item.region_hits[0] if scored.item.region_hits else ""

        # Intelligence
        urgency = detect_urgency(scored.item.title, scored.item.snippet)
        citizen_rel = detect_citizen_relevance(
            scored.item.title, scored.item.snippet, scored.item.region_hits
        )
        category = detect_category(scored.item.title, scored.item.snippet)
        video_pot = detect_video_potential(
            urgency, cluster_size, scored.item.region_hits,
            scored.item.title, scored.item.snippet,
        )

        # Enriched score breakdown (add cluster_score + urgency_score)
        base_breakdown = dict(scored.breakdown)
        urgency_score = {"alta": 0.20, "media": 0.10, "baja": 0.0}[urgency]
        cluster_score = min(0.25, (cluster_size - 1) * 0.08)
        base_breakdown["urgency_score"] = round(urgency_score, 3)
        base_breakdown["cluster_score"] = round(cluster_score, 3)
        base_breakdown["social_signal_score"] = 0.0  # placeholder for future

        # Recalculate score incorporating cluster and urgency boost
        boosted_score = min(1.0, scored.score + cluster_score * 0.5 + urgency_score * 0.3)

        score_reason = generate_score_reason(
            scored.item.title, scored.item.snippet,
            boosted_score, cluster_size, coverage_sources,
            urgency, category, scored.item.region_hits,
        )
        editorial_warning = build_editorial_warning(
            scored.item.title, scored.item.snippet, coverage_sources
        )

        enriched.append(EnrichedScoredItem(
            url=scored.item.url,
            title=scored.item.title,
            source=scored.item.source,
            published_at=scored.item.published_at,
            snippet=scored.item.snippet,
            region_hits=scored.item.region_hits,
            score=round(boosted_score, 3),
            score_breakdown=base_breakdown,
            cluster_id=cluster_id,
            cluster_title=cluster_title,
            cluster_size=cluster_size,
            coverage_sources=sorted(coverage_sources),
            related_items=related_items,
            region=region,
            category=category,
            urgency_level=urgency,
            citizen_relevance=citizen_rel,
            video_potential=video_pot,
            score_reason=score_reason,
            editorial_warning=editorial_warning,
        ))

    # Sort by boosted score descending
    enriched.sort(key=lambda e: e.score, reverse=True)
    return enriched


# ---------------------------------------------------------------------------
# Dashboard stats helper
# ---------------------------------------------------------------------------

def compute_radar_stats(enriched: List[EnrichedScoredItem]) -> Dict[str, Any]:
    """Compute top-level stats for the dashboard radar section."""
    if not enriched:
        return {
            "total_items": 0, "total_clusters": 0, "total_sources": 0,
            "total_grouped": 0, "top_clusters": [], "most_urgent": [],
            "most_covered": [], "best_video": [],
        }

    # Cluster deduplication
    seen_clusters: Dict[str, Dict] = {}
    for e in enriched:
        if e.cluster_id not in seen_clusters or e.score > seen_clusters[e.cluster_id]["score"]:
            seen_clusters[e.cluster_id] = {
                "cluster_id": e.cluster_id,
                "cluster_title": e.cluster_title,
                "cluster_size": e.cluster_size,
                "coverage_sources": e.coverage_sources,
                "score": e.score,
                "urgency_level": e.urgency_level,
                "category": e.category,
            }

    multi_source_clusters = [c for c in seen_clusters.values() if c["cluster_size"] > 1]
    total_grouped = sum(c["cluster_size"] - 1 for c in multi_source_clusters)
    all_sources = {s for e in enriched for s in e.coverage_sources}

    top_clusters = sorted(seen_clusters.values(), key=lambda c: c["cluster_size"], reverse=True)[:4]
    most_urgent = [e for e in enriched if e.urgency_level == "alta"][:3]
    most_covered = sorted(enriched, key=lambda e: e.cluster_size, reverse=True)[:3]
    best_video = [e for e in enriched if e.video_potential == "alto"][:3]

    return {
        "total_items": len(enriched),
        "total_clusters": len(seen_clusters),
        "total_sources": len(all_sources),
        "total_grouped": total_grouped,
        "top_clusters": top_clusters,
        "most_urgent": [{"title": e.title, "urgency_level": e.urgency_level, "score": e.score} for e in most_urgent],
        "most_covered": [{"title": e.title, "cluster_size": e.cluster_size, "coverage_sources": e.coverage_sources} for e in most_covered],
        "best_video": [{"title": e.title, "video_potential": e.video_potential, "category": e.category} for e in best_video],
    }
