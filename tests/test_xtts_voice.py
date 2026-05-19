"""Tests for XTTS v2 voice cloning integration."""
import asyncio
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from brand_style import ANCHORS, pick_xtts_reference_for, pick_voice_id_for
from voice_uploader import resolve_voice_reference, list_anchor_voices


# ---------- brand_style: pick_xtts_reference_for ----------

def test_pick_xtts_reference_per_anchor_env():
    env = {"XTTS_VOICE_DON_POLIBRUH": "https://cdn.example.com/don.wav"}
    anchor = next(a for a in ANCHORS if a.id == "don_polibruh")
    assert pick_xtts_reference_for(anchor, env) == "https://cdn.example.com/don.wav"


def test_pick_xtts_reference_global_env_fallback():
    env = {"XTTS_VOICE": "https://cdn.example.com/global.wav"}
    anchor = next(a for a in ANCHORS if a.id == "don_polibruh")
    # Per-anchor not set, falls back to global
    assert pick_xtts_reference_for(anchor, env) == "https://cdn.example.com/global.wav"


def test_pick_xtts_reference_per_anchor_beats_global():
    env = {
        "XTTS_VOICE_DON_POLIBRUH": "https://cdn.example.com/don.wav",
        "XTTS_VOICE": "https://cdn.example.com/global.wav",
    }
    anchor = next(a for a in ANCHORS if a.id == "don_polibruh")
    assert pick_xtts_reference_for(anchor, env) == "https://cdn.example.com/don.wav"


def test_pick_xtts_reference_empty_when_no_env():
    anchor = next(a for a in ANCHORS if a.id == "don_polibruh")
    result = pick_xtts_reference_for(anchor, {})
    # Default voice_reference_url is empty string
    assert result == ""


def test_pick_xtts_reference_uses_baked_in_url():
    from dataclasses import replace
    anchor = next(a for a in ANCHORS if a.id == "don_polibruh")
    anchor_with_ref = replace(anchor, voice_reference_url="https://baked.in/voice.wav")
    assert pick_xtts_reference_for(anchor_with_ref, {}) == "https://baked.in/voice.wav"


# ---------- voice_uploader: resolve_voice_reference ----------

def test_resolve_https_url_passthrough():
    url = "https://replicate.delivery/voice.wav"
    assert resolve_voice_reference(url) == url


def test_resolve_http_url_passthrough():
    url = "http://example.com/voice.mp3"
    assert resolve_voice_reference(url) == url


def test_resolve_empty_returns_none():
    assert resolve_voice_reference("") is None
    assert resolve_voice_reference(None) is None


def test_resolve_local_file_missing_raises(tmp_path):
    from voice_uploader import upload_voice_reference
    with pytest.raises(FileNotFoundError):
        upload_voice_reference(tmp_path / "nonexistent.wav")


def test_resolve_unsupported_extension_raises(tmp_path):
    from voice_uploader import upload_voice_reference
    bad = tmp_path / "voice.txt"
    bad.write_text("not audio")
    with pytest.raises(ValueError, match="unsupported extension"):
        upload_voice_reference(bad)


def test_list_anchor_voices_empty_dir(tmp_path):
    result = list_anchor_voices(tmp_path)
    assert result == {}


def test_list_anchor_voices_finds_wav_mp3(tmp_path):
    (tmp_path / "don_polibruh.wav").touch()
    (tmp_path / "dona_chispas.mp3").touch()
    (tmp_path / "notes.txt").touch()  # should be ignored
    result = list_anchor_voices(tmp_path)
    assert "don_polibruh" in result
    assert "dona_chispas" in result
    assert "notes" not in result


def test_list_anchor_voices_sorts_alphabetically(tmp_path):
    (tmp_path / "zzz.wav").touch()
    (tmp_path / "aaa.mp3").touch()
    result = list_anchor_voices(tmp_path)
    keys = list(result.keys())
    assert keys == sorted(keys)


# ---------- cache behaviour (mocked upload) ----------

def test_upload_uses_cache_on_second_call(tmp_path, monkeypatch):
    """Second call with same file should return cached URL without re-uploading."""
    from voice_uploader import upload_voice_reference, _CACHE_FILE

    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"\x00" * 100)

    cache_file = tmp_path / ".voice_url_cache.json"
    monkeypatch.setattr("voice_uploader._CACHE_FILE", cache_file)

    upload_count = {"n": 0}

    def fake_files_create(f):
        upload_count["n"] += 1
        obj = MagicMock()
        obj.urls = {"get": "https://replicate.delivery/cached.wav"}
        return obj

    fake_client = MagicMock()
    fake_client.files.create = fake_files_create

    import replicate as _replicate
    monkeypatch.setattr(_replicate, "files", fake_client.files)

    url1 = upload_voice_reference(wav)
    url2 = upload_voice_reference(wav)

    assert url1 == url2 == "https://replicate.delivery/cached.wav"
    assert upload_count["n"] == 1  # only uploaded once


def test_upload_reuploads_when_file_changes(tmp_path, monkeypatch):
    """If the file mtime/size changes, cache is invalidated and file re-uploaded."""
    from voice_uploader import upload_voice_reference

    cache_file = tmp_path / ".voice_url_cache.json"
    monkeypatch.setattr("voice_uploader._CACHE_FILE", cache_file)

    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"\x00" * 100)

    upload_count = {"n": 0}

    def fake_files_create(f):
        upload_count["n"] += 1
        obj = MagicMock()
        obj.urls = {"get": f"https://replicate.delivery/v{upload_count['n']}.wav"}
        return obj

    import replicate as _replicate
    monkeypatch.setattr(_replicate.files, "create", fake_files_create)

    upload_voice_reference(wav)

    # Simulate file replacement (change size)
    wav.write_bytes(b"\x00" * 200)

    url2 = upload_voice_reference(wav)
    assert upload_count["n"] == 2
    assert url2 == "https://replicate.delivery/v2.wav"
