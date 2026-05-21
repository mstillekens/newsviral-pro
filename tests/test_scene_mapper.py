"""Tests para SceneMapper — asigna timestamps word-level a escenas por word-count."""
import pytest
from tts.models import WordTimestamp, SceneSegment
from tts.scene_mapper import SceneMapper


def _make_timestamps(words_str: str, start_offset: float = 0.0) -> list:
    """Helper: creates WordTimestamp with 0.4s per word from start_offset."""
    words = words_str.split()
    ts = []
    for i, w in enumerate(words):
        s = start_offset + i * 0.4
        ts.append(WordTimestamp(word=w, start_s=s, end_s=s + 0.35, confidence=0.90))
    return ts


def test_map_3_scenes_normal():
    scene_texts = [
        "Esta noche el gobernador anunció medidas",    # 6 palabras
        "En el mercado Benito Juárez los precios",     # 7 palabras
        "Eso es todo lo que sabemos por ahora",        # 8 palabras
    ]
    full_text = " ".join(scene_texts)
    timestamps = _make_timestamps(full_text)

    mapper = SceneMapper()
    segments = mapper.map_scenes(timestamps, scene_texts)

    assert len(segments) == 3
    assert segments[0].scene_idx == 0
    assert segments[1].scene_idx == 1
    assert segments[2].scene_idx == 2
    # Scene 1: words 0-5 (6 words)
    assert segments[0].start_s == pytest.approx(timestamps[0].start_s)
    assert segments[0].end_s == pytest.approx(timestamps[5].end_s)
    # Scene 2: words 6-12 (7 words)
    assert segments[1].start_s == pytest.approx(timestamps[6].start_s)
    assert segments[1].end_s == pytest.approx(timestamps[12].end_s)


def test_map_low_confidence_sets_flag():
    scene_texts = ["hola mundo", "adiós amigo"]
    timestamps = []
    for i, text in enumerate(scene_texts):
        for j, word in enumerate(text.split()):
            timestamps.append(WordTimestamp(
                word=word,
                start_s=float(i * 2 + j * 0.4),
                end_s=float(i * 2 + j * 0.4 + 0.35),
                confidence=0.30,  # below threshold
            ))

    mapper = SceneMapper(confidence_threshold=0.60)
    segments = mapper.map_scenes(timestamps, scene_texts)

    assert all(seg.confidence < 0.60 for seg in segments)
    assert mapper.needs_review is True


def test_map_empty_timestamps_fallback():
    """If no timestamps, divides equally by duration."""
    scene_texts = ["primera escena texto", "segunda escena aquí", "tercera y última"]
    mapper = SceneMapper()
    total_duration = 18.0
    segments = mapper.map_scenes([], scene_texts, total_duration_s=total_duration)

    assert len(segments) == 3
    assert segments[0].start_s == pytest.approx(0.0)
    assert segments[0].end_s == pytest.approx(6.0)
    assert segments[1].start_s == pytest.approx(6.0)
    assert segments[1].end_s == pytest.approx(12.0)
    assert segments[2].start_s == pytest.approx(12.0)
    assert segments[2].end_s == pytest.approx(18.0)


def test_map_scene_confidence_is_mean_of_words():
    scene_texts = ["alpha beta gamma"]  # 3 words
    timestamps = [
        WordTimestamp("alpha", 0.0, 0.3, 0.80),
        WordTimestamp("beta",  0.3, 0.6, 0.90),
        WordTimestamp("gamma", 0.6, 0.9, 0.70),
    ]
    mapper = SceneMapper()
    segments = mapper.map_scenes(timestamps, scene_texts)
    assert segments[0].confidence == pytest.approx((0.80 + 0.90 + 0.70) / 3)
