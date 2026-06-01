"""Experimento 2 — Costo real de un video completo con Higgsfield.

Genera un video de 4 escenas (versión lite del pipeline real de 6-8 escenas)
y mide créditos consumidos para calcular costo/video real.

Compara directamente con el stack actual:
  - FLUX.2 Pro × 4 imágenes   ≈ $0.22
  - Seedance 1 Pro × 4 clips  ≈ $1.80
  - MiniMax TTS               ≈ $0.05
  TOTAL ACTUAL                ≈ $2.07 (4 escenas)

Requiere:
  pip install higgsfield-client
  HF_KEY en .env

Uso:
  python experiments/higgsfield_exp2_costo_video_completo.py

Salida: experiments/output/exp2_cost_report_<timestamp>.json
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip())


_load_env()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("exp2")

OUTPUT_DIR = ROOT / "experiments" / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Referencia de costos del stack actual (de spend_logger.py)
CURRENT_STACK_COST_4_SCENES = {
    "flux_pro_x4": 4 * 0.055,          # $0.22
    "seedance_1_pro_x4": 4 * 0.45,     # $1.80
    "minimax_tts": 0.05,               # $0.05
    "total": 4 * 0.055 + 4 * 0.45 + 0.05,
}

# 4 escenas de noticia — representativas del pipeline real
SCENES = [
    {
        "id": "escena_1_hook",
        "image_url": "https://replicate.delivery/xezq/eVfsNi2LGYthGEfet4Pmv5UF5IQd2Aozvcyy1h7abdmNNVXaB/tmp3eki3ajr.webp",
        "motion_prompt": "News anchor speaking urgently to camera, slight forward lean, direct eye contact, broadcast studio lighting",
        "narration": "Atención Cancún: el municipio acaba de anunciar una medida que cambiará la seguridad en el centro histórico.",
    },
    {
        "id": "escena_2_contexto",
        "image_url": "https://replicate.delivery/xezq/dbtJNdURpk5hEpKOMpUm4Tfz4BfXG3ZNs4aFi3WQHALOU1lWA/tmpp5031crh.webp",
        "motion_prompt": "Woman anchor explaining facts, calm authoritative tone, hand gesture, warm lighting",
        "narration": "Cincuenta nuevas cámaras de vigilancia serán instaladas en las próximas semanas.",
    },
    {
        "id": "escena_3_detalle",
        "image_url": "https://replicate.delivery/xezq/eVfsNi2LGYthGEfet4Pmv5UF5IQd2Aozvcyy1h7abdmNNVXaB/tmp3eki3ajr.webp",
        "motion_prompt": "Anchor nodding while speaking, professional broadcaster composure, subtle background movement",
        "narration": "El sistema de videovigilancia conectará directamente con el C4 municipal para respuesta inmediata.",
    },
    {
        "id": "escena_4_cierre",
        "image_url": "https://replicate.delivery/xezq/dbtJNdURpk5hEpKOMpUm4Tfz4BfXG3ZNs4aFi3WQHALOU1lWA/tmpp5031crh.webp",
        "motion_prompt": "Anchor closing statement, slight smile, confident delivery, camera hold",
        "narration": "Las autoridades esperan que el sistema esté operativo antes de que termine el año. Doña Chispas, para Voz del Pueblo.",
    },
]


async def generate_scene(client, scene: dict, model: str = "seedance-2") -> dict:
    """Genera una escena y registra métricas."""
    t0 = time.monotonic()
    log.info(f"  Generando {scene['id']} con {model}...")

    result = None
    error = None
    try:
        result = await client.subscribe_async(
            model=model,
            prompt=scene["motion_prompt"],
            image_url=scene["image_url"],
            duration=5,
            resolution="1080p",
            aspect_ratio="9:16",  # vertical para TikTok/Reels
        )
    except Exception as e:
        error = str(e)
        log.error(f"  Error en {scene['id']}: {e}")

    elapsed = time.monotonic() - t0
    video_url = _extract_url(result) if result else None

    return {
        "scene_id": scene["id"],
        "model": model,
        "elapsed_s": round(elapsed, 2),
        "success": video_url is not None,
        "video_url": video_url,
        "error": error,
        "result_raw": str(result)[:300] if result else None,
    }


async def run_experiment() -> None:
    try:
        from higgsfield_client import AsyncClient  # type: ignore
    except ImportError:
        log.error("higgsfield-client no instalado. Ejecuta: pip install higgsfield-client")
        sys.exit(1)

    hf_key = os.getenv("HF_KEY") or os.getenv("HF_API_KEY")
    if not hf_key:
        log.error("HF_KEY no encontrado en .env ni en el entorno")
        sys.exit(1)

    log.info("=== EXPERIMENTO 2: Costo Real Video Completo (4 escenas) ===")
    log.info(f"Stack actual 4 escenas: ${CURRENT_STACK_COST_4_SCENES['total']:.2f}")
    log.info("Generando 4 escenas en paralelo con Higgsfield Seedance 2.0...")

    client = AsyncClient()
    t_total_start = time.monotonic()

    # Generar las 4 escenas en paralelo (igual que el orchestrator actual)
    tasks = [generate_scene(client, scene) for scene in SCENES]
    scene_results = await asyncio.gather(*tasks, return_exceptions=False)

    total_elapsed = time.monotonic() - t_total_start

    # --- Análisis de créditos ---
    # Intentar leer créditos del perfil (si la API los expone)
    credits_used = await _check_credits_balance(client)

    # Métricas de resultado
    successful = [r for r in scene_results if r["success"]]
    failed = [r for r in scene_results if not r["success"]]
    avg_latency = sum(r["elapsed_s"] for r in scene_results) / len(scene_results)

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    report = {
        "experiment": "exp2_costo_video_completo",
        "scenes_attempted": len(SCENES),
        "scenes_succeeded": len(successful),
        "scenes_failed": len(failed),
        "total_elapsed_s": round(total_elapsed, 2),
        "avg_scene_latency_s": round(avg_latency, 2),
        "credits_info": credits_used,
        "scene_results": scene_results,
        "comparison": {
            "current_stack_usd": CURRENT_STACK_COST_4_SCENES["total"],
            "higgsfield_usd_estimated": None,  # completar manualmente
            "note": "Ver credits_info para calcular costo real. Plan base ~$15/mo = 200 créditos."
        },
    }

    report_path = OUTPUT_DIR / f"exp2_cost_report_{timestamp}.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    log.info(f"Reporte guardado: {report_path}")

    # --- Veredicto ---
    print("\n" + "=" * 60)
    print("VEREDICTO EXPERIMENTO 2")
    print("=" * 60)
    print(f"  Escenas generadas:     {len(successful)}/{len(SCENES)}")
    print(f"  Tiempo total:          {total_elapsed:.1f}s ({total_elapsed/60:.1f} min)")
    print(f"  Latencia promedio:     {avg_latency:.1f}s por escena")
    print(f"  Stack actual (4 esc):  ${CURRENT_STACK_COST_4_SCENES['total']:.2f}")
    print()
    if credits_used:
        print(f"  Créditos info:         {credits_used}")
    else:
        print("  Créditos: no disponibles via API — verificar manualmente en dashboard")
    print()
    print("Para calcular costo real:")
    print("  Plan Starter $15/mo = 200 créditos → $0.075/crédito")
    print("  Plan Pro     $39/mo = 600 créditos → $0.065/crédito")
    print("  Plan Business $99/mo = 2,000 créd  → $0.050/crédito")
    print()
    print("  → Revisar cuántos créditos consumió este experimento en tu dashboard:")
    print("     https://higgsfield.ai/dashboard")
    print("  → Dividir entre 4 escenas para obtener costo/escena")
    print("  → Comparar vs $0.45/escena de Seedance 1 Pro en Replicate")

    if failed:
        print(f"\n⚠️  {len(failed)} escenas fallaron:")
        for f in failed:
            print(f"   - {f['scene_id']}: {f['error']}")


async def _check_credits_balance(client) -> dict | None:
    """Intenta obtener balance de créditos si la API lo expone."""
    try:
        # Intentar endpoint de profile/credits si existe
        if hasattr(client, "get_credits"):
            return await client.get_credits()
        if hasattr(client, "profile"):
            return await client.profile()
    except Exception:
        pass
    return None


def _extract_url(result) -> str | None:
    if isinstance(result, str) and result.startswith("http"):
        return result
    if isinstance(result, dict):
        for key in ("output", "video_url", "url", "result"):
            if key in result and isinstance(result[key], str):
                return result[key]
    if hasattr(result, "output"):
        v = result.output
        if isinstance(v, str):
            return v
        if isinstance(v, list) and v:
            return v[0]
    if hasattr(result, "url"):
        return result.url
    return None


if __name__ == "__main__":
    asyncio.run(run_experiment())
