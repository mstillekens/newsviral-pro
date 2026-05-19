"""music_registry.py — Catalog and lookup of background music assets.

Tracks live in assets/music/{style}/*.{mp3,wav,aac,m4a}.
The registry is intentionally lenient: if no tracks exist for a given style
(or at all), it returns None and the audio mixer skips music gracefully.

All tracks must be owned, licensed, or royalty-free.
"""
from __future__ import annotations

import logging
import random
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

MUSIC_STYLES = {"news", "cinematic", "urgent", "emotional", "neutral"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".aac", ".m4a", ".ogg"}

# Files whose stem contains these markers are treated as placeholder assets.
# Checked as suffix (news_bed_test) or prefix (placeholder_music, test_track).
_TEST_MARKERS = ("_test", "_demo", "_placeholder", "_sample",
                 "test_", "demo_", "placeholder_", "sample_")


def is_test_asset(path: Path) -> bool:
    """Return True if the file is a test/placeholder asset (not production-ready)."""
    stem = path.stem.lower()
    return any(stem.endswith(m) or stem.startswith(m) for m in _TEST_MARKERS)

# Default assets root: <project_root>/assets/music/
_DEFAULT_MUSIC_ROOT = Path(__file__).parent / "assets" / "music"


def get_music_root(override: Optional[str] = None) -> Path:
    return Path(override) if override else _DEFAULT_MUSIC_ROOT


def list_tracks(style: str, music_root: Optional[str] = None) -> List[Path]:
    """Return all audio file paths for the given style. Empty list if none."""
    root = get_music_root(music_root) / style.lower()
    if not root.exists():
        return []
    return sorted(
        p for p in root.iterdir()
        if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS
    )


def pick_track(
    style: str,
    music_root: Optional[str] = None,
    seed: Optional[int] = None,
) -> Optional[Path]:
    """Pick one track for the given style.

    Falls back to neutral → any available style if the requested style has no
    tracks.  Returns None if no tracks exist anywhere.
    """
    tracks = list_tracks(style, music_root)
    if not tracks:
        # Try neutral fallback
        if style != "neutral":
            tracks = list_tracks("neutral", music_root)
    if not tracks:
        # Last resort: any style
        root = get_music_root(music_root)
        if root.exists():
            for alt in sorted(MUSIC_STYLES - {style, "neutral"}):
                tracks = list_tracks(alt, music_root)
                if tracks:
                    logger.warning(f"music_registry: no '{style}' tracks; using '{alt}' fallback")
                    break
    if not tracks:
        logger.debug(f"music_registry: no tracks found anywhere — music disabled")
        return None

    rng = random.Random(seed)
    chosen = rng.choice(tracks)
    if is_test_asset(chosen):
        logger.warning(
            f"music_registry: TEST ASSET selected ({chosen.name}). "
            "Replace with a licensed track before publishing."
        )
    else:
        logger.info(f"music_registry: picked {chosen.name} for style={style!r}")
    return chosen


def list_real_tracks(style: str, music_root: Optional[str] = None) -> List[Path]:
    """Return only non-test tracks for the given style."""
    return [p for p in list_tracks(style, music_root) if not is_test_asset(p)]


def has_real_tracks(music_root: Optional[str] = None) -> bool:
    """True if any non-test music tracks exist in any style."""
    return any(list_real_tracks(s, music_root) for s in MUSIC_STYLES)


def has_any_tracks(music_root: Optional[str] = None) -> bool:
    """True if any music tracks exist in any style."""
    return any(list_tracks(s, music_root) for s in MUSIC_STYLES)


class MusicRegistry:
    """Thin wrapper for dependency injection in tests."""

    def __init__(self, music_root: Optional[str] = None) -> None:
        self.music_root = music_root

    def pick(self, style: str, seed: Optional[int] = None) -> Optional[Path]:
        return pick_track(style, self.music_root, seed)

    def list(self, style: str) -> List[Path]:
        return list_tracks(style, self.music_root)

    def has_tracks(self) -> bool:
        return has_any_tracks(self.music_root)
