"""Experimento 1 — Seedance 2.0 con audio nativo en español.

Prueba si Higgsfield Seedance 2.0 puede reemplazar el binomio
Seedance 1 Pro (video) + MiniMax TTS (audio) + Wav2Lip (lip-sync)
del pipeline actual en un solo pass.

Requiere:
  pip install higgsfield-client
  HF_KEY=<tu_api_key> en .env  (o export HF_KEY=...)

Cómo obtener HF_KEY:
  1. Crea cuenta en https://higgsfield.ai
  2. Settings → API Keys → Create Key

Uso:
  python experiments/higgsfield_exp1_seedance2_audio.py

Salida: experiments/output/exp1_seedance2_<timestamp>.mp4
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

# Cargar .env desde el main repo (igual que el resto del pipeline)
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
log = logging.getLogger("exp1")

OUTPUT_DIR = ROOT / "experiments" / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Ancla de caricatura real del pipeline
ANCHOR_IMAGE_URL = "https://replicate.delivery/xezq/eVfsNi2LGYthGEfet4Pmv5UF5IQd2Aozvcyy1h7abdmNNVXaB/tmp3eki3ajr.webp"

# Guión de noticia de prueba — típico de NewsViral PRO
TEST_NARRATION = (
    "En Cancún, el municipio anunció hoy la instalación de cincuenta nuevas cámaras "
    "de vigilancia en el centro histórico. La medida busca reducir los índices de "
    "inseguridad que han preocupado a los vecinos durante los últimos meses. "
    "Las autoridades esperan que el sistema esté operativo antes de que termine el año."
)

# Motion prompt para la escena — mismo estilo que replicate_orchestrator.py
MOTION_PROMPT = (
    "News anchor speaking to camera, slight head movement, natural blinking, "
    "professional broadcast lighting, subtle background depth of field, "
    "smooth camera hold, talking head format"
)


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

    log.info("=== EXPERIMENTO 1: Seedance 2.0 Audio Nativo ===")
    log.info("Ancla: don_polibruh (caricatura documental)")
    log.info(f"Guión ({len(TEST_NARRATION)} chars): {TEST_NARRATION[:80]}...")

    client = AsyncClient()

    # --- Llamada principal: imagen → video + audio en un solo pass ---
    log.info("Enviando a Higgsfield Seedance 2.0...")
    t_start = time.monotonic()

    result = None
    try:
        result = await client.subscribe_async(
            model="seedance-2",
            prompt=MOTION_PROMPT,
            image_url=ANCHOR_IMAGE_URL,
            # Seedance 2.0 acepta narración de voz directamente
            # El campo exacto puede variar — probamos las variantes conocidas:
            narration=TEST_NARRATION,
            duration=8,
            resolution="1080p",
            aspect_ratio="16:9",
        )
    except TypeError:
        # Si 'narration' no es un param válido, intentar sin audio
        log.warning("Campo 'narration' rechazado — probando sin audio nativo...")
        result = await client.subscribe_async(
            model="seedance-2",
            prompt=MOTION_PROMPT,
            image_url=ANCHOR_IMAGE_URL,
            duration=8,
            resolution="1080p",
            aspect_ratio="16:9",
        )

    elapsed = time.monotonic() - t_start
    log.info(f"Completado en {elapsed:.1f}s ({elapsed/60:.1f} min)")

    # --- Guardar resultado ---
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    report: dict = {
        "experiment": "exp1_seedance2_audio",
        "model": "seedance-2",
        "anchor": "don_polibruh",
        "narration_chars": len(TEST_NARRATION),
        "elapsed_seconds": round(elapsed, 2),
        "result_type": type(result).__name__,
        "result_preview": str(result)[:500],
        "has_audio": False,
        "video_url": None,
    }

    if result is None:
        log.error("Resultado vacío — revisar API key o estado de la cuenta")
    elif hasattr(result, "status") and result.status == "NSFW":
        log.warning("Moderado como NSFW — la caricatura o el prompt disparó el filtro")
        report["status"] = "nsfw_blocked"
    else:
        video_url = _extract_url(result)
        if video_url:
            report["video_url"] = video_url
            out_path = OUTPUT_DIR / f"exp1_seedance2_{timestamp}.mp4"
            await _download_video(video_url, out_path)
            log.info(f"Video guardado: {out_path}")

            # ¿Tiene audio?
            has_audio = await _check_has_audio(out_path)
            report["has_audio"] = has_audio
            log.info(f"¿Audio nativo en el MP4? {'SÍ ✓' if has_audio else 'NO ✗'}")
        else:
            log.warning(f"No se pudo extraer URL del resultado: {result}")

    # Guardar reporte JSON
    report_path = OUTPUT_DIR / f"exp1_report_{timestamp}.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    log.info(f"Reporte guardado: {report_path}")

    # --- Veredicto ---
    print("\n" + "=" * 60)
    print("VEREDICTO EXPERIMENTO 1")
    print("=" * 60)
    print(f"  Latencia:        {elapsed:.1f}s")
    print(f"  Audio nativo:    {'SÍ — candidato a reemplazar TTS+Wav2Lip' if report['has_audio'] else 'NO — solo video, TTS sigue siendo necesario'}")
    print(f"  Video generado:  {'SÍ' if report.get('video_url') else 'NO'}")
    if report.get("video_url"):
        print(f"  URL:             {report['video_url']}")
    print("\nSiguiente paso:")
    if report["has_audio"]:
        print("  → Revisar calidad de voz en español y lip-sync en caricatura")
        print("  → Si OK: proceder con Exp 2 (costo completo por video)")
    else:
        print("  → Seedance 2.0 en Higgsfield no incluye audio nativo vía API")
        print("  → Mantener pipeline TTS separado, evaluar solo mejora de video")


def _extract_url(result) -> str | None:
    """Extrae URL del video del resultado — maneja distintos formatos de respuesta."""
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


async def _download_video(url: str, path: Path) -> None:
    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.get(url)
        r.raise_for_status()
        path.write_bytes(r.content)


async def _check_has_audio(path: Path) -> bool:
    """Usa ffprobe para detectar si el MP4 tiene stream de audio."""
    proc = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_streams", str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await proc.communicate()
    try:
        data = json.loads(stdout)
        return any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    except Exception:
        return False


if __name__ == "__main__":
    asyncio.run(run_experiment())
