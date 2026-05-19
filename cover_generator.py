"""TikTok cover generator — produces a proper static 9:16 thumbnail via FLUX.

The intro iris card is NOT a TikTok cover. A real TikTok cover must be:
- Static image (not a 2-second animation)
- Vertical 9:16 (1080×1920)
- Scroll-stopping: bold subject, close-up or medium shot, clean background
- Max 6 words of overlay text (added by FFmpeg after FLUX generation)
- Safe zones respected: 15% top (TikTok UI), 20% bottom (caption bar)
- No text baked into the FLUX image (we add it via drawtext instead)

Usage:
    gen = CoverGenerator()
    local_path = await gen.generate(news_item, anchor, style_variant, replicate_client)
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Optional

from brand_style import AnchorCharacter, BrandStyle, StyleVariant, escape_drawtext_text

logger = logging.getLogger(__name__)

# TikTok safe-zone guidance baked into every cover prompt.
_COVER_FLUX_SUFFIX = (
    "vertical portrait 9:16 composition, subject centered in middle 70% of frame, "
    "clean uncluttered background, no text no watermarks no logos, "
    "scroll-stopping thumbnail, high contrast, sharp focus on subject, "
    "TikTok cover format"
)


def build_cover_prompt(
    news_title: str,
    anchor: AnchorCharacter,
    style: StyleVariant,
    mode: str = "anchor_camera",
) -> str:
    """Build the FLUX image_prompt for the cover.

    anchor_camera / hybrid: show the anchor with an intense expression that
    teases the story. voiceover_only: abstract visual representation of the
    topic (no anchor).
    """
    if mode == "voiceover_only":
        return (
            f"dramatic scene representing '{news_title[:60]}', "
            f"{style.flux_suffix}, {_COVER_FLUX_SUFFIX}"
        )
    # anchor visible on cover
    return (
        f"{anchor.visual_description}, intense surprised expression looking at camera, "
        f"slight lean toward viewer, implied urgency without text, "
        f"{style.flux_suffix}, {_COVER_FLUX_SUFFIX}"
    )


def add_cover_text_overlay(
    image_path: str,
    cover_text: str,
    style: BrandStyle,
    output_path: str,
    ffmpeg_bin: str = "ffmpeg",
) -> str:
    """Overlay cover_text on a 9:16 image respecting TikTok safe zones.

    Text is placed in the safe zone: vertically centered between 20% and 80%
    of the frame height (avoids TikTok UI top bar and caption area at bottom).

    Returns output_path (or input if overlay fails).
    """
    if not style.font_path:
        logger.warning("Cover text overlay skipped: no font available")
        import shutil
        shutil.copy2(image_path, output_path)
        return output_path

    # Trim to max 6 words
    words = cover_text.strip().split()
    text = " ".join(words[:6]).upper()
    safe_text = escape_drawtext_text(text)

    # In a 1080×1920 frame:
    # - safe top: 0.20 × 1920 = 384px
    # - safe bottom: 0.80 × 1920 = 1536px → center of safe zone ≈ 960px
    # Place text at ~65% height (below center, above caption bar) for visual weight.
    text_y = int(1920 * 0.62)
    font_size = 88  # ~8% of frame width — legible at thumb size

    cmd = [
        ffmpeg_bin, "-y",
        "-i", image_path,
        "-vf", (
            # Semi-transparent dark band behind text for legibility
            f"drawbox=x=0:y={text_y - 20}:w=iw:h=140:color=0x000000@0.45:t=fill,"
            f"drawtext=fontfile='{style.font_path}':"
            f"text='{safe_text}':"
            f"x=(w-text_w)/2:y={text_y}:"
            f"fontsize={font_size}:fontcolor=white:"
            f"borderw=3:bordercolor=black"
        ),
        "-frames:v", "1",
        output_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=60)
        logger.info(f"📸 Cover text overlay applied: {output_path}")
    except subprocess.CalledProcessError as e:
        logger.warning(f"Cover overlay failed: {e.stderr.decode()[-300:]}")
        import shutil
        shutil.copy2(image_path, output_path)
    return output_path


class CoverGenerator:
    """Async cover image generator using the Replicate FLUX client.

    Designed to run in parallel with scene generation so it adds zero
    wall-clock time when used correctly.
    """

    def __init__(self, output_dir: Path = Path("replicate_outputs")):
        self.output_dir = output_dir
        self.output_dir.mkdir(exist_ok=True)

    async def generate_url(
        self,
        news_title: str,
        anchor: AnchorCharacter,
        style: StyleVariant,
        narrative_mode: str,
        replicate_client,
        rate_limiter=None,
    ) -> Optional[str]:
        """Generate a 9:16 cover image and return its Replicate URL.

        Returns None on failure so callers can treat missing cover gracefully.
        """
        import asyncio

        prompt = build_cover_prompt(news_title, anchor, style, narrative_mode)
        if rate_limiter:
            await rate_limiter.acquire()

        logger.info(f"📸 Generating TikTok cover (FLUX)...")
        try:
            output = await asyncio.wait_for(
                asyncio.to_thread(
                    replicate_client.run,
                    "black-forest-labs/flux-pro",
                    input={
                        "prompt": prompt[:500],
                        "guidance": 3.5,
                        "num_inference_steps": 50,
                        "aspect_ratio": "9:16",
                    },
                ),
                timeout=15 * 60,
            )
            url = str(output)
            logger.info(f"✅ Cover URL ready: {url[:80]}")
            return url
        except Exception as e:
            logger.warning(f"Cover generation failed (non-fatal): {e}")
            return None

    async def generate_and_save(
        self,
        news_title: str,
        anchor: AnchorCharacter,
        style: StyleVariant,
        narrative_mode: str,
        brand_style: BrandStyle,
        replicate_client,
        rate_limiter=None,
        cover_text: str = "",
        filename: str = "cover.jpg",
        ffmpeg_bin: str = "ffmpeg",
    ) -> Optional[str]:
        """Generate cover, download it, optionally overlay text.

        Returns local file path or None on failure.
        """
        import aiohttp
        import asyncio

        url = await self.generate_url(
            news_title, anchor, style, narrative_mode, replicate_client, rate_limiter
        )
        if not url:
            return None

        # Download
        raw_path = self.output_dir / f"cover_raw_{filename}"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=120)) as resp:
                    if resp.status != 200:
                        logger.warning(f"Cover download failed: HTTP {resp.status}")
                        return None
                    raw_path.write_bytes(await resp.read())
        except Exception as e:
            logger.warning(f"Cover download error: {e}")
            return None

        # Text overlay (optional)
        final_path = str(self.output_dir / filename)
        if cover_text and brand_style.font_path:
            add_cover_text_overlay(
                str(raw_path), cover_text, brand_style, final_path, ffmpeg_bin
            )
        else:
            import shutil
            shutil.copy2(str(raw_path), final_path)

        logger.info(f"✅ Cover saved: {final_path}")
        return final_path
