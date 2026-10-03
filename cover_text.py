"""Deriva el texto del cover, priorizando el gancho on-screen de la escena 1."""
from __future__ import annotations


def cover_text_from_scenes(scenes: dict, fallback_title: str) -> str:
    """Cover text = gancho on-screen de la escena 1 si existe, si no el título.

    Acepta el dict de escenas directo (sirve tanto para `Script.scenes` como
    para las escenas serializadas de `state.json` en Phase B).
    """
    hook = ""
    try:
        hook = ((scenes.get("escena_1", {}) or {}).get("on_screen_text") or "").strip()
    except Exception:
        hook = ""
    return hook or (fallback_title or "")[:60]


def cover_text_for(script, item) -> str:
    """Cover text desde un Script + NewsItem (delega en cover_text_from_scenes)."""
    return cover_text_from_scenes(getattr(script, "scenes", {}) or {}, getattr(item, "title", "") or "")
