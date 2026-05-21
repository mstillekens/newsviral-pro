"""Tests para AudioSplitter — corta audio continuo en segmentos por escena."""
import os
import pytest
from unittest.mock import patch, MagicMock, call
from tts.models import SceneSegment
from tts.audio_splitter import AudioSplitter


MOCK_SEGMENTS = [
    SceneSegment(scene_idx=0, start_s=0.0,  end_s=6.2,  confidence=0.90),
    SceneSegment(scene_idx=1, start_s=6.2,  end_s=12.8, confidence=0.88),
    SceneSegment(scene_idx=2, start_s=12.8, end_s=18.5, confidence=0.92),
]


def test_split_generates_correct_number_of_files(tmp_path):
    fake_audio = MagicMock()
    fake_audio.__len__ = MagicMock(return_value=18500)
    fake_slice = MagicMock()
    fake_audio.__getitem__ = MagicMock(return_value=fake_slice)
    fake_slice.export = MagicMock()

    with patch("tts.audio_splitter.AudioSegment") as MockAudioSegment:
        MockAudioSegment.from_mp3.return_value = fake_audio
        splitter = AudioSplitter(output_dir=str(tmp_path))
        paths = splitter.split("/fake/narration_full.mp3", MOCK_SEGMENTS)

    assert len(paths) == 3
    for i, path in enumerate(paths):
        assert f"escena_{i+1}" in path
        assert path.endswith(".mp3")


def test_split_uses_ms_for_pydub(tmp_path):
    """Verifica que AudioSplitter convierte segundos → milisegundos para pydub."""
    captured_slices = []
    fake_audio = MagicMock()
    fake_audio.__len__ = MagicMock(return_value=18500)

    def capture_slice(key):
        captured_slices.append(key)
        m = MagicMock()
        m.export = MagicMock()
        return m

    fake_audio.__getitem__ = MagicMock(side_effect=capture_slice)

    with patch("tts.audio_splitter.AudioSegment") as MockAudioSegment:
        MockAudioSegment.from_mp3.return_value = fake_audio
        splitter = AudioSplitter(output_dir=str(tmp_path))
        splitter.split("/fake/narration_full.mp3", MOCK_SEGMENTS)

    # Slice 0: 0.0s → 0ms, 6.2s → 6200ms
    s0 = captured_slices[0]
    assert s0.start == 0
    assert s0.stop == 6200

    # Slice 1: 6.2s → 6200ms, 12.8s → 12800ms
    s1 = captured_slices[1]
    assert s1.start == 6200
    assert s1.stop == 12800


def test_split_empty_segments_returns_empty(tmp_path):
    splitter = AudioSplitter(output_dir=str(tmp_path))
    with patch("tts.audio_splitter.AudioSegment"):
        paths = splitter.split("/fake/audio.mp3", [])
    assert paths == []
