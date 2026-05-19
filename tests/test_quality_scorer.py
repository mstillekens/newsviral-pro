"""Tests for quality_scorer.py — scoring logic and report structure."""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from quality_scorer import (
    QualityReport,
    _aspect_string,
    _extract_metadata,
    save_quality_report,
    score_video,
)


# ---------- Helpers ----------

def _fake_probe(width=1080, height=1920, duration=24.0, has_audio=True,
                video_codec="h264", audio_codec="aac", fps="30/1", bitrate=10000000):
    streams = [
        {
            "codec_type": "video",
            "codec_name": video_codec,
            "width": width,
            "height": height,
            "avg_frame_rate": fps,
        },
    ]
    if has_audio:
        streams.append({
            "codec_type": "audio",
            "codec_name": audio_codec,
        })
    return {
        "streams": streams,
        "format": {
            "duration": str(duration),
            "bit_rate": str(bitrate),
        },
    }


# ---------- _aspect_string ----------

def test_aspect_string_vertical():
    assert _aspect_string(1080, 1920) == "9:16"


def test_aspect_string_horizontal():
    assert _aspect_string(1920, 1080) == "16:9"


def test_aspect_string_none_inputs():
    assert _aspect_string(None, None) is None


# ---------- _extract_metadata ----------

def test_extract_metadata_video_fields():
    probe = _fake_probe(width=720, height=1280, duration=20.0)
    meta = _extract_metadata(probe)
    assert meta["width"] == 720
    assert meta["height"] == 1280
    assert abs(meta["duration_secs"] - 20.0) < 0.01


def test_extract_metadata_has_audio():
    meta = _extract_metadata(_fake_probe(has_audio=True))
    assert meta["has_audio"] is True


def test_extract_metadata_no_audio():
    meta = _extract_metadata(_fake_probe(has_audio=False))
    assert meta["has_audio"] is False


def test_extract_metadata_fps():
    meta = _extract_metadata(_fake_probe(fps="30/1"))
    assert meta["fps"] == 30.0


def test_extract_metadata_fps_fractional():
    meta = _extract_metadata(_fake_probe(fps="24000/1001"))
    assert abs(meta["fps"] - 23.976) < 0.01


# ---------- score_video (with mocked ffprobe) ----------

def _score_with_probe(probe_data, **kwargs):
    """Helper: call score_video against a fake (existing) video file with mock ffprobe."""
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(b"fake")
        path = f.name
    try:
        with patch("quality_scorer._run_ffprobe", return_value=probe_data):
            return score_video(path, **kwargs)
    finally:
        os.unlink(path)


def test_score_video_approved_when_all_ok():
    report = _score_with_probe(
        _fake_probe(width=1080, height=1920, duration=25.0),
        expected_aspect="9:16",
        min_duration_secs=9.0,
    )
    assert report.approved_for_export is True
    assert len(report.blocking_issues) == 0


def test_score_video_blocks_when_no_audio():
    report = _score_with_probe(
        _fake_probe(has_audio=False, duration=25.0),
        min_duration_secs=9.0,
    )
    assert report.approved_for_export is False
    assert any("audio" in i.lower() for i in report.blocking_issues)


def test_score_video_blocks_when_too_short():
    report = _score_with_probe(
        _fake_probe(duration=5.0),
        min_duration_secs=9.0,
    )
    assert report.approved_for_export is False
    assert any("short" in i.lower() for i in report.blocking_issues)


def test_score_video_blocks_on_aspect_ratio_mismatch():
    # Video is 1080x1920 (9:16) but expected 16:9
    report = _score_with_probe(
        _fake_probe(width=1080, height=1920, duration=25.0),
        expected_aspect="16:9",
        min_duration_secs=9.0,
    )
    assert report.approved_for_export is False
    assert any("aspect" in i.lower() for i in report.blocking_issues)


def test_score_video_missing_file():
    report = score_video("/tmp/does_not_exist_xyz.mp4")
    assert report.approved_for_export is False
    assert any("not found" in i.lower() for i in report.blocking_issues)


def test_score_video_overall_score_is_float():
    report = _score_with_probe(_fake_probe(), min_duration_secs=9.0)
    assert isinstance(report.overall_score, float)


def test_score_video_has_all_score_fields():
    report = _score_with_probe(_fake_probe(), min_duration_secs=9.0)
    assert report.visual_score >= 0
    assert report.audio_score >= 0
    assert report.platform_score >= 0


def test_score_video_ffprobe_unavailable_returns_approved():
    """If ffprobe is missing, we can't gate — allow the video through with a warning."""
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(b"fake")
        path = f.name
    try:
        with patch("quality_scorer._run_ffprobe", return_value=None):
            report = score_video(path)
        assert report.approved_for_export is True
        assert len(report.warnings) > 0
    finally:
        os.unlink(path)


# ---------- QualityReport serialization ----------

def test_quality_report_to_dict_has_required_keys():
    r = QualityReport(job_id="abc", video_path="/tmp/x.mp4")
    d = r.to_dict()
    for key in ("job_id", "overall_score", "approved_for_export", "blocking_issues",
                "visual_score", "audio_score", "platform_score"):
        assert key in d, f"missing key: {key}"


def test_save_quality_report_creates_file():
    r = QualityReport(job_id="abc", video_path="/tmp/x.mp4", overall_score=88.0, approved_for_export=True)
    with tempfile.TemporaryDirectory() as tmpdir:
        path = save_quality_report(r, Path(tmpdir))
        assert path.exists()
        data = json.loads(path.read_text())
        assert data["overall_score"] == 88.0
        assert data["approved_for_export"] is True
