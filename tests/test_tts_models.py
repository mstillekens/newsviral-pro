import json
import os
import pytest
from tts.models import VoiceConfig, AudioTrack, WordTimestamp, SceneSegment, load_voice_config


def test_voice_config_from_json(tmp_path):
    cfg = {
        "default_provider": "elevenlabs",
        "elevenlabs": {
            "model_id": "eleven_multilingual_v2",
            "voice_id": "80lPKtzJMPh1vjYMUgwe",
            "output_format": "mp3_44100_192",
            "voice_settings": {
                "stability": 0.65,
                "similarity_boost": 0.80,
                "style": 0.20,
                "use_speaker_boost": True
            }
        },
        "alignment": {
            "tool": "whisper-timestamped",
            "model_size": "small",
            "language": "es",
            "confidence_threshold": 0.60
        }
    }
    p = tmp_path / "tts_config.json"
    p.write_text(json.dumps(cfg))
    vc = load_voice_config(str(p))
    assert vc.voice_id == "80lPKtzJMPh1vjYMUgwe"
    assert vc.model_id == "eleven_multilingual_v2"
    assert vc.stability == 0.65
    assert vc.output_format == "mp3_44100_192"
    assert vc.use_speaker_boost is True


def test_voice_config_env_override(tmp_path, monkeypatch):
    cfg = {"elevenlabs": {"model_id": "eleven_multilingual_v2", "voice_id": "default",
                          "output_format": "mp3_44100_192",
                          "voice_settings": {"stability": 0.65, "similarity_boost": 0.80,
                                             "style": 0.20, "use_speaker_boost": True}},
           "alignment": {"tool": "whisper-timestamped", "model_size": "small",
                         "language": "es", "confidence_threshold": 0.60}}
    p = tmp_path / "tts_config.json"
    p.write_text(json.dumps(cfg))
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "override_id")
    monkeypatch.setenv("ELEVENLABS_MODEL_ID", "eleven_flash_v2_5")
    vc = load_voice_config(str(p))
    assert vc.voice_id == "override_id"
    assert vc.model_id == "eleven_flash_v2_5"


def test_audio_track_dataclass():
    at = AudioTrack(path="/tmp/audio.mp3", duration_s=12.3, request_id="req_123")
    assert at.path == "/tmp/audio.mp3"
    assert at.duration_s == 12.3
    assert at.request_id == "req_123"


def test_word_timestamp_dataclass():
    wt = WordTimestamp(word="hola", start_s=0.1, end_s=0.4, confidence=0.95)
    assert wt.word == "hola"
    assert wt.confidence == 0.95


def test_scene_segment_dataclass():
    seg = SceneSegment(scene_idx=0, start_s=0.0, end_s=6.2, confidence=0.85)
    assert seg.scene_idx == 0
    assert seg.end_s == 6.2


def test_voice_config_to_api_dict():
    vc = VoiceConfig(
        voice_id="test_id", model_id="eleven_multilingual_v2",
        stability=0.65, similarity_boost=0.80, style=0.20,
        use_speaker_boost=True, output_format="mp3_44100_192"
    )
    d = vc.to_api_dict()
    assert d["model_id"] == "eleven_multilingual_v2"
    assert d["voice_settings"]["stability"] == 0.65
    assert d["voice_settings"]["use_speaker_boost"] is True
    assert "output_format" not in d  # output_format goes in URL, not body


def test_load_voice_config_file_not_found():
    with pytest.raises(RuntimeError, match="not found"):
        load_voice_config("/nonexistent/path.json")


def test_load_voice_config_invalid_json(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{ not valid json }")
    with pytest.raises(RuntimeError, match="JSON invalid"):
        load_voice_config(str(bad))


def test_load_voice_config_empty_voice_id_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)
    monkeypatch.delenv("ELEVENLABS_MODEL_ID", raising=False)
    cfg = {"elevenlabs": {"model_id": "eleven_multilingual_v2", "voice_id": "",
                          "output_format": "mp3_44100_192",
                          "voice_settings": {"stability": 0.65, "similarity_boost": 0.80,
                                             "style": 0.20, "use_speaker_boost": True}},
           "alignment": {"tool": "whisper-timestamped", "model_size": "small",
                         "language": "es", "confidence_threshold": 0.60}}
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(cfg))
    with pytest.raises(RuntimeError, match="voice_id is empty"):
        load_voice_config(str(p))
