"""safe_zones.py — Platform-aware safe-zone margins for text overlays.

Returns pixel margins (top, bottom, left, right) and convenience y-coordinates
for common overlay positions.  All values are in pixels for the given canvas.

9:16 (1080×1920) TikTok reference:
  Top      : 0–230 px (profile, sound icon, text area)  → avoid top 12%
  Bottom   : 1536–1920 px (caption, like/comment/share) → avoid bottom 20%
  Right    : 900–1080 px (action buttons column)         → avoid right 17%
  Safe text area: x 50–860 px (left 80%), y 230–1536 px
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class SafeZone:
    """Pixel margins for a given canvas.  All values ≥ 0."""
    top_margin: int       # pixels from top to avoid
    bottom_margin: int    # pixels from bottom to avoid
    left_margin: int      # pixels from left to avoid
    right_margin: int     # pixels from right to avoid
    canvas_width: int
    canvas_height: int

    # --- derived convenience coords ---

    @property
    def usable_width(self) -> int:
        return self.canvas_width - self.left_margin - self.right_margin

    @property
    def usable_height(self) -> int:
        return self.canvas_height - self.top_margin - self.bottom_margin

    def y_for_position(self, position: str, font_size: int = 64, line_count: int = 1) -> int:
        """Return FFmpeg drawtext `y` pixel value for the given position name.

        Positions:
          bottom_safe  — just above bottom UI (subtitles)
          top_safe     — just below top UI
          center       — vertical centre of usable area
          lower_third  — lower 25% of canvas (classic newsroom)
          custom       — returns 0 (caller sets x/y manually)
        """
        text_block_h = font_size * line_count + 10
        if position == "bottom_safe":
            return self.canvas_height - self.bottom_margin - text_block_h - 24
        if position == "top_safe":
            return self.top_margin + 20
        if position == "center":
            # Centre within the usable area (respects top+bottom safe margins)
            usable_center = self.top_margin + self.usable_height // 2
            return usable_center - text_block_h // 2
        if position == "lower_third":
            y = int(self.canvas_height * 0.72)
            return min(y, self.canvas_height - self.bottom_margin - text_block_h - 24)
        return 0   # custom

    def x_centered(self) -> str:
        """FFmpeg drawtext x expression to centre text within usable width."""
        # (w - text_w) / 2 — standard FFmpeg centering expression
        return "(w-text_w)/2"

    def x_left(self) -> str:
        return str(self.left_margin + 20)


# ---------- Factory ----------

_PLATFORM_DEFAULTS: Dict[str, Dict[str, float]] = {
    # fractions of canvas dimension
    "tiktok_9_16":   {"top": 0.12, "bottom": 0.20, "left": 0.04, "right": 0.17},
    "reels_9_16":    {"top": 0.12, "bottom": 0.20, "left": 0.04, "right": 0.12},
    "shorts_9_16":   {"top": 0.10, "bottom": 0.18, "left": 0.04, "right": 0.08},
    "youtube_16_9":  {"top": 0.05, "bottom": 0.08, "left": 0.04, "right": 0.04},
    "generic_9_16":  {"top": 0.10, "bottom": 0.18, "left": 0.04, "right": 0.12},
    "generic_16_9":  {"top": 0.05, "bottom": 0.08, "left": 0.04, "right": 0.04},
}


def get_safe_zone(
    platform: str = "tiktok",
    aspect_ratio: str = "9:16",
    canvas_width: int = 1080,
    canvas_height: int = 1920,
) -> SafeZone:
    """Return safe-zone margins for the given platform + canvas.

    platform: "tiktok" | "reels" | "shorts" | "youtube" | "generic"
    aspect_ratio: "9:16" | "16:9"
    """
    ar_key = "9_16" if aspect_ratio in ("9:16", "vertical") else "16_9"
    profile_key = f"{platform}_{ar_key}"
    fracs = _PLATFORM_DEFAULTS.get(
        profile_key,
        _PLATFORM_DEFAULTS.get(f"generic_{ar_key}", _PLATFORM_DEFAULTS["generic_9_16"])
    )
    return SafeZone(
        top_margin=int(canvas_height * fracs["top"]),
        bottom_margin=int(canvas_height * fracs["bottom"]),
        left_margin=int(canvas_width * fracs["left"]),
        right_margin=int(canvas_width * fracs["right"]),
        canvas_width=canvas_width,
        canvas_height=canvas_height,
    )


def violates_safe_zone(y: int, font_size: int, line_count: int, sz: "SafeZone") -> bool:
    """True si un bloque de texto en `y` pisa la zona UI superior o inferior."""
    text_block_h = font_size * line_count + 10
    top_limit = sz.top_margin
    bottom_limit = sz.canvas_height - sz.bottom_margin
    return y < top_limit or (y + text_block_h) > bottom_limit
