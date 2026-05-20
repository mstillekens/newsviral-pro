"""Narration tag processing for ElevenLabs eleven_v3 audio tags.

ElevenLabs v3 supports inline SSML-style tags that control emphasis, pauses,
and expression:
  - [emphasis]word[/emphasis] → tonal emphasis on a word
  - [pause:0.4]               → 400ms pause at that position
  - [serious], [dramatic], etc. → global expression tag for the whole utterance

ScriptWriter produces audio_script with:
  - *word* markers → converted to [emphasis]word[/emphasis]
  - [pause:X] tags → preserved as-is (already in EL format)
  - audio_tags list → prepended to the utterance as a global expression tag

This module converts the ScriptWriter format into ElevenLabs-ready text.

Backward compatibility: if a scene still has `emotion` (legacy schema), the
caller can map it to audio_tags using EMOTION_TO_AUDIO_TAGS before calling
apply_audio_tags.
"""
from __future__ import annotations

import re
from typing import List, Optional

# ---------------------------------------------------------------------------
# Mapping from legacy ScriptWriter emotion field → audio_tags list
# ---------------------------------------------------------------------------

EMOTION_TO_AUDIO_TAGS: dict[str, List[str]] = {
    "neutral":   [],
    "auto":      [],
    "happy":     ["upbeat"],
    "sad":       ["solemn"],
    "excited":   ["energetic"],
    "angry":     ["dramatic"],
    "fearful":   ["tense"],
    "disgusted": ["disdainful"],
    "surprised": ["surprised"],
    "calm":      [],
    "fluent":    [],
}


def emotion_to_audio_tags(emotion: str) -> List[str]:
    """Convert a legacy MiniMax emotion string to an audio_tags list.

    Falls back to [] for unknown values — never raises.
    """
    return EMOTION_TO_AUDIO_TAGS.get(emotion.lower(), [])


# ---------------------------------------------------------------------------
# Core: apply_audio_tags
# ---------------------------------------------------------------------------

def apply_audio_tags(audio_script: str, audio_tags: Optional[List[str]] = None) -> str:
    """Transform a ScriptWriter audio_script into ElevenLabs-ready text.

    Steps applied in order:
    1. Convert *word* → [emphasis]word[/emphasis]  (inline emphasis markers)
    2. Preserve [pause:X] tags unchanged            (already EL format)
    3. Prepend audio_tags as global expression tag  (first tag in the list wins)

    Args:
        audio_script: Raw script text from ScriptWriter, may contain *markers*
                      and [pause:X] inline tags.
        audio_tags:   List of global expression tags, e.g. ["serious"].
                      Only the first element is used if multiple are provided.
                      None or [] means no global tag is prepended.

    Returns:
        Processed text ready to send to ElevenLabs eleven_v3.

    Examples:
        >>> apply_audio_tags("Hola *mundo* hoy", ["serious"])
        '[serious] Hola [emphasis]mundo[/emphasis] hoy'

        >>> apply_audio_tags("*Cinco* mil millones. [pause:0.4] Desaparecieron.", [])
        '[emphasis]Cinco[/emphasis] mil millones. [pause:0.4] Desaparecieron.'

        >>> apply_audio_tags("Texto sin marcadores.", None)
        'Texto sin marcadores.'
    """
    if not audio_script:
        return audio_script

    # Step 1: Convert *word* → [emphasis]word[/emphasis]
    # Matches single or multi-word emphasis markers: *word* or *two words*
    # Does NOT match [pause:X] tags (those use brackets, not asterisks)
    text = re.sub(r"\*([^*]+)\*", r"[emphasis]\1[/emphasis]", audio_script)

    # Step 2: [pause:X] tags are already in EL format — preserved as-is by step 1.

    # Step 3: Prepend the first audio tag as a global expression marker.
    tags = audio_tags or []
    if tags:
        tag = tags[0].strip().lower()
        if tag:
            text = f"[{tag}] {text}"

    return text


# ---------------------------------------------------------------------------
# Batch helper used by the orchestrator
# ---------------------------------------------------------------------------

def apply_tags_to_script_batch(
    scripts: List[str],
    audio_tags_list: Optional[List[List[str]]] = None,
) -> List[str]:
    """Apply audio tags to a list of scripts.

    Convenience wrapper used by the orchestrator before passing scripts to
    _generate_single_audio_elevenlabs.

    Args:
        scripts:         List of raw audio_script strings (one per scene).
        audio_tags_list: List of audio_tags lists, one per scene. If None or
                         shorter than scripts, missing entries default to [].

    Returns:
        List of ElevenLabs-ready text strings, same length as scripts.
    """
    result = []
    for i, script in enumerate(scripts):
        tags = (audio_tags_list[i] if audio_tags_list and i < len(audio_tags_list) else [])
        result.append(apply_audio_tags(script, tags))
    return result
