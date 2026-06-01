"""Pexels API client — B-roll gratuito antes de pagar Seedance.

Estrategia: intentar Pexels PRIMERO para escenas genéricas
(cityscapes, crowds, nature, offices). Solo si no hay match adecuado
se llama a Seedance. Reduce llamadas de pago en 30-50%.

Requiere: PEXELS_API_KEY en .env
Registro gratuito: https://www.pexels.com/api/
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

PEXELS_BASE = "https://api.pexels.com/videos"

# Palabras clave que indican escenas genéricas donde Pexels suele tener buenos resultados.
# Si el motion_prompt de la escena contiene alguna, se intenta Pexels primero.
GENERIC_SCENE_KEYWORDS = {
    "cityscape", "ciudad", "city", "crowd", "multitud", "gente",
    "street", "calle", "calles", "nature", "naturaleza", "playa", "beach",
    "ocean", "mar", "sky", "cielo", "office", "oficina", "traffic", "tráfico",
    "people walking", "aerial", "aéreo", "drone", "landscape", "paisaje",
    "building", "edificio", "government", "gobierno", "police", "policía",
    "airport", "aeropuerto", "market", "mercado", "rain", "lluvia",
}

# Duración mínima aceptable en segundos (Seedance genera 5s)
MIN_DURATION_S = 4


@dataclass
class PexelsVideo:
    video_id: int
    url: str           # URL del archivo de video (descargable)
    width: int
    height: int
    duration: int      # segundos
    photographer: str
    pexels_url: str    # URL de la página en Pexels (para attribution)


def is_generic_scene(motion_prompt: str) -> bool:
    """Retorna True si el prompt describe una escena genérica apta para stock."""
    prompt_lower = motion_prompt.lower()
    return any(kw in prompt_lower for kw in GENERIC_SCENE_KEYWORDS)


async def search_video(
    query: str,
    orientation: str = "landscape",  # "landscape" | "portrait"
    min_duration: int = MIN_DURATION_S,
    max_results: int = 5,
) -> Optional[PexelsVideo]:
    """Busca un video en Pexels. Retorna el mejor match o None si no hay match útil.

    Args:
        query: palabras clave de búsqueda (en inglés — Pexels funciona mejor)
        orientation: "landscape" para 16:9, "portrait" para 9:16 vertical
        min_duration: duración mínima en segundos
        max_results: cuántos resultados evaluar

    Returns:
        PexelsVideo con URL descargable, o None si no hay match.
    """
    api_key = os.getenv("PEXELS_API_KEY")
    if not api_key:
        logger.debug("PEXELS_API_KEY no configurado — saltando búsqueda Pexels")
        return None

    params = {
        "query": query,
        "orientation": orientation,
        "size": "large",   # HD mínimo
        "per_page": max_results,
    }

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{PEXELS_BASE}/search",
                headers={"Authorization": api_key},
                params=params,
            )
            r.raise_for_status()
            data = r.json()
    except Exception as e:
        logger.warning(f"Pexels search falló para '{query}': {e}")
        return None

    videos = data.get("videos", [])
    if not videos:
        logger.debug(f"Pexels: sin resultados para '{query}'")
        return None

    for video in videos:
        duration = video.get("duration", 0)
        if duration < min_duration:
            continue

        # Elegir el archivo de mayor resolución disponible
        files = sorted(
            video.get("video_files", []),
            key=lambda f: f.get("width", 0) * f.get("height", 0),
            reverse=True,
        )
        if not files:
            continue

        best = files[0]
        file_url = best.get("link")
        if not file_url:
            continue

        result = PexelsVideo(
            video_id=video["id"],
            url=file_url,
            width=best.get("width", 0),
            height=best.get("height", 0),
            duration=duration,
            photographer=video.get("user", {}).get("name", "Pexels"),
            pexels_url=video.get("url", ""),
        )
        logger.info(
            f"🎥 Pexels match: '{query}' → {result.width}x{result.height} "
            f"{result.duration}s by {result.photographer}"
        )
        return result

    logger.debug(f"Pexels: resultados encontrados pero ninguno cumple duración mínima ({min_duration}s)")
    return None


def prompt_to_pexels_query(motion_prompt: str, news_title: str = "") -> str:
    """Convierte un motion_prompt de escena a query de búsqueda Pexels en inglés.

    Estrategia simple: extraer palabras clave relevantes del prompt.
    Claude genera los motion_prompts, así que suelen tener términos en inglés.
    """
    # Si el prompt ya está en inglés (común en el pipeline), usarlo directamente
    english_words = {w.lower() for w in motion_prompt.split() if len(w) > 3}

    # Priorizar palabras genéricas de escena que Pexels indexa bien
    priority_terms = english_words & GENERIC_SCENE_KEYWORDS
    if priority_terms:
        return " ".join(list(priority_terms)[:3])

    # Fallback: primeras 5 palabras del prompt
    words = motion_prompt.split()[:5]
    return " ".join(words)
