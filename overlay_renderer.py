"""overlay_renderer.py — FFmpeg drawtext renderer for OverlayItem lists.

Takes a list of OverlayItem objects and burns them into a video via a single
FFmpeg filter_complex chain.  Uses `enable='between(t,start,end)'` for timing.

Rendering is isolated: if FFmpeg fails, the original input video is returned
unchanged (no crash, no empty output).

Font detection re-uses brand_style._detect_font() so the same font applies
everywhere.
"""
from __future__ import annotations

import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from brand_style import _detect_font, escape_drawtext_text
from overlay_model import OverlayItem
from safe_zones import SafeZone, get_safe_zone

logger = logging.getLogger(__name__)

# ── Style catalogue ────────────────────────────────────────────────────────────

OVERLAY_STYLES: Dict[str, Dict] = {
    "tiktok_bold": {
        "fontcolor": "white",
        "bordercolor": "black",
        "borderw": 4,
        "shadowcolor": "0x000000@0.6",
        "shadowx": 2,
        "shadowy": 2,
        "box": 0,
        "boxcolor": "0x000000@0.0",
        "boxborderw": 0,
    },
    "news_clean": {
        "fontcolor": "white",
        "bordercolor": "0x00000000",
        "borderw": 0,
        "shadowcolor": "0x000000@0.0",
        "shadowx": 0,
        "shadowy": 0,
        "box": 1,
        "boxcolor": "0x000000@0.55",
        "boxborderw": 8,
    },
    "cinematic": {
        "fontcolor": "white",
        "bordercolor": "0x00000000",
        "borderw": 0,
        "shadowcolor": "0x000000@0.75",
        "shadowx": 3,
        "shadowy": 3,
        "box": 0,
        "boxcolor": "0x000000@0.0",
        "boxborderw": 0,
    },
    "minimal": {
        "fontcolor": "white",
        "bordercolor": "0x00000000",
        "borderw": 0,
        "shadowcolor": "0x000000@0.0",
        "shadowx": 0,
        "shadowy": 0,
        "box": 0,
        "boxcolor": "0x000000@0.0",
        "boxborderw": 0,
    },
    "urgent": {
        "fontcolor": "white",
        "bordercolor": "0x00000000",
        "borderw": 0,
        "shadowcolor": "0x000000@0.0",
        "shadowx": 0,
        "shadowy": 0,
        "box": 1,
        "boxcolor": "0xCC0000@0.90",
        "boxborderw": 10,
    },
    "tiktok_kinetic": {
        "fontcolor": "white",
        "bordercolor": "black",
        "borderw": 5,
        "shadowcolor": "0x000000@0.6",
        "shadowx": 2,
        "shadowy": 2,
        "box": 0,
        "boxcolor": "0x000000@0.0",
        "boxborderw": 0,
        "animate": True,
    },
}

_DEFAULT_FONT_FALLBACK = "/System/Library/Fonts/Supplemental/Arial.ttf"


def _resolve_font(font_path: Optional[str] = None) -> str:
    if font_path and Path(font_path).exists():
        return font_path
    detected = _detect_font()
    if detected:
        return detected
    return _DEFAULT_FONT_FALLBACK


def _ffmpeg_bin() -> str:
    """Prefer ffmpeg-full (has drawtext/libfreetype); fall back to PATH ffmpeg."""
    candidate = "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"
    if Path(candidate).exists():
        return candidate
    import shutil
    return shutil.which("ffmpeg") or "ffmpeg"


# ── Filter builder ─────────────────────────────────────────────────────────────

def build_drawtext_filter(
    overlay: OverlayItem,
    safe_zone: SafeZone,
    font_path: str,
    style_override: Optional[Dict] = None,
) -> str:
    """Build a single FFmpeg drawtext filter string for one OverlayItem.

    Returns an empty string if overlay has no text.
    """
    text = (overlay.text or "").strip()
    if not text:
        return ""

    style_name = overlay.style if overlay.style in OVERLAY_STYLES else "tiktok_bold"
    style_cfg = dict(OVERLAY_STYLES[style_name])
    if style_override:
        style_cfg.update(style_override)

    safe_text = escape_drawtext_text(text)
    font_size = max(12, overlay.font_size)

    # x position — always centred within safe usable area
    x_expr = safe_zone.x_centered()

    # y position — derived from safe zone
    y_px = safe_zone.y_for_position(overlay.position, font_size=font_size)
    y_expr = str(y_px)

    # Timing gate
    start = max(0.0, overlay.start_time)
    end = max(start + 0.05, overlay.end_time)
    enable_expr = f"between(t\\,{start:.3f}\\,{end:.3f})"

    # Escape single quotes in font path (FFmpeg filter syntax)
    safe_font = font_path.replace("'", "'\\''")
    parts = [
        f"drawtext=fontfile='{safe_font}'",
        f"text='{safe_text}'",
        f"fontsize={font_size}",
        f"fontcolor={style_cfg['fontcolor']}",
        f"x={x_expr}",
        f"y={y_expr}",
        f"enable='{enable_expr}'",
    ]

    if style_cfg.get("borderw", 0) > 0:
        parts.append(f"bordercolor={style_cfg['bordercolor']}")
        parts.append(f"borderw={style_cfg['borderw']}")

    if style_cfg.get("shadowx", 0) != 0 or style_cfg.get("shadowy", 0) != 0:
        parts.append(f"shadowcolor={style_cfg['shadowcolor']}")
        parts.append(f"shadowx={style_cfg['shadowx']}")
        parts.append(f"shadowy={style_cfg['shadowy']}")

    if style_cfg.get("box", 0):
        parts.append(f"box=1")
        parts.append(f"boxcolor={style_cfg['boxcolor']}")
        parts.append(f"boxborderw={style_cfg['boxborderw']}")

    if style_cfg.get("animate"):
        # fade-in 150ms desde el inicio del overlay
        parts.append(
            f"alpha='if(lt(t\\,{start:.3f}+0.15)\\,(t-{start:.3f})/0.15\\,1)'"
        )

    return ":".join(parts)


# ── Main renderer ──────────────────────────────────────────────────────────────

def render_overlays(
    input_path: str,
    overlays: List[OverlayItem],
    output_path: str,
    width: int = 1080,
    height: int = 1920,
    platform: str = "tiktok",
    aspect_ratio: str = "9:16",
    font_path: Optional[str] = None,
    ffmpeg_bin: Optional[str] = None,
    timeout: int = 300,
) -> str:
    """Burn overlays into `input_path` and write to `output_path`.

    Returns `output_path` on success.
    Returns `input_path` unchanged if no overlays or FFmpeg fails (isolation).

    `overlays` are sorted by (scene_index, start_time) inside the function;
    the caller does not need to pre-sort.
    """
    active = [o for o in overlays if (o.text or "").strip()]
    if not active:
        logger.debug("render_overlays: no text overlays — copying input to output")
        import shutil
        shutil.copy2(input_path, output_path)
        return output_path

    font = _resolve_font(font_path)
    bin_ = ffmpeg_bin or _ffmpeg_bin()
    safe_zone = get_safe_zone(platform=platform, aspect_ratio=aspect_ratio,
                              canvas_width=width, canvas_height=height)

    # Sort: scene_index ASC, start_time ASC
    sorted_overlays = sorted(active, key=lambda o: (o.scene_index, o.start_time))

    filters: List[str] = []
    for ov in sorted_overlays:
        f = build_drawtext_filter(ov, safe_zone, font)
        if f:
            filters.append(f)

    if not filters:
        import shutil
        shutil.copy2(input_path, output_path)
        return output_path

    # Chain all drawtext filters with comma separator
    filter_str = ",".join(filters)

    cmd = [
        bin_, "-y",
        "-i", input_path,
        "-vf", filter_str,
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "18",
        "-c:a", "copy",
        output_path,
    ]

    try:
        result = subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        logger.info(f"render_overlays: wrote {len(filters)} overlay(s) → {output_path}")
        return output_path
    except subprocess.CalledProcessError as exc:
        logger.error(
            f"render_overlays FFmpeg failed (rc={exc.returncode}): {exc.stderr[-400:]}"
        )
        return input_path
    except subprocess.TimeoutExpired:
        logger.error(f"render_overlays timed out after {timeout}s")
        return input_path
    except Exception as exc:
        logger.error(f"render_overlays unexpected error: {exc}")
        return input_path


def render_scene_overlays(
    input_path: str,
    scene_overlays: List[OverlayItem],
    output_path: str,
    width: int = 1080,
    height: int = 1920,
    platform: str = "tiktok",
    aspect_ratio: str = "9:16",
    font_path: Optional[str] = None,
    ffmpeg_bin: Optional[str] = None,
) -> str:
    """Convenience wrapper: render overlays for a single scene clip.

    Scene-level overlays have start/end times relative to the clip (not the
    full video), so they can be passed directly to render_overlays.
    """
    return render_overlays(
        input_path=input_path,
        overlays=scene_overlays,
        output_path=output_path,
        width=width,
        height=height,
        platform=platform,
        aspect_ratio=aspect_ratio,
        font_path=font_path,
        ffmpeg_bin=ffmpeg_bin,
    )
