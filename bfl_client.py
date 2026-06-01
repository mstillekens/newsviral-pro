"""Black Forest Labs API directa — FLUX.2 Pro sin pasar por Replicate.

Misma calidad que Replicate pero ~10-17x más barato a escala.

Precios BFL directa (bfl.ai):
  flux-pro:       $0.050/imagen  (vs $0.055 en Replicate)
  flux-pro-1.1:   $0.040/imagen  (vs $0.055 en Replicate)
  flux-canny-pro: $0.050/imagen

Requiere: BFL_API_KEY en .env
Registro: https://api.bfl.ai → crear cuenta y generar API key

Uso:
    from bfl_client import generate_image_bfl
    url = await generate_image_bfl(prompt="...", width=1024, height=576)
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

BFL_BASE = "https://api.bfl.ai/v1"
POLL_INTERVAL_S = 2.0
MAX_WAIT_S = 120


async def generate_image_bfl(
    prompt: str,
    width: int = 1024,
    height: int = 576,
    model: str = "flux-pro-1.1",  # flux-pro | flux-pro-1.1 | flux-canny-pro
    negative_prompt: str = "",
    steps: int = 28,
    guidance: float = 3.5,
    seed: Optional[int] = None,
) -> Optional[str]:
    """Genera una imagen con BFL API directa y retorna la URL del resultado.

    Args:
        prompt: descripción de la imagen
        width: ancho en píxeles (múltiplo de 32)
        height: alto en píxeles (múltiplo de 32)
        model: modelo BFL a usar
        negative_prompt: qué evitar en la imagen
        steps: pasos de difusión (28 = balance calidad/velocidad)
        guidance: CFG scale (3.5 recomendado para flux-pro)
        seed: semilla para reproducibilidad

    Returns:
        URL de la imagen generada, o None si falla.
    """
    api_key = os.getenv("BFL_API_KEY")
    if not api_key:
        logger.debug("BFL_API_KEY no configurado — BFL API no disponible")
        return None

    endpoint_map = {
        "flux-pro": "flux-pro",
        "flux-pro-1.1": "flux-pro-1.1",
        "flux-canny-pro": "flux-pro-canny",
    }
    endpoint = endpoint_map.get(model, "flux-pro-1.1")

    payload: dict = {
        "prompt": prompt,
        "width": width,
        "height": height,
        "steps": steps,
        "guidance": guidance,
    }
    if negative_prompt:
        payload["negative_prompt"] = negative_prompt
    if seed is not None:
        payload["seed"] = seed

    headers = {
        "x-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    async with httpx.AsyncClient(timeout=30) as client:
        # 1. Submit
        try:
            r = await client.post(
                f"{BFL_BASE}/{endpoint}",
                json=payload,
                headers=headers,
            )
            r.raise_for_status()
        except Exception as e:
            logger.warning(f"BFL submit falló: {e} — usando Replicate como fallback")
            return None

        task_id = r.json().get("id")
        if not task_id:
            logger.warning(f"BFL: sin task_id en respuesta: {r.text[:200]}")
            return None

        logger.info(f"🎨 BFL {model} task {task_id[:8]}... submitted")

        # 2. Poll hasta completar
        t0 = time.monotonic()
        while time.monotonic() - t0 < MAX_WAIT_S:
            await asyncio.sleep(POLL_INTERVAL_S)
            try:
                poll = await client.get(
                    f"{BFL_BASE}/get_result",
                    params={"id": task_id},
                    headers=headers,
                )
                poll.raise_for_status()
                data = poll.json()
            except Exception as e:
                logger.warning(f"BFL poll error: {e}")
                continue

            status = data.get("status", "")
            if status == "Ready":
                url = data.get("result", {}).get("sample")
                if url:
                    elapsed = time.monotonic() - t0
                    logger.info(f"✅ BFL {model} completado en {elapsed:.1f}s → {url[:60]}...")
                    return url
                else:
                    logger.warning(f"BFL Ready pero sin URL: {data}")
                    return None
            elif status in ("Error", "Failed", "Content Moderated"):
                logger.warning(f"BFL falló con status '{status}' — usando Replicate fallback")
                return None
            elif status in ("Pending", "Processing"):
                continue
            else:
                logger.debug(f"BFL status desconocido: {status}")

        logger.warning(f"BFL timeout después de {MAX_WAIT_S}s — usando Replicate fallback")
        return None


# Tabla de costos para spend_logger
BFL_COST_PER_IMAGE = {
    "flux-pro": 0.050,
    "flux-pro-1.1": 0.040,
    "flux-canny-pro": 0.050,
}
