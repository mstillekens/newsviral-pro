"""Tests for higgsfield_video — CLI wrapper with defensive fallback."""
import asyncio
import json
from unittest.mock import patch, AsyncMock

from higgsfield_video import _extract_video_url, animate_still_higgsfield


def test_extract_video_url_shapes():
    # Shape REAL del CLI verificado 2026-06-03: top-level "result_url".
    assert _extract_video_url({"id": "x", "status": "completed",
                               "result_url": "http://a/result.mp4"}) == "http://a/result.mp4"
    assert _extract_video_url({"results": {"raw": {"url": "http://a/raw.mp4"}}}) == "http://a/raw.mp4"
    assert _extract_video_url({"results": {"min": {"url": "http://a/min.mp4"}}}) == "http://a/min.mp4"
    assert _extract_video_url({"video_url": "http://a/v.mp4"}) == "http://a/v.mp4"
    assert _extract_video_url({"output": "http://a/o.mp4"}) == "http://a/o.mp4"
    assert _extract_video_url({"nope": 1}) is None


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def test_animate_success(tmp_path):
    job_json = json.dumps([{"results": {"raw": {"url": "http://x/v.mp4"}}}])
    with patch("higgsfield_video._run_higgsfield_cli", new=AsyncMock(return_value=(0, job_json, ""))), \
         patch("higgsfield_video._download", new=AsyncMock(return_value=None)):
        out = _run(animate_still_higgsfield("/tmp/img.png", "motion", 0, 5, "9:16", "720p", tmp_path))
    assert out.endswith("video_1.mp4")


def test_animate_cli_missing_returns_failed(tmp_path):
    with patch("higgsfield_video._run_higgsfield_cli", new=AsyncMock(side_effect=FileNotFoundError())):
        out = _run(animate_still_higgsfield("/tmp/img.png", "motion", 0, 5, "9:16", "720p", tmp_path))
    assert out == "FAILED"


def test_animate_nonzero_rc_returns_failed(tmp_path):
    with patch("higgsfield_video._run_higgsfield_cli", new=AsyncMock(return_value=(1, "", "Session expired"))):
        out = _run(animate_still_higgsfield("/tmp/img.png", "motion", 0, 5, "9:16", "720p", tmp_path))
    assert out == "FAILED"


def test_animate_no_url_returns_failed(tmp_path):
    with patch("higgsfield_video._run_higgsfield_cli", new=AsyncMock(return_value=(0, "[{}]", ""))):
        out = _run(animate_still_higgsfield("/tmp/img.png", "motion", 0, 5, "9:16", "720p", tmp_path))
    assert out == "FAILED"
