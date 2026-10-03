"""Tests that voice_model='elevenlabs' persists through the /settings endpoint.

Verifies:
1. The server allowlist accepts 'elevenlabs' (doesn't coerce to 'minimax').
2. The index.html template has an ElevenLabs option in the voice_model select.
3. video_config.py no longer blocks elevenlabs (the 'not implemented' rule is removed).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# Helpers — minimal state management
# ---------------------------------------------------------------------------

def _build_client(tmp_state: dict):
    """Build a TestClient with the app using a fake state dict."""
    from fastapi.testclient import TestClient

    with patch("webapp.server.STATE_FILE"), \
         patch("webapp.server.load_state", return_value=tmp_state), \
         patch("webapp.server.update_state") as mock_update_state:

        mock_update_state.side_effect = lambda fn: fn(tmp_state)

        from webapp.server import app
        client = TestClient(app, raise_server_exceptions=True)
        return client, mock_update_state, tmp_state


# ---------------------------------------------------------------------------
# Test 1: server allowlist persists elevenlabs
# ---------------------------------------------------------------------------

def test_settings_post_persists_elevenlabs_voice_model(tmp_path, monkeypatch):
    """POST /settings with voice_model=elevenlabs must NOT be coerced to minimax."""
    import webapp.server as srv

    state = {"settings": {}}

    saved = {}

    def fake_update(fn):
        fn(state)
        saved.update(state)

    monkeypatch.setattr(srv, "load_state", lambda: state)
    monkeypatch.setattr(srv, "update_state", fake_update)
    # Bypass password check
    monkeypatch.setattr(srv, "require_auth", lambda: None)

    from fastapi.testclient import TestClient
    client = TestClient(srv.app, raise_server_exceptions=True)

    resp = client.post(
        "/settings",
        data={"voice_model": "elevenlabs"},
        follow_redirects=False,
    )

    # Should redirect (303), not 4xx
    assert resp.status_code in (200, 303)
    assert saved.get("settings", {}).get("voice_model") == "elevenlabs", (
        f"Expected 'elevenlabs', got {saved.get('settings', {}).get('voice_model')!r}. "
        "The allowlist in server.py:1368 must include 'elevenlabs'."
    )


def test_settings_post_still_defaults_unknown_model_to_minimax(monkeypatch):
    """POST /settings with unknown voice_model still falls back to minimax."""
    import webapp.server as srv

    state = {"settings": {}}
    saved = {}

    def fake_update(fn):
        fn(state)
        saved.update(state)

    monkeypatch.setattr(srv, "load_state", lambda: state)
    monkeypatch.setattr(srv, "update_state", fake_update)
    monkeypatch.setattr(srv, "require_auth", lambda: None)

    from fastapi.testclient import TestClient
    client = TestClient(srv.app, raise_server_exceptions=True)

    client.post("/settings", data={"voice_model": "garbage-tts"}, follow_redirects=False)

    assert saved.get("settings", {}).get("voice_model") == "minimax"


# ---------------------------------------------------------------------------
# Test 2: template has ElevenLabs option
# ---------------------------------------------------------------------------

def test_index_html_has_elevenlabs_option():
    """The voice_model select in index.html must include an ElevenLabs option."""
    template_path = ROOT / "webapp" / "templates" / "index.html"
    content = template_path.read_text()

    assert 'value="elevenlabs"' in content, (
        "index.html voice_model select must have an <option value='elevenlabs'> entry."
    )
    assert "ElevenLabs" in content, (
        "index.html must have a visible 'ElevenLabs' label for the option."
    )


# ---------------------------------------------------------------------------
# Test 3: video_config no longer blocks elevenlabs
# ---------------------------------------------------------------------------

def test_video_config_elevenlabs_no_longer_blocked():
    """VideoConfig with voice_model='elevenlabs' must validate without raising."""
    from video_config import VideoConfig, validate_and_fix

    cfg = VideoConfig(voice_model="elevenlabs")
    result = validate_and_fix(cfg)
    assert result.voice_model == "elevenlabs", (
        f"Expected voice_model='elevenlabs', got {result.voice_model!r}. "
        "Remove the 'elevenlabs_not_implemented' blocking rule from video_config.py."
    )
