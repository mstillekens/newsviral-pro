"""Animación de stills con Seedance 2.0 de Higgsfield vía el CLI (SP3 v1).

`higgsfield generate create seedance_2_0 --image <still> --prompt <motion>
--duration N --aspect_ratio 9:16 --resolution 720p --wait --json`. Devuelve el
mp4 local o el sentinel "FAILED" (→ el compositor renderiza slate). Nunca rompe.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

FAILED = "FAILED"


def _extract_video_url(job: dict) -> Optional[str]:
    """Extrae la URL del video del job del CLI.

    Shape REAL verificado (2026-06-03, `generate create seedance_2_0 --json`):
    la URL del video está en el campo top-level ``result_url``. Las demás claves
    quedan como fallback defensivo por si cambia el shape.
    """
    if not isinstance(job, dict):
        return None
    ru = job.get("result_url")
    if isinstance(ru, str) and ru.startswith("http"):
        return ru
    res = job.get("results") or {}
    if isinstance(res, dict):
        for k in ("raw", "min"):
            v = res.get(k)
            if isinstance(v, dict) and isinstance(v.get("url"), str):
                return v["url"]
    for k in ("video_url", "url", "output"):
        v = job.get(k)
        if isinstance(v, str) and v.startswith("http"):
            return v
        if isinstance(v, list) and v and isinstance(v[0], str):
            return v[0]
    return None


async def _run_higgsfield_cli(args: list, timeout_s: int) -> tuple:
    proc = await asyncio.create_subprocess_exec(
        "higgsfield", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def _download(url: str, path: Path) -> None:
    async with httpx.AsyncClient(timeout=180) as client:
        r = await client.get(url)
        r.raise_for_status()
        path.write_bytes(r.content)


async def animate_still_higgsfield(
    image_path: str, motion_prompt: str, index: int,
    duration: int, aspect_ratio: str, resolution: str, output_dir,
    timeout_s: int = 900,
) -> str:
    args = [
        "generate", "create", "seedance_2_0",
        "--image", str(image_path),
        "--prompt", (motion_prompt or "subtle camera push-in, natural light")[:500],
        "--duration", str(int(duration)),
        "--aspect_ratio", aspect_ratio,
        "--resolution", resolution,
        "--wait", "--json",
    ]
    try:
        rc, out, err = await _run_higgsfield_cli(args, timeout_s)
    except (FileNotFoundError, asyncio.TimeoutError, OSError) as e:
        logger.warning(f"[HF-VID-{index+1}] CLI no disponible ({type(e).__name__}) → FAILED")
        return FAILED
    if rc != 0:
        logger.warning(f"[HF-VID-{index+1}] CLI rc={rc}: {err[-200:]} → FAILED")
        return FAILED
    try:
        data = json.loads(out)
        job = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else {})
        url = _extract_video_url(job)
    except (json.JSONDecodeError, IndexError, TypeError) as e:
        logger.warning(f"[HF-VID-{index+1}] JSON no parseable: {e} → FAILED")
        return FAILED
    if not url:
        logger.warning(f"[HF-VID-{index+1}] sin URL en el job → FAILED")
        return FAILED
    out_path = Path(output_dir) / f"video_{index+1}.mp4"
    try:
        await _download(url, out_path)
    except Exception as e:
        logger.warning(f"[HF-VID-{index+1}] descarga falló: {e} → FAILED")
        return FAILED
    try:
        from spend_logger import record as record_spend
        record_spend("higgsfield/seedance_2_0", scene=f"escena_{index+1}")
    except Exception:
        pass
    logger.info(f"✅ [HF-VID-{index+1}] Seedance 2.0 (Higgsfield) → {out_path}")
    return str(out_path)
