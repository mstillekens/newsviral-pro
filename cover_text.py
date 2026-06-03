"""Deriva el texto del cover, priorizando el gancho on-screen de la escena 1."""
from __future__ import annotations


def cover_text_for(script, item) -> str:
    """Cover text = gancho de la escena 1 (on_screen_text) si existe, si no el título."""
    hook = ""
    try:
        hook = (script.scenes.get("escena_1", {}).get("on_screen_text") or "").strip()
    except Exception:
        hook = ""
    return hook or (item.title or "")[:60]
