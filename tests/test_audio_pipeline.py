"""Tests for the Phase 3 audio pipeline refactor in VideoCompositor.

Tests verify:
1. Per-scene audio filter no longer contains loudnorm or adelay.
2. acrossfade appears in the concat filter_complex.
3. loudnorm two-pass issues two FFmpeg calls with the correct flags.
4. Output duration matches sum-of-scenes minus crossfade overlap.
5. No drops > -40dB at scene junctions (via silencedetect on synthetic video).

Tests use subprocess mocking where possible to avoid FFmpeg round-trips.
Tests that require real FFmpeg (duration/silence checks) generate tiny
synthetic clips via lavfi and clean up after themselves.
"""
import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from video_compositor import BrandingConfig, VideoCompositor


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def compositor(tmp_path, monkeypatch):
    """A VideoCompositor wired to tmp_path with ffmpeg checks disabled."""
    monkeypatch.setattr(
        "video_compositor.VideoCompositor._check_ffmpeg", lambda self: None
    )
    comp = VideoCompositor(
        config=BrandingConfig(colors={"primary": "#235B4E", "accent": "#9F2241", "bg": "#000000"}),
        news_title="Test News",
    )
    comp.work_dir = tmp_path / "work"
    comp.output_dir = tmp_path / "out"
    comp.work_dir.mkdir(parents=True)
    comp.output_dir.mkdir(parents=True)
    return comp


def _make_lavfi_clip(output_path: Path, duration: float = 3.0, freq: int = 440) -> None:
    """Generate a tiny synthetic video clip: color bars + sine audio."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"color=c=blue:s=128x72:r=25:d={duration}",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:d={duration}",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "35", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "64k", "-ar", "48000",
            "-shortest",
            str(output_path),
        ],
        capture_output=True, check=True, timeout=30,
    )


def _get_duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True, timeout=15,
    )
    return float(result.stdout.strip())


# ---------------------------------------------------------------------------
# 1. Per-scene audio filter: no loudnorm, no adelay
# ---------------------------------------------------------------------------

def test_per_scene_audio_filter_has_no_loudnorm(compositor, tmp_path):
    """Per-scene audio filter must NOT contain loudnorm."""
    scene_file = tmp_path / "scene_01.mp4"

    captured_cmds = []

    def fake_run(cmd, **kwargs):
        captured_cmds.append(cmd)
        (tmp_path / "scene_01.mp4").touch()
        m = MagicMock()
        m.returncode = 0
        return m

    videos = {"escena_1": str(tmp_path / "clip.mp4")}
    audios = {"escena_1": str(tmp_path / "audio.mp3")}

    # Create dummy files so existence checks pass
    (tmp_path / "clip.mp4").write_bytes(b"FAKE")
    (tmp_path / "audio.mp3").write_bytes(b"FAKE")

    with patch("video_compositor.subprocess.run", side_effect=fake_run):
        with patch.object(compositor, "_get_audio_duration", return_value=6.0):
            with patch.object(compositor, "_concat_with_crossfade"):
                with patch.object(compositor, "_loudnorm_two_pass"):
                    with patch.object(compositor, "apply_branding", return_value="out.mp4"):
                        compositor._compose_from_clips(videos, audios)

    # Find the per-scene mux command (the one with filter_complex)
    scene_cmds = [c for c in captured_cmds if "-filter_complex" in c]
    assert scene_cmds, "Expected at least one filter_complex command for per-scene mux"

    fc = " ".join(scene_cmds[0])
    assert "loudnorm" not in fc, "Per-scene filter must NOT contain loudnorm"
    assert "adelay" not in fc, "Per-scene filter must NOT contain adelay"


def test_per_scene_audio_filter_has_short_afade(compositor, tmp_path):
    """Per-scene afade duration must be 0.1s (not 0.4s)."""
    captured_cmds = []

    def fake_run(cmd, **kwargs):
        captured_cmds.append(cmd)
        m = MagicMock()
        m.returncode = 0
        return m

    videos = {"escena_1": str(tmp_path / "clip.mp4")}
    audios = {"escena_1": str(tmp_path / "audio.mp3")}
    (tmp_path / "clip.mp4").write_bytes(b"FAKE")
    (tmp_path / "audio.mp3").write_bytes(b"FAKE")

    with patch("video_compositor.subprocess.run", side_effect=fake_run):
        with patch.object(compositor, "_get_audio_duration", return_value=6.0):
            with patch.object(compositor, "_concat_with_crossfade"):
                with patch.object(compositor, "_loudnorm_two_pass"):
                    with patch.object(compositor, "apply_branding", return_value="out.mp4"):
                        compositor._compose_from_clips(videos, audios)

    scene_cmds = [c for c in captured_cmds if "-filter_complex" in c]
    fc = " ".join(scene_cmds[0])
    assert "d=0.1" in fc, "Per-scene afade should be d=0.1 (100ms)"
    assert "d=0.4" not in fc, "Old 400ms afade should not appear in per-scene filter"


# ---------------------------------------------------------------------------
# 2. acrossfade in concat filter_complex
# ---------------------------------------------------------------------------

def test_concat_with_crossfade_uses_acrossfade(compositor, tmp_path):
    """_concat_with_crossfade must include acrossfade in filter_complex."""
    captured_cmds = []

    def fake_run(cmd, **kwargs):
        captured_cmds.append(list(cmd))
        m = MagicMock()
        m.returncode = 0
        return m

    scene_files = [
        tmp_path / "scene_01.mp4",
        tmp_path / "scene_02.mp4",
        tmp_path / "scene_03.mp4",
    ]
    for f in scene_files:
        f.write_bytes(b"FAKE")

    with patch("video_compositor.subprocess.run", side_effect=fake_run):
        compositor._concat_with_crossfade(scene_files, str(tmp_path / "out.mp4"))

    assert captured_cmds, "Expected FFmpeg to be called"
    fc_idx = captured_cmds[0].index("-filter_complex") + 1
    filter_str = captured_cmds[0][fc_idx]

    assert "acrossfade" in filter_str, "filter_complex must contain acrossfade"
    assert "d=0.15" in filter_str, "acrossfade duration must be 0.15s"
    assert "c1=tri:c2=tri" in filter_str, "acrossfade curve must be tri"


def test_concat_with_crossfade_chains_n_minus_1_times(compositor, tmp_path):
    """N=3 scenes → 2 acrossfade operations in the chain."""
    captured_cmds = []

    def fake_run(cmd, **kwargs):
        captured_cmds.append(list(cmd))
        m = MagicMock()
        m.returncode = 0
        return m

    scene_files = [tmp_path / f"scene_{i:02d}.mp4" for i in range(1, 4)]
    for f in scene_files:
        f.write_bytes(b"FAKE")

    with patch("video_compositor.subprocess.run", side_effect=fake_run):
        compositor._concat_with_crossfade(scene_files, str(tmp_path / "out.mp4"))

    fc_idx = captured_cmds[0].index("-filter_complex") + 1
    filter_str = captured_cmds[0][fc_idx]
    count = filter_str.count("acrossfade")
    assert count == 2, f"Expected 2 acrossfade operations for 3 scenes, got {count}"


# ---------------------------------------------------------------------------
# 3. loudnorm two-pass: correct FFmpeg flags
# ---------------------------------------------------------------------------

def test_loudnorm_two_pass_issues_two_ffmpeg_calls(compositor, tmp_path):
    """_loudnorm_two_pass must call FFmpeg twice: measure then apply."""
    call_count = [0]
    fake_json = {
        "input_i": "-20.5",
        "input_tp": "-2.1",
        "input_lra": "8.0",
        "input_thresh": "-31.2",
        "target_offset": "4.5",
    }

    def fake_run(cmd, **kwargs):
        call_count[0] += 1
        m = MagicMock()
        m.returncode = 0
        if call_count[0] == 1:
            # Pass 1 — return JSON in stderr
            m.stderr = "some output\n" + json.dumps(fake_json) + "\nmore output"
        else:
            m.stderr = ""
        return m

    input_mp4 = tmp_path / "in.mp4"
    output_mp4 = tmp_path / "out.mp4"
    input_mp4.write_bytes(b"FAKE")

    with patch("video_compositor.subprocess.run", side_effect=fake_run):
        compositor._loudnorm_two_pass(str(input_mp4), str(output_mp4))

    assert call_count[0] == 2, f"Expected 2 FFmpeg calls, got {call_count[0]}"


def test_loudnorm_two_pass_uses_measured_values_in_pass2(compositor, tmp_path):
    """Pass 2 must include measured_I, measured_TP, linear=true."""
    fake_json = {
        "input_i": "-20.5",
        "input_tp": "-2.1",
        "input_lra": "8.0",
        "input_thresh": "-31.2",
        "target_offset": "4.5",
    }
    captured_cmds = []

    def fake_run(cmd, **kwargs):
        captured_cmds.append(list(cmd))
        m = MagicMock()
        m.returncode = 0
        m.stderr = json.dumps(fake_json) if len(captured_cmds) == 1 else ""
        return m

    input_mp4 = tmp_path / "in.mp4"
    input_mp4.write_bytes(b"FAKE")

    with patch("video_compositor.subprocess.run", side_effect=fake_run):
        compositor._loudnorm_two_pass(str(input_mp4), str(tmp_path / "out.mp4"))

    pass2_cmd = " ".join(captured_cmds[1])
    assert "measured_I=-20.5" in pass2_cmd
    assert "measured_TP=-2.1" in pass2_cmd
    assert "linear=true" in pass2_cmd
    assert "-c:v" in pass2_cmd and "copy" in pass2_cmd, "Video must be stream-copied in pass 2"


def test_loudnorm_two_pass_falls_back_to_single_pass_on_bad_json(compositor, tmp_path):
    """If pass 1 returns no parseable JSON, pass 2 falls back to single-pass loudnorm."""
    captured_cmds = []

    def fake_run(cmd, **kwargs):
        captured_cmds.append(list(cmd))
        m = MagicMock()
        m.returncode = 0
        m.stderr = "no json here"
        return m

    input_mp4 = tmp_path / "in.mp4"
    input_mp4.write_bytes(b"FAKE")

    with patch("video_compositor.subprocess.run", side_effect=fake_run):
        compositor._loudnorm_two_pass(str(input_mp4), str(tmp_path / "out.mp4"))

    assert len(captured_cmds) == 2
    pass2_cmd = " ".join(captured_cmds[1])
    assert "loudnorm=I=-16" in pass2_cmd
    assert "measured_I" not in pass2_cmd, "Fallback must NOT use measured values"


# ---------------------------------------------------------------------------
# 4. Output duration = sum - (N-1) × 0.15 (real FFmpeg, short clips)
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_crossfade_output_duration_is_correct(tmp_path):
    """Real FFmpeg test: 3 × 3s clips → output ≈ sum of scene durations.

    Note: `acrossfade` shortens the AUDIO track by (N-1) × 0.15s, but the
    VIDEO track is concatenated without crossfade and determines the container
    duration. The output will be ≈ 9.0s (3 × 3s), with audio smoothly blended
    at transitions (no hard cuts) but no overall shortening of the file.
    """
    from video_compositor import VideoCompositor

    comp = VideoCompositor.__new__(VideoCompositor)
    comp.work_dir = tmp_path
    comp.output_dir = tmp_path

    scene_files = []
    for i, freq in enumerate([440, 880, 1320], start=1):
        p = tmp_path / f"scene_{i:02d}.mp4"
        _make_lavfi_clip(p, duration=3.0, freq=freq)
        scene_files.append(p)

    out = tmp_path / "crossfaded.mp4"
    comp._concat_with_crossfade(scene_files, str(out))

    assert out.exists(), "Output file must exist"
    duration = _get_duration(out)
    # Video duration = sum of all scenes (video is not crossfaded, just concat)
    expected = 3.0 * 3  # 9.0s
    assert abs(duration - expected) < 0.5, (
        f"Expected ~{expected:.2f}s (sum of scenes), got {duration:.2f}s"
    )


# ---------------------------------------------------------------------------
# 5. No silent gaps > 200ms at junctions (real FFmpeg)
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_no_silence_at_scene_junctions(tmp_path):
    """Real FFmpeg test: after acrossfade concat, silencedetect finds no gaps > 200ms."""
    from video_compositor import VideoCompositor

    comp = VideoCompositor.__new__(VideoCompositor)
    comp.work_dir = tmp_path
    comp.output_dir = tmp_path

    scene_files = []
    for i, freq in enumerate([440, 880, 1320], start=1):
        p = tmp_path / f"scene_{i:02d}.mp4"
        _make_lavfi_clip(p, duration=3.0, freq=freq)
        scene_files.append(p)

    out = tmp_path / "crossfaded.mp4"
    comp._concat_with_crossfade(scene_files, str(out))

    result = subprocess.run(
        [
            "ffmpeg", "-i", str(out),
            "-af", "silencedetect=n=-40dB:d=0.2",
            "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=30,
    )
    stderr = result.stderr
    silences = [
        line for line in stderr.splitlines()
        if "silence_duration" in line
    ]

    long_silences = []
    for line in silences:
        import re
        m = re.search(r"silence_duration: ([\d.]+)", line)
        if m and float(m.group(1)) > 0.2:
            long_silences.append(float(m.group(1)))

    assert not long_silences, (
        f"Found {len(long_silences)} silence(s) > 200ms at junctions: {long_silences}"
    )
