"""Smoke tests — corren ffmpeg DE VERDAD sobre inputs sintéticos para verificar
que los filtros del Motor de Estilo son válidos (no solo que la lógica mockeada
pasa). Sin Replicate, sin gastar créditos.

Cubre: Ken Burns (zoompan en stills), captions kinéticos (alpha fade-in del
estilo tiktok_kinetic), loudnorm unificado (-14/-1.5), y el overlay del cover.

Se saltan si no hay ffmpeg con drawtext/zoompan disponible.
"""
import logging
import shutil
import subprocess
from pathlib import Path

import pytest

from video_compositor import FFMPEG_BIN, VideoCompositor, _still_scene_filter
from overlay_renderer import build_drawtext_filter
from overlay_model import OverlayItem
from safe_zones import get_safe_zone
from brand_style import BrandStyle
from cover_generator import add_cover_text_overlay


def _have_ffmpeg_with_filters() -> bool:
    bin_ = FFMPEG_BIN
    if not bin_ or (not Path(bin_).exists() and not shutil.which(bin_)):
        return False
    try:
        out = subprocess.run(
            [bin_, "-hide_banner", "-filters"],
            capture_output=True, text=True, timeout=15,
        )
        return "drawtext" in out.stdout and "zoompan" in out.stdout
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _have_ffmpeg_with_filters(),
    reason="ffmpeg con drawtext/zoompan no disponible",
)


def _run(cmd, timeout=90):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


@pytest.fixture
def synth_png(tmp_path):
    p = tmp_path / "in.png"
    r = _run([FFMPEG_BIN, "-y", "-f", "lavfi",
              "-i", "color=c=teal:s=1080x1920", "-frames:v", "1", str(p)])
    assert r.returncode == 0, r.stderr[-500:]
    return p


@pytest.fixture
def font_path():
    f = BrandStyle().font_path
    if not f or not Path(f).exists():
        pytest.skip("no hay fuente disponible para drawtext")
    return f


def test_ken_burns_zoompan_filter_is_valid(synth_png, tmp_path):
    """El push lento de Ken Burns en stills (_still_scene_filter) debe ser ffmpeg válido."""
    out = tmp_path / "kb.mp4"
    vf = _still_scene_filter(0, 0, 2.0, 1080, 1920, 30)
    r = _run([FFMPEG_BIN, "-y", "-loop", "1", "-t", "2", "-i", str(synth_png),
              "-filter_complex", vf, "-map", "[v0]",
              "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)])
    assert r.returncode == 0, f"Ken Burns zoompan rechazado por ffmpeg:\n{r.stderr[-900:]}"
    assert out.exists() and out.stat().st_size > 0


def test_kinetic_caption_alpha_fadein_is_valid(synth_png, tmp_path, font_path):
    """El estilo tiktok_kinetic añade un alpha fade-in; verificar que drawtext lo acepta."""
    out = tmp_path / "cap.png"
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    ov = OverlayItem(scene_id="escena_1", scene_index=0, text="ESTO PASA AHORA",
                     start_time=0.0, end_time=2.0, position="center",
                     style="tiktok_kinetic", font_size=72)
    vf = build_drawtext_filter(ov, sz, font_path)
    assert "alpha=" in vf
    r = _run([FFMPEG_BIN, "-y", "-i", str(synth_png), "-vf", vf, "-frames:v", "1", str(out)])
    assert r.returncode == 0, f"caption kinético (alpha) rechazado por ffmpeg:\n{r.stderr[-900:]}"
    assert out.exists() and out.stat().st_size > 0


def test_unified_loudnorm_string_is_valid(tmp_path):
    """El helper _loudnorm() (-14/-1.5) debe ser un filtro de audio válido."""
    out = tmp_path / "ln.wav"
    c = VideoCompositor.__new__(VideoCompositor)  # bypass ffmpeg check
    c._lufs = -14.0
    c._tp = -1.5
    assert c._loudnorm() == "loudnorm=I=-14.0:TP=-1.5:LRA=11"
    r = _run([FFMPEG_BIN, "-y", "-f", "lavfi",
              "-i", "sine=frequency=440:duration=2", "-af", c._loudnorm(), str(out)])
    assert r.returncode == 0, f"loudnorm rechazado por ffmpeg:\n{r.stderr[-900:]}"


def test_cover_overlay_runs_real_ffmpeg(synth_png, tmp_path, font_path, caplog):
    """add_cover_text_overlay no debe caer al fallback de copia (= filtro válido)."""
    caplog.set_level(logging.WARNING)
    out = tmp_path / "cover.png"
    bs = BrandStyle.vertical()
    result = add_cover_text_overlay(
        str(synth_png), "37 NEGOCIOS CERRADOS", bs, str(out), ffmpeg_bin=FFMPEG_BIN
    )
    assert "Cover overlay failed" not in caplog.text, "el cover cayó al fallback de copia (filtro inválido)"
    assert Path(result).exists() and Path(result).stat().st_size > 0
