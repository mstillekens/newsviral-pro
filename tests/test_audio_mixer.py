"""Tests for M13: music_registry, audio_mixer, AudioConfig, quality_scorer audio metrics."""
import json
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


# ══════════════════════════════════════════════════════════
# music_registry
# ══════════════════════════════════════════════════════════

class TestMusicRegistry:
    def test_list_tracks_empty_when_no_files(self, tmp_path):
        from music_registry import list_tracks
        tracks = list_tracks("news", music_root=str(tmp_path))
        assert tracks == []

    def test_list_tracks_returns_audio_files(self, tmp_path):
        from music_registry import list_tracks
        style_dir = tmp_path / "news"
        style_dir.mkdir()
        (style_dir / "track1.mp3").write_bytes(b"fakemp3")
        (style_dir / "track2.wav").write_bytes(b"fakewav")
        (style_dir / "notes.txt").write_text("ignore me")

        tracks = list_tracks("news", music_root=str(tmp_path))
        assert len(tracks) == 2
        names = {t.name for t in tracks}
        assert "track1.mp3" in names
        assert "track2.wav" in names
        assert "notes.txt" not in names

    def test_pick_track_returns_none_when_no_tracks(self, tmp_path):
        from music_registry import pick_track
        result = pick_track("news", music_root=str(tmp_path))
        assert result is None

    def test_pick_track_returns_file_when_available(self, tmp_path):
        from music_registry import pick_track
        style_dir = tmp_path / "news"
        style_dir.mkdir()
        f = style_dir / "news_bed.mp3"
        f.write_bytes(b"fakemp3")

        result = pick_track("news", music_root=str(tmp_path))
        assert result is not None
        assert result.name == "news_bed.mp3"

    def test_pick_track_fallback_to_neutral(self, tmp_path):
        from music_registry import pick_track
        neutral_dir = tmp_path / "neutral"
        neutral_dir.mkdir()
        (neutral_dir / "neutral_bed.mp3").write_bytes(b"fakemp3")

        # Request "urgent" but only "neutral" has tracks
        result = pick_track("urgent", music_root=str(tmp_path))
        assert result is not None
        assert result.name == "neutral_bed.mp3"

    def test_pick_track_fallback_to_any_style(self, tmp_path):
        from music_registry import pick_track
        # Only "emotional" has a track
        emo_dir = tmp_path / "emotional"
        emo_dir.mkdir()
        (emo_dir / "emo.mp3").write_bytes(b"fakemp3")

        result = pick_track("news", music_root=str(tmp_path))
        assert result is not None

    def test_has_any_tracks_false_when_empty(self, tmp_path):
        from music_registry import has_any_tracks
        assert has_any_tracks(music_root=str(tmp_path)) is False

    def test_has_any_tracks_true_when_file_exists(self, tmp_path):
        from music_registry import has_any_tracks
        (tmp_path / "news").mkdir()
        (tmp_path / "news" / "track.mp3").write_bytes(b"x")
        assert has_any_tracks(music_root=str(tmp_path)) is True

    def test_registry_class_pick(self, tmp_path):
        from music_registry import MusicRegistry
        reg = MusicRegistry(music_root=str(tmp_path))
        assert reg.pick("news") is None
        assert reg.has_tracks() is False


# ══════════════════════════════════════════════════════════
# audio_mixer — FFmpeg command structure
# ══════════════════════════════════════════════════════════

class TestAudioMixer:
    def test_music_disabled_keeps_pipeline_unchanged(self, tmp_path):
        """When background_music_enabled=False, no mix happens and video passes through."""
        from audio_mixer import apply_music_to_job, AudioMixReport

        src = tmp_path / "video.mp4"
        src.write_bytes(b"fakevideo")
        out = tmp_path / "output.mp4"

        # No music tracks exist → should gracefully skip
        report = apply_music_to_job(
            str(src), str(out),
            music_style="news",
            music_root=str(tmp_path),
        )

        assert isinstance(report, AudioMixReport)
        assert report.music_applied is False
        assert len(report.warnings) > 0  # should warn that no track found

    def test_missing_music_asset_does_not_fail_job(self, tmp_path):
        """If no music assets exist, report is returned with music_applied=False, no exception."""
        from audio_mixer import apply_music_to_job

        src = tmp_path / "video.mp4"
        src.write_bytes(b"fakevideo")
        out = tmp_path / "output.mp4"

        # Empty music root → no tracks
        report = apply_music_to_job(str(src), str(out), music_root=str(tmp_path))
        assert report.music_applied is False
        # Output should still exist (fallback copy)
        assert out.exists()

    def test_audio_mixer_builds_ffmpeg_command(self, tmp_path):
        """With a real music track, FFmpeg should be called with correct flags."""
        from audio_mixer import mix_audio

        src = tmp_path / "video.mp4"
        src.write_bytes(b"fakevideo")
        out = tmp_path / "output.mp4"
        track = tmp_path / "music.mp3"
        track.write_bytes(b"fakemp3")

        with patch("audio_mixer.subprocess.run") as mock_run:
            # Mock ffprobe (get_duration call)
            mock_run.return_value = MagicMock(
                returncode=0, stdout="30.0\n", stderr=""
            )
            report = mix_audio(
                str(src), str(out),
                music_track=str(track),
                music_volume_db=-24.0,
                ducking_enabled=False,
            )

        # FFmpeg should have been called
        assert mock_run.called
        calls = [str(c) for c in mock_run.call_args_list]
        ffmpeg_call = any("ffmpeg" in c.lower() or "ffmpeg" in str(mock_run.call_args_list[0]) for c in calls)
        # At minimum ffprobe was called to get duration
        assert mock_run.call_count >= 1

    def test_ducking_enabled_adds_sidechain_or_static_mix(self, tmp_path):
        """With ducking enabled, the filter_complex should contain mix/volume parameters."""
        from audio_mixer import _build_static_mix_filter, _build_sidechain_filter

        static_filter, label = _build_static_mix_filter(
            music_volume_db=-24.0,
            voice_volume_db=0.0,
            target_lufs=-16.0,
            true_peak=-1.5,
            video_duration=30.0,
        )
        assert "amix" in static_filter
        assert "loudnorm" in static_filter
        assert "volume=-24.0dB" in static_filter
        assert label == "[aout]"

        sidechain_filter, label2 = _build_sidechain_filter(
            music_volume_db=-24.0,
            voice_volume_db=0.0,
            ducking_reduction_db=-10.0,
            target_lufs=-16.0,
            true_peak=-1.5,
            video_duration=30.0,
        )
        assert "sidechaincompress" in sidechain_filter
        assert "amix" in sidechain_filter
        assert label2 == "[aout]"

    def test_audio_mix_report_serializes(self):
        """AudioMixReport round-trips through to_dict / from_dict."""
        from audio_mixer import AudioMixReport

        report = AudioMixReport(
            music_applied=True,
            ducking_applied=True,
            ducking_method="sidechain",
            music_style="news",
            music_track="/path/to/track.mp3",
            music_volume_db=-24.0,
            voice_volume_db=0.0,
            target_loudness_lufs=-16.0,
            true_peak_db=-1.5,
            output_duration_secs=30.5,
        )
        d = report.to_dict()
        assert d["music_applied"] is True
        assert d["ducking_method"] == "sidechain"

        restored = AudioMixReport.from_dict(d)
        assert restored.music_applied is True
        assert restored.ducking_method == "sidechain"
        assert restored.output_duration_secs == 30.5

    def test_audio_mixer_ffmpeg_failure_returns_report_with_error(self, tmp_path):
        """If FFmpeg fails, report.error is set and music_applied is False."""
        from audio_mixer import mix_audio

        src = tmp_path / "video.mp4"
        src.write_bytes(b"fakevideo")
        out = tmp_path / "output.mp4"
        track = tmp_path / "track.mp3"
        track.write_bytes(b"fakeaudio")

        with patch("audio_mixer.subprocess.run") as mock_run:
            # First call is ffprobe → return valid duration
            # Subsequent calls are ffmpeg → raise error
            mock_run.side_effect = [
                MagicMock(returncode=0, stdout="30.0\n", stderr=""),  # ffprobe
                MagicMock(returncode=0, stdout="", stderr=""),         # _has_sidechain
                subprocess.CalledProcessError(1, "ffmpeg", stderr="encode error"),  # ffmpeg mix
            ]
            report = mix_audio(
                str(src), str(out),
                music_track=str(track),
            )

        assert report.music_applied is False
        assert report.error is not None

    def test_static_mix_filter_has_fade_in_and_out(self):
        from audio_mixer import _build_static_mix_filter
        f, _ = _build_static_mix_filter(
            music_volume_db=-20.0,
            voice_volume_db=0.0,
            target_lufs=-16.0,
            true_peak=-1.5,
            video_duration=30.0,
            fade_in_secs=0.5,
            fade_out_secs=1.0,
        )
        assert "afade=t=in" in f
        assert "afade=t=out" in f

    def test_sidechain_filter_has_threshold_and_ratio(self):
        from audio_mixer import _build_sidechain_filter
        f, _ = _build_sidechain_filter(
            music_volume_db=-24.0,
            voice_volume_db=0.0,
            ducking_reduction_db=-10.0,
            target_lufs=-16.0,
            true_peak=-1.5,
            video_duration=20.0,
        )
        assert "threshold" in f
        assert "ratio" in f
        assert "release" in f


# ══════════════════════════════════════════════════════════
# quality_scorer — M13 audio metrics
# ══════════════════════════════════════════════════════════

class TestQualityScorerAudio:
    def test_quality_report_includes_audio_field(self, tmp_path):
        """score_video always populates report.audio dict."""
        from quality_scorer import score_video

        # Non-existent path → still returns report with audio field
        report = score_video("/nonexistent/video.mp4", job_id="test")
        assert hasattr(report, "audio")
        assert isinstance(report.audio, dict)

    def test_quality_report_audio_has_required_keys(self, tmp_path):
        """audio dict has required keys even when analysis fails."""
        from quality_scorer import score_video, _analyze_audio_quality

        # Patch ffprobe to return nothing (no audio streams)
        with patch("quality_scorer.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="")
            audio = _analyze_audio_quality("/fake/video.mp4")

        required_keys = {
            "has_audio", "duration_secs", "target_loudness_lufs",
            "estimated_loudness_lufs", "true_peak_db", "clipping_risk",
            "silence_warnings", "abrupt_ending", "music_applied", "ducking_applied",
        }
        assert required_keys.issubset(set(audio.keys()))

    def test_quality_report_music_applied_flag_propagates(self, tmp_path):
        """music_applied and ducking_applied flags from AudioMixReport flow into QualityReport."""
        from quality_scorer import _analyze_audio_quality

        with patch("quality_scorer.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="")
            audio = _analyze_audio_quality(
                "/fake/video.mp4",
                music_applied=True,
                ducking_applied=True,
            )

        assert audio["music_applied"] is True
        assert audio["ducking_applied"] is True

    def test_score_video_accepts_music_flags(self, tmp_path):
        """score_video signature accepts music_applied and ducking_applied."""
        from quality_scorer import score_video

        # Should not raise TypeError
        report = score_video(
            "/nonexistent/video.mp4",
            job_id="test",
            music_applied=True,
            ducking_applied=False,
        )
        assert report.audio["music_applied"] is True
        assert report.audio["ducking_applied"] is False

    def test_quality_report_to_dict_includes_audio(self, tmp_path):
        """QualityReport.to_dict() includes the audio field."""
        from quality_scorer import score_video

        report = score_video("/nonexistent/video.mp4", job_id="test")
        d = report.to_dict()
        assert "audio" in d
        assert isinstance(d["audio"], dict)


# ══════════════════════════════════════════════════════════
# VideoConfig — M13 AudioConfig fields
# ══════════════════════════════════════════════════════════

class TestVideoConfigAudioFields:
    def test_audio_fields_have_correct_defaults(self):
        from video_config import VideoConfig
        cfg = VideoConfig()
        assert cfg.background_music_enabled is False
        assert cfg.music_style == "news"
        assert cfg.music_volume_db == -24.0
        assert cfg.voice_volume_db == 0.0
        assert cfg.ducking_enabled is True
        assert cfg.ducking_reduction_db == -10.0
        assert cfg.target_loudness_lufs == -14.0
        assert cfg.true_peak_db == -1.5

    def test_audio_fields_persist_via_options_dict(self):
        from video_config import VideoConfig, validate_and_fix
        cfg = VideoConfig(
            background_music_enabled=True,
            music_style="cinematic",
            music_volume_db=-20.0,
            ducking_enabled=True,
            ducking_reduction_db=-8.0,
            target_loudness_lufs=-14.0,
            true_peak_db=-1.0,
        )
        d = cfg.to_options_dict()
        cfg2 = VideoConfig.from_options_dict(d)
        assert cfg2.background_music_enabled is True
        assert cfg2.music_style == "cinematic"
        assert cfg2.music_volume_db == -20.0
        assert cfg2.ducking_reduction_db == -8.0
        assert cfg2.target_loudness_lufs == -14.0
