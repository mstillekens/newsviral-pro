"""Tests para ForcedAligner — whisper-timestamped word-level alignment."""
import pytest
from unittest.mock import patch, MagicMock
from tts.models import WordTimestamp
from tts.forced_aligner import ForcedAligner


def _make_whisper_result(words_with_ts):
    """Construye resultado simulado de whisper-timestamped."""
    segments = []
    all_words = []
    for word, start, end, prob in words_with_ts:
        w = {"text": word, "start": start, "end": end, "confidence": prob}
        all_words.append(w)
    segments.append({
        "text": " ".join(w["text"] for w in all_words),
        "start": all_words[0]["start"] if all_words else 0,
        "end": all_words[-1]["end"] if all_words else 0,
        "words": all_words,
    })
    return {"segments": segments, "language": "es"}


def test_aligner_extracts_word_timestamps():
    mock_result = _make_whisper_result([
        ("Buenos", 0.10, 0.45, 0.98),
        ("días", 0.48, 0.80, 0.97),
        ("desde", 0.83, 1.10, 0.95),
        ("Cancún", 1.12, 1.55, 0.96),
    ])

    aligner = ForcedAligner(model_size="tiny", language="es")

    with patch.object(aligner, "_transcribe", return_value=mock_result):
        timestamps = aligner.align("/fake/audio.mp3", "Buenos días desde Cancún")

    assert len(timestamps) == 4
    assert timestamps[0].word == "Buenos"
    assert timestamps[0].start_s == pytest.approx(0.10)
    assert timestamps[0].end_s == pytest.approx(0.45)
    assert timestamps[0].confidence == pytest.approx(0.98)
    assert timestamps[3].word == "Cancún"


def test_aligner_returns_empty_on_failure():
    aligner = ForcedAligner(model_size="tiny", language="es")
    with patch.object(aligner, "_transcribe", side_effect=RuntimeError("model fail")):
        result = aligner.align("/fake/audio.mp3", "texto")
    assert result == []


def test_aligner_filters_empty_words():
    mock_result = _make_whisper_result([
        ("hola", 0.0, 0.3, 0.9),
        ("", 0.3, 0.4, 0.0),  # empty word — should be filtered
        ("mundo", 0.4, 0.7, 0.88),
    ])
    aligner = ForcedAligner(model_size="tiny", language="es")
    with patch.object(aligner, "_transcribe", return_value=mock_result):
        result = aligner.align("/fake/audio.mp3", "hola mundo")
    words = [t.word for t in result]
    assert "" not in words
    assert "hola" in words
    assert "mundo" in words


def test_aligner_mean_confidence():
    mock_result = _make_whisper_result([
        ("uno", 0.0, 0.2, 1.0),
        ("dos", 0.2, 0.4, 0.5),
    ])
    aligner = ForcedAligner(model_size="tiny", language="es")
    with patch.object(aligner, "_transcribe", return_value=mock_result):
        result = aligner.align("/fake/audio.mp3", "uno dos")
    confidences = [t.confidence for t in result]
    assert sum(confidences) / len(confidences) == pytest.approx(0.75)
