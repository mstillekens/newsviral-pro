"""Experimento 3 — Vibe Motion para motion graphics de noticias.

Prueba si Vibe Motion de Higgsfield puede generar lower-thirds,
titulares animados y branded overlays de calidad broadcast
para reemplazar el drawtext FFmpeg actual en brand_style.py.

NOTA: Vibe Motion es una herramienta web interactiva (chat-based)
que genera código de animación. Este experimento hace dos cosas:
  (a) Prueba la API de Vibe Motion si está disponible programáticamente
  (b) Si no hay API, genera los prompts optimizados listos para usar
      en https://higgsfield.ai/vibe-motion

Requiere:
  pip install higgsfield-client httpx
  HF_KEY en .env (para intentar la API)

Uso:
  python experiments/higgsfield_exp3_vibe_motion.py

Salida:
  - experiments/output/exp3_vibe_motion_<timestamp>.json
  - experiments/output/exp3_prompts.md  (prompts para uso manual)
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
log = logging.getLogger("exp3")

OUTPUT_DIR = ROOT / "experiments" / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Assets reales del pipeline
LOGO_PATH = ROOT / "assets" / "logo.png"
ANCHOR_URL = "https://replicate.delivery/xezq/eVfsNi2LGYthGEfet4Pmv5UF5IQd2Aozvcyy1h7abdmNNVXaB/tmp3eki3ajr.webp"

# Casos de uso que actualmente hace brand_style.py con FFmpeg drawtext
MOTION_GRAPHICS_CASES = [
    {
        "id": "lower_third_breaking",
        "description": "Lower third de ÚLTIMA HORA — reemplaza build_lower_third_filter()",
        "prompt": (
            "Create a broadcast news lower third animation for Mexican news channel 'Voz del Pueblo'. "
            "Style: dark green (#1B4332) background band, white bold text. "
            "TOP LINE: 'ÚLTIMA HORA' in red (#E8250D) caps, 18px, flashes in. "
            "BOTTOM LINE: 'Instalan 50 cámaras en centro de Cancún' slides in from left, white, 14px. "
            "Logo placeholder top-left. Duration 3 seconds. Smooth slide-in animation. "
            "Export as transparent WebM or compositable layer. "
            "Aspect: 16:9, lower 20% of frame only."
        ),
        "current_ffmpeg": "build_lower_third_filter() in brand_style.py — plain drawtext, no animation",
    },
    {
        "id": "masthead_bug",
        "description": "Bug (logo esquina) — reemplaza build_bug_filter()",
        "prompt": (
            "Create an animated news channel bug/logo for bottom-left corner. "
            "Channel: 'VOZ DEL PUEBLO'. Colors: dark green (#1B4332) background, white text. "
            "Small logo circle animates in with subtle pulse every 10 seconds. "
            "Semi-transparent background, 120x60px. Always visible during video. "
            "Smooth fade-in at start. Export as transparent overlay layer."
        ),
        "current_ffmpeg": "build_bug_filter() in brand_style.py — static drawtext box",
    },
    {
        "id": "tiktok_cover_title",
        "description": "Cover de TikTok con título — reemplaza build_tiktok_cover_cmd()",
        "prompt": (
            "Create a TikTok/Reels news video cover card. Vertical format 9:16 (1080x1920). "
            "Background: dark green gradient with noise texture. "
            "TOP: 'VOZ DEL PUEBLO' logo centered, white, animated scale-in. "
            "CENTER: Bold white headline 'Cancún instala 50 cámaras de vigilancia' "
            "with kinetic word-by-word reveal animation. "
            "BOTTOM: Red (#E8250D) breaking news ticker 'ÚLTIMA HORA'. "
            "Duration: 2 seconds, punchy entrance animations. "
            "Export: MP4 or transparent WebM for compositing."
        ),
        "current_ffmpeg": "build_tiktok_cover_cmd() — static FFmpeg text overlay",
    },
    {
        "id": "iris_card_looney",
        "description": "Iris card de transición — reemplaza iris_card en video_compositor.py",
        "prompt": (
            "Create an animated iris/wipe transition card for broadcast news. "
            "Style: circular iris wipe open from center, revealing dark green background. "
            "Channel logo appears centered as iris opens. Duration 0.8 seconds. "
            "Looney-Tunes-inspired but professional news aesthetic. "
            "Export as MP4 with matching background color for seamless composite."
        ),
        "current_ffmpeg": "iris card via FFmpeg filter — no real animation",
    },
    {
        "id": "data_card_stats",
        "description": "Card con datos/estadísticas — nuevo elemento para Template NowThis/AJ+",
        "prompt": (
            "Create an animated data card for news video in NowThis/AJ+ style. "
            "Show stat: '50 CÁMARAS' large bold white number, "
            "'nuevas en el centro histórico de Cancún' smaller subtitle. "
            "Animated counter from 0 to 50. Dark background, accent color green. "
            "Duration 2 seconds. Export compositable. 16:9."
        ),
        "current_ffmpeg": "NOT IMPLEMENTED — build_data_card_cmd() stub only",
    },
]


async def test_vibe_motion_api(client) -> dict:
    """Intenta llamar a Vibe Motion vía API — puede no estar disponible."""
    results = {}

    for case in MOTION_GRAPHICS_CASES[:2]:  # Solo 2 casos para no gastar créditos
        log.info(f"  Probando Vibe Motion API: {case['id']}...")
        try:
            result = await client.subscribe_async(
                model="vibe-motion",
                prompt=case["prompt"],
            )
            results[case["id"]] = {
                "success": True,
                "result": str(result)[:500],
                "url": _extract_url(result),
            }
            log.info(f"  ✓ {case['id']}: éxito")
        except Exception as e:
            results[case["id"]] = {
                "success": False,
                "error": str(e),
                "note": "Vibe Motion puede ser solo web UI por ahora",
            }
            log.warning(f"  ✗ {case['id']}: {e}")

    return results


def generate_manual_prompts_doc() -> str:
    """Genera documentación de prompts para uso manual en higgsfield.ai/vibe-motion."""
    lines = [
        "# Prompts Vibe Motion — NewsViral PRO",
        "",
        "Usa estos prompts en https://higgsfield.ai/vibe-motion",
        "Sube los assets desde `assets/logo.png` y `anchor_portraits/`",
        "",
        "## Assets a subir antes de empezar:",
        "- `assets/logo.png` — logo del canal",
        "- `anchor_portraits/don_polibruh.jpg` — ancla principal",
        "- `assets/logo_white.png` — versión blanca para fondos oscuros",
        "",
        "---",
        "",
    ]

    for case in MOTION_GRAPHICS_CASES:
        lines += [
            f"## {case['id']}",
            f"**Uso:** {case['description']}",
            f"**Reemplaza:** `{case['current_ffmpeg']}`",
            "",
            "**Prompt:**",
            "```",
            case["prompt"],
            "```",
            "",
            "**Cómo integrar el output:**",
            "1. Exportar como WebM transparente o MP4",
            "2. Colocar en `assets/channels/<channel_id>/overlays/`",
            "3. Usar en `video_compositor.py` via FFmpeg overlay filter:",
            f"   `ffmpeg ... -i {case['id']}.webm -filter_complex '[0][1]overlay=...'`",
            "",
            "---",
            "",
        ]

    return "\n".join(lines)


async def run_experiment() -> None:
    try:
        from higgsfield_client import AsyncClient  # type: ignore
    except ImportError:
        log.error("higgsfield-client no instalado. Ejecuta: pip install higgsfield-client")
        sys.exit(1)

    hf_key = os.getenv("HF_KEY") or os.getenv("HF_API_KEY")
    if not hf_key:
        log.warning("HF_KEY no encontrado — generando solo prompts para uso manual")
        _save_prompts_only()
        return

    log.info("=== EXPERIMENTO 3: Vibe Motion para Motion Graphics ===")
    log.info(f"Casos de uso: {len(MOTION_GRAPHICS_CASES)}")
    log.info("Probando API de Vibe Motion (puede ser solo web UI)...")

    client = AsyncClient()

    api_results = await test_vibe_motion_api(client)

    # Siempre generar los prompts manuales
    prompts_doc = generate_manual_prompts_doc()
    prompts_path = OUTPUT_DIR / "exp3_prompts.md"
    prompts_path.write_text(prompts_doc, encoding="utf-8")
    log.info(f"Prompts manuales guardados: {prompts_path}")

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    api_available = any(r.get("success") for r in api_results.values())

    report = {
        "experiment": "exp3_vibe_motion",
        "api_available": api_available,
        "api_results": api_results,
        "cases_documented": len(MOTION_GRAPHICS_CASES),
        "prompts_file": str(prompts_path),
        "recommendation": (
            "API disponible — integrar Vibe Motion al pipeline Channel Engine"
            if api_available else
            "Vibe Motion es solo UI web por ahora — usar prompts manuales para generar assets estáticos de overlay"
        ),
    }

    report_path = OUTPUT_DIR / f"exp3_vibe_motion_{timestamp}.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    log.info(f"Reporte guardado: {report_path}")

    # --- Veredicto ---
    print("\n" + "=" * 60)
    print("VEREDICTO EXPERIMENTO 3")
    print("=" * 60)
    print(f"  API programática: {'SÍ ✓' if api_available else 'NO — solo UI web'}")
    print(f"  Prompts listos:   {prompts_path}")
    print()
    if api_available:
        print("  → Vibe Motion tiene API → integrar en Channel Engine como")
        print("     generador de overlays por canal (YAML: overlay_style: vibe_motion)")
    else:
        print("  → Usar flujo manual:")
        print("     1. Abrir https://higgsfield.ai/vibe-motion")
        print("     2. Subir logo.png + anchor portrait")
        print(f"     3. Copiar prompts de {prompts_path}")
        print("     4. Exportar WebM transparente → guardar en assets/channels/<id>/overlays/")
        print("     5. FFmpeg overlay en video_compositor.py")
    print()
    print("  Casos cubiertos por los prompts:")
    for case in MOTION_GRAPHICS_CASES:
        print(f"    ✓ {case['id']} — {case['description']}")


def _save_prompts_only() -> None:
    prompts_doc = generate_manual_prompts_doc()
    prompts_path = OUTPUT_DIR / "exp3_prompts.md"
    prompts_path.write_text(prompts_doc, encoding="utf-8")
    print(f"\nPrompts guardados en: {prompts_path}")
    print("Úsalos en: https://higgsfield.ai/vibe-motion")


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
