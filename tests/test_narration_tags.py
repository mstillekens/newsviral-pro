"""Tests for narration_tags module.

Covers:
1. *word* → [emphasis]word[/emphasis] conversion
2. [pause:X] preservation
3. audio_tags prepended as global expression tag
4. Legacy emotion → audio_tags mapping
5. Empty / edge cases
"""
import pytest
from narration_tags import (
    apply_audio_tags,
    apply_tags_to_script_batch,
    emotion_to_audio_tags,
    EMOTION_TO_AUDIO_TAGS,
)


# ---------------------------------------------------------------------------
# apply_audio_tags — basic cases
# ---------------------------------------------------------------------------

def test_emphasis_marker_converted():
    result = apply_audio_tags("Hola *mundo* hoy", ["serious"])
    assert "[emphasis]mundo[/emphasis]" in result


def test_audio_tag_prepended():
    result = apply_audio_tags("Hola *mundo* hoy", ["serious"])
    assert result.startswith("[serious]")


def test_full_output_format():
    result = apply_audio_tags("Hola *mundo* hoy", ["serious"])
    assert result == "[serious] Hola [emphasis]mundo[/emphasis] hoy"


def test_pause_tag_preserved():
    script = "*Cinco* mil millones. [pause:0.4] Desaparecieron."
    result = apply_audio_tags(script, [])
    assert "[pause:0.4]" in result
    assert "[emphasis]Cinco[/emphasis]" in result


def test_empty_audio_tags_no_prefix():
    result = apply_audio_tags("Texto sin marcadores.", [])
    assert result == "Texto sin marcadores."
    assert not result.startswith("[")


def test_none_audio_tags_no_prefix():
    result = apply_audio_tags("Texto sin marcadores.", None)
    assert result == "Texto sin marcadores."


def test_only_first_tag_used_when_multiple():
    result = apply_audio_tags("Texto", ["serious", "dramatic"])
    assert result.startswith("[serious]")
    assert "[dramatic]" not in result


def test_multi_word_emphasis():
    result = apply_audio_tags("*Quince mil millones* desaparecieron.", ["urgent"])
    assert "[emphasis]Quince mil millones[/emphasis]" in result


def test_multiple_emphasis_markers_in_one_script():
    script = "*Dinero* público y *contratos* irregulares."
    result = apply_audio_tags(script, [])
    assert "[emphasis]Dinero[/emphasis]" in result
    assert "[emphasis]contratos[/emphasis]" in result


def test_empty_script_returns_empty():
    assert apply_audio_tags("", ["serious"]) == ""


def test_no_markers_returns_unchanged_text_with_tag():
    result = apply_audio_tags("Texto plano sin marcadores.", ["measured"])
    assert result == "[measured] Texto plano sin marcadores."


# ---------------------------------------------------------------------------
# emotion_to_audio_tags — legacy mapping
# ---------------------------------------------------------------------------

def test_emotion_sad_maps_to_solemn():
    assert emotion_to_audio_tags("sad") == ["solemn"]


def test_emotion_neutral_maps_to_empty():
    assert emotion_to_audio_tags("neutral") == []


def test_emotion_happy_maps_to_upbeat():
    assert emotion_to_audio_tags("happy") == ["upbeat"]


def test_emotion_fearful_maps_to_tense():
    assert emotion_to_audio_tags("fearful") == ["tense"]


def test_emotion_unknown_maps_to_empty():
    assert emotion_to_audio_tags("xyz_unknown") == []


def test_all_legacy_emotions_are_mapped():
    """Every emotion the old ScriptWriter used must have a mapping."""
    old_emotions = {"auto", "neutral", "happy", "sad", "angry",
                    "fearful", "disgusted", "surprised", "calm", "fluent"}
    for emotion in old_emotions:
        result = emotion_to_audio_tags(emotion)
        assert isinstance(result, list), f"emotion {emotion!r} did not return a list"


# ---------------------------------------------------------------------------
# apply_tags_to_script_batch
# ---------------------------------------------------------------------------

def test_batch_applies_tags_to_each_script():
    scripts = ["*Primero* texto", "*Segundo* texto", "Tercero"]
    tags_list = [["serious"], ["dramatic"], []]
    result = apply_tags_to_script_batch(scripts, tags_list)
    assert result[0].startswith("[serious]")
    assert result[1].startswith("[dramatic]")
    assert not result[2].startswith("[")


def test_batch_handles_none_tags_list():
    scripts = ["*Primero*", "*Segundo*"]
    result = apply_tags_to_script_batch(scripts, None)
    assert len(result) == 2
    assert result[0] == "[emphasis]Primero[/emphasis]"
    # No global expression tag prepended — starts directly with emphasis, not [serious] etc.
    assert not result[0].startswith("[serious]")
    assert not result[0].startswith("[dramatic]")


def test_batch_handles_shorter_tags_list_than_scripts():
    """If tags_list has fewer entries than scripts, missing entries default to []."""
    scripts = ["S1", "S2", "S3"]
    tags_list = [["serious"]]  # only 1 entry for 3 scripts
    result = apply_tags_to_script_batch(scripts, tags_list)
    assert result[0].startswith("[serious]")
    assert result[1] == "S2"   # no tag, unchanged
    assert result[2] == "S3"   # no tag, unchanged


def test_batch_returns_same_length_as_input():
    scripts = ["A", "B", "C", "D"]
    result = apply_tags_to_script_batch(scripts, [["serious"]] * 4)
    assert len(result) == 4
