"""subtitle_generator.py — Generate overlays from scene voiceover text.

Does NOT use Whisper.  Timing is estimated from word count at a configurable
speech rate (default 2.5 words/second, ~150 wpm, typical Spanish news pace).
Each subtitle segment is clamped to [MIN_DURATION, MAX_DURATION] seconds.

Generates five overlay types:
  subtitle        — narration split into short on-screen lines
  on_screen_text  — per-scene label from scene.on_screen_text
  cta             — call-to-action on the last scene
  source_label    — news attribution (e.g. "Fuente: El Universal")
"""
from __future__ import annotations

import re
from typing import List, Optional

from overlay_model import OverlayItem

# ── Constants ─────────────────────────────────────────────────────────────────

WORDS_PER_SECOND = 2.5          # average Spanish news narration rate
MAX_WORDS_PER_SUBTITLE = 7      # max words on screen at once
MIN_SUBTITLE_DURATION = 0.8     # seconds — shorter feels like flash
MAX_SUBTITLE_DURATION = 3.5     # seconds — longer feels boring
DEFAULT_SUBTITLE_STYLE = "tiktok_bold"
DEFAULT_ON_SCREEN_STYLE = "news_clean"
DEFAULT_CTA_STYLE = "tiktok_bold"
DEFAULT_SOURCE_STYLE = "news_clean"


# ── Text segmentation ─────────────────────────────────────────────────────────

def segment_text(text: str, max_words: int = MAX_WORDS_PER_SUBTITLE) -> List[str]:
    """Split text into subtitle-sized chunks of at most `max_words` words.

    Tries to break at sentence boundaries first (. ! ?) then at commas,
    then at word count.  Never returns empty strings.
    """
    text = text.strip()
    if not text:
        return []

    # Split into sentences first (keep punctuation attached)
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks: List[str] = []

    for sentence in sentences:
        words = sentence.split()
        if not words:
            continue
        if len(words) <= max_words:
            chunks.append(sentence)
            continue
        # Sentence too long — try to break at commas
        comma_parts = re.split(r",\s*", sentence)
        buffer: List[str] = []
        for part in comma_parts:
            part_words = part.split()
            if len(buffer) + len(part_words) > max_words and buffer:
                chunks.append(" ".join(buffer))
                buffer = part_words
            else:
                buffer.extend(part_words)
        if buffer:
            chunks.append(" ".join(buffer))

    # Final pass: any chunk still over max_words → hard split
    result: List[str] = []
    for chunk in chunks:
        words = chunk.split()
        for i in range(0, len(words), max_words):
            result.append(" ".join(words[i: i + max_words]))

    return [c for c in result if c.strip()]


def _clamp_duration(d: float) -> float:
    return max(MIN_SUBTITLE_DURATION, min(MAX_SUBTITLE_DURATION, d))


def estimate_timings(
    chunks: List[str],
    total_duration: float,
    words_per_second: float = WORDS_PER_SECOND,
) -> List[tuple]:
    """Return [(start, end), ...] for each chunk, respecting total_duration.

    Strategy:
    1. Estimate raw duration = word_count / words_per_second for each chunk.
    2. Clamp each to [MIN, MAX].
    3. If sum > total_duration, scale down proportionally.
    4. Centre the block in the available duration with even gaps.
    """
    if not chunks or total_duration <= 0:
        return []

    raw: List[float] = []
    for chunk in chunks:
        words = len(chunk.split())
        raw.append(words / words_per_second)

    clamped = [_clamp_duration(d) for d in raw]
    total_raw = sum(clamped)

    # Scale down if we overflow the scene
    if total_raw > total_duration * 0.95:
        scale = (total_duration * 0.95) / total_raw
        clamped = [d * scale for d in clamped]
        # Re-clamp lower bound
        clamped = [max(0.4, d) for d in clamped]

    # Build timings with a tiny inter-subtitle gap (0.05 s)
    GAP = 0.05
    timings: List[tuple] = []
    t = 0.1   # small lead-in
    for duration in clamped:
        end = min(t + duration, total_duration - 0.05)
        timings.append((round(t, 3), round(end, 3)))
        t = end + GAP

    return timings


# ── Overlay generators ────────────────────────────────────────────────────────

def generate_subtitles(
    voiceover_text: str,
    scene_id: str,
    scene_index: int,
    duration_secs: float,
    style: str = DEFAULT_SUBTITLE_STYLE,
    max_words: int = MAX_WORDS_PER_SUBTITLE,
) -> List[OverlayItem]:
    """Generate subtitle OverlayItem list from raw voiceover text."""
    if not voiceover_text or not voiceover_text.strip():
        return []

    chunks = segment_text(voiceover_text, max_words=max_words)
    if not chunks:
        return []

    timings = estimate_timings(chunks, duration_secs)
    items: List[OverlayItem] = []
    for i, (chunk, (start, end)) in enumerate(zip(chunks, timings)):
        items.append(OverlayItem(
            scene_id=scene_id,
            scene_index=scene_index,
            type="subtitle",
            text=chunk,
            start_time=start,
            end_time=end,
            position="bottom_safe",
            style=style,
            font_size=64,
            max_width_pct=0.82,
            safe_zone=True,
            background="none",
        ))
    return items


def generate_on_screen_text_overlay(
    on_screen_text: str,
    scene_id: str,
    scene_index: int,
    duration_secs: float,
    has_subtitles: bool = True,
    style: str = DEFAULT_ON_SCREEN_STYLE,
) -> Optional[OverlayItem]:
    """Generate an on_screen_text overlay for a scene.

    Placed at top_safe if subtitles are also present (avoid collision at bottom).
    Duration: 1.5–3.0 s at scene start.
    """
    text = (on_screen_text or "").strip()
    if not text:
        return None
    end_time = min(3.0, max(1.5, duration_secs * 0.4))
    position = "top_safe" if has_subtitles else "center"
    return OverlayItem(
        scene_id=scene_id,
        scene_index=scene_index,
        type="on_screen_text",
        text=text,
        start_time=0.0,
        end_time=round(end_time, 2),
        position=position,
        style=style,
        font_size=54,
        max_width_pct=0.82,
        safe_zone=True,
        background="box",
    )


def generate_cta_overlay(
    cta_text: str,
    last_scene_id: str,
    last_scene_index: int,
    last_scene_duration: float,
    style: str = DEFAULT_CTA_STYLE,
) -> Optional[OverlayItem]:
    """Generate a CTA overlay for the last scene."""
    text = (cta_text or "").strip()
    if not text:
        return None
    word_count = len(text.split())
    if word_count > 10:
        text = " ".join(text.split()[:10])
    # Appears in the last 2 seconds of the last scene
    start_time = max(0.0, last_scene_duration - 2.0)
    return OverlayItem(
        scene_id=last_scene_id,
        scene_index=last_scene_index,
        type="cta",
        text=text,
        start_time=round(start_time, 2),
        end_time=round(last_scene_duration - 0.1, 2),
        position="center",
        style=style,
        font_size=62,
        max_width_pct=0.80,
        safe_zone=True,
        background="pill",
    )


def generate_source_label(
    source: str,
    first_scene_id: str,
    first_scene_index: int,
    style: str = DEFAULT_SOURCE_STYLE,
    duration_secs: float = 4.0,
) -> Optional[OverlayItem]:
    """Generate a source attribution overlay for the first scene."""
    text = (source or "").strip()
    if not text:
        return None
    label = f"Fuente: {text}" if not text.lower().startswith("fuente") else text
    end_time = min(5.0, max(3.0, duration_secs * 0.5))
    return OverlayItem(
        scene_id=first_scene_id,
        scene_index=first_scene_index,
        type="source_label",
        text=label,
        start_time=0.5,
        end_time=round(end_time, 2),
        position="top_safe",
        style=style,
        font_size=36,
        max_width_pct=0.60,
        safe_zone=True,
        background="box",
    )


def generate_hook_words(
    hook_text: str,
    scene_id: str,
    scene_index: int,
    duration_secs: float,
    style: str = "tiktok_kinetic",
) -> List[OverlayItem]:
    """Revela el gancho palabra por palabra (texto acumulado), centrado.

    Cada palabra aparece en orden; el bloque acumulado se mantiene hasta el
    final de la ventana del gancho (máx 0.4×duración o 3s).
    """
    words = (hook_text or "").strip().upper().split()
    if not words:
        return []

    window = min(3.0, max(1.5, duration_secs * 0.4))
    end = window
    step = window / len(words)

    items = []
    for i, _ in enumerate(words):
        start = round(i * step, 3)
        items.append(OverlayItem(
            scene_id=scene_id,
            scene_index=scene_index,
            type="on_screen_text",
            text=" ".join(words[: i + 1]),
            start_time=start,
            end_time=round(end, 3),
            position="center",
            style=style,
            font_size=72,
            max_width_pct=0.82,
            safe_zone=True,
            background="none",
        ))
    return items


# ── Full job overlay generation ───────────────────────────────────────────────

def generate_overlays_for_job(
    scenes_dict: dict,           # state.json scenes {scene_id: scene_dict}
    cta_text: str = "",
    show_source_label: bool = True,
    source_label_text: str = "",
    subtitle_style: str = DEFAULT_SUBTITLE_STYLE,
    generate_subtitles_flag: bool = True,
) -> List[OverlayItem]:
    """Generate the full overlay list for all scenes of a job.

    Returns overlays sorted by (scene_index, start_time).
    """
    from scene_model import SceneState

    scene_items = sorted(
        scenes_dict.values(),
        key=lambda s: s.get("scene_index", 0),
    )
    if not scene_items:
        return []

    all_overlays: List[OverlayItem] = []

    for sdict in scene_items:
        scene = SceneState.from_dict(sdict)
        duration = float(scene.duration_secs_actual or scene.duration_secs_configured or 8)

        # Subtitles
        subtitles: List[OverlayItem] = []
        if generate_subtitles_flag and scene.voiceover_text:
            subtitles = generate_subtitles(
                scene.voiceover_text,
                scene.scene_id,
                scene.scene_index,
                duration,
                style=subtitle_style,
            )
            all_overlays.extend(subtitles)

        # On-screen text
        if scene.on_screen_text:
            if scene.scene_index == 0:
                all_overlays.extend(
                    generate_hook_words(scene.on_screen_text, scene.scene_id, scene.scene_index, duration)
                )
            else:
                ost = generate_on_screen_text_overlay(
                    scene.on_screen_text,
                    scene.scene_id,
                    scene.scene_index,
                    duration,
                    has_subtitles=bool(subtitles),
                )
                if ost:
                    all_overlays.append(ost)

    # Source label (first scene)
    if show_source_label and source_label_text and scene_items:
        first = SceneState.from_dict(scene_items[0])
        dur = float(first.duration_secs_actual or first.duration_secs_configured or 8)
        label = generate_source_label(
            source_label_text, first.scene_id, first.scene_index, duration_secs=dur
        )
        if label:
            all_overlays.append(label)

    # CTA (last scene)
    if cta_text and scene_items:
        last = SceneState.from_dict(scene_items[-1])
        dur = float(last.duration_secs_actual or last.duration_secs_configured or 8)
        cta = generate_cta_overlay(
            cta_text, last.scene_id, last.scene_index, dur
        )
        if cta:
            all_overlays.append(cta)

    # Sort: scene_index ASC, then start_time ASC
    all_overlays.sort(key=lambda o: (o.scene_index, o.start_time))
    return all_overlays
