"""Template environment por canal — prompts Jinja2 parametrizados.

Cada canal puede tener sus propios templates de guión en:
  channels/templates/<channel_id>/script_hook.j2
  channels/templates/<channel_id>/script_voiceover.j2

Si no existen, se usan los templates base del script_writer.py existente.

Uso:
    env = get_template_env("deportes_mx")
    hook = env.render("script_hook", title="Chivas golea al América", ...)
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

CHANNELS_DIR = Path(__file__).resolve().parent.parent / "channels"
TEMPLATES_BASE = CHANNELS_DIR / "templates"


def get_prompt_for(
    channel_id: str,
    template_name: str,
    **kwargs,
) -> Optional[str]:
    """Retorna el prompt renderizado para el canal dado.

    Busca en orden:
      1. channels/templates/<channel_id>/<template_name>.j2  (específico del canal)
      2. channels/templates/base/<template_name>.j2           (template base)
      3. None → el llamador usa el prompt hardcodeado del script_writer.py

    Args:
        channel_id: ID del canal (ej: "deportes_mx")
        template_name: nombre del template (ej: "script_hook", "script_voiceover")
        **kwargs: variables para el template Jinja2
    """
    try:
        from jinja2 import Environment, FileSystemLoader, TemplateNotFound
    except ImportError:
        return None

    search_paths = [
        TEMPLATES_BASE / channel_id,
        TEMPLATES_BASE / "base",
    ]

    for search_path in search_paths:
        if not search_path.exists():
            continue
        template_file = search_path / f"{template_name}.j2"
        if not template_file.exists():
            continue
        env = Environment(
            loader=FileSystemLoader(str(search_path)),
            autoescape=False,
        )
        try:
            tmpl = env.get_template(f"{template_name}.j2")
            rendered = tmpl.render(**kwargs)
            logger.debug(f"Template '{template_name}' cargado desde {search_path}")
            return rendered
        except TemplateNotFound:
            continue
        except Exception as e:
            logger.warning(f"Error renderizando template '{template_name}': {e}")
            return None

    return None  # sin template personalizado → usar script_writer.py existente
