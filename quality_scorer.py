"""quality_scorer.py — ffprobe-based quality gating for generated videos.

Runs a set of checks against the final mp4 and returns a structured
quality_report dict.  The report is persisted as an artifact and shown
in the job detail dashboard.

Usage:
    from quality_scorer import score_video
    report = score_video("video_output/video_viral.mp4", job_id="abc123",
                         expected_aspect="9:16", min_duration_secs=9)
"""
from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

FFPROBE_BIN = "ffprobe"

# Minimum acceptable dimensions for each platform orientation.
MIN_WIDTH_HORIZONTAL = 1280
MIN_HEIGHT_HORIZONTAL = 720
MIN_WIDTH_VERTICAL = 720
MIN_HEIGHT_VERTICAL = 1280


@dataclass
class QualityReport:
    job_id: str
    video_path: str
    generated_at: str = field(default_factory=lambda: datetime.now().isoformat())

    # Scores (0-100)
    overall_score: float = 0.0
    visual_score: float = 0.0
    audio_score: float = 0.0
    platform_score: float = 0.0

    # Metadata (filled by ffprobe)
    duration_secs: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    resolution: Optional[str] = None
    aspect_ratio: Optional[str] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    has_audio: bool = False
    fps: Optional[float] = None
    bitrate_kbps: Optional[float] = None

    # Quality gate
    blocking_issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    approved_for_export: bool = False

    # M13: Advanced audio metrics
    audio: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _run_ffprobe(video_path: str) -> Optional[Dict[str, Any]]:
    """Return parsed ffprobe JSON, or None on failure."""
    cmd = [
        FFPROBE_BIN,
        "-v", "quiet",
        "-print_format", "json",
        "-show_streams",
        "-show_format",
        video_path,
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            logger.warning(f"ffprobe exited {result.returncode}: {result.stderr[:200]}")
            return None
        return json.loads(result.stdout)
    except FileNotFoundError:
        logger.warning("ffprobe not found — quality scoring skipped")
        return None
    except Exception as e:
        logger.warning(f"ffprobe error: {e}")
        return None


def _extract_metadata(probe: Dict[str, Any]) -> Dict[str, Any]:
    """Pull the fields we care about from ffprobe output."""
    meta: Dict[str, Any] = {
        "width": None, "height": None, "duration_secs": None,
        "video_codec": None, "audio_codec": None, "has_audio": False,
        "fps": None, "bitrate_kbps": None,
    }

    fmt = probe.get("format", {})
    try:
        meta["duration_secs"] = float(fmt.get("duration", 0)) or None
    except (TypeError, ValueError):
        pass
    try:
        meta["bitrate_kbps"] = float(fmt.get("bit_rate", 0)) / 1000 or None
    except (TypeError, ValueError):
        pass

    for stream in probe.get("streams", []):
        codec_type = stream.get("codec_type", "")
        if codec_type == "video" and meta["video_codec"] is None:
            meta["video_codec"] = stream.get("codec_name")
            meta["width"] = stream.get("width")
            meta["height"] = stream.get("height")
            # fps from avg_frame_rate e.g. "30/1"
            fps_raw = stream.get("avg_frame_rate", "")
            if "/" in fps_raw:
                try:
                    num, den = fps_raw.split("/")
                    if int(den) > 0:
                        meta["fps"] = round(float(num) / float(den), 2)
                except Exception:
                    pass
        elif codec_type == "audio":
            meta["has_audio"] = True
            if meta["audio_codec"] is None:
                meta["audio_codec"] = stream.get("codec_name")

    return meta


def _analyze_audio_quality(
    video_path: str,
    duration_secs: Optional[float] = None,
    music_applied: bool = False,
    ducking_applied: bool = False,
) -> Dict[str, Any]:
    """Run ffmpeg loudnorm analysis to estimate loudness and detect issues.

    Returns a dict for QualityReport.audio.
    Falls back gracefully if ffprobe/ffmpeg unavailable.
    """
    from video_compositor import FFMPEG_BIN

    result: Dict[str, Any] = {
        "has_audio": False,
        "duration_secs": duration_secs,
        "target_loudness_lufs": -16.0,
        "estimated_loudness_lufs": None,
        "true_peak_db": None,
        "clipping_risk": False,
        "silence_warnings": [],
        "abrupt_ending": False,
        "audio_video_duration_diff_secs": None,
        "music_applied": music_applied,
        "ducking_applied": ducking_applied,
    }

    try:
        # Use ffprobe to check audio presence and get basic stream info
        probe_cmd = [
            FFPROBE_BIN, "-v", "quiet", "-print_format", "json",
            "-show_streams", "-select_streams", "a", video_path,
        ]
        pr = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=15)
        if pr.returncode != 0 or not pr.stdout.strip():
            return result

        streams = json.loads(pr.stdout).get("streams", [])
        if not streams:
            return result

        result["has_audio"] = True
        audio_stream = streams[0]

        # Get audio duration
        audio_dur = None
        try:
            audio_dur = float(audio_stream.get("duration", 0) or 0)
            if audio_dur > 0:
                result["duration_secs"] = audio_dur
        except (ValueError, TypeError):
            pass

        # Check audio vs video duration alignment
        if duration_secs and audio_dur and audio_dur > 0:
            diff = abs(duration_secs - audio_dur)
            result["audio_video_duration_diff_secs"] = round(diff, 2)
            if diff > 2.0:
                result["silence_warnings"].append(
                    f"Audio duration ({audio_dur:.1f}s) differs from video ({duration_secs:.1f}s) by {diff:.1f}s"
                )

        # Estimate loudness via ffmpeg astats (fast, no encode)
        stats_cmd = [
            FFMPEG_BIN, "-i", video_path,
            "-af", "astats=metadata=1:reset=1",
            "-f", "null", "-",
        ]
        sr = subprocess.run(stats_cmd, capture_output=True, text=True, timeout=30)
        stderr = sr.stderr

        # Parse RMS level from astats output (approximation of loudness)
        import re
        rms_match = re.search(r"RMS level dB:\s*([-\d.]+)", stderr)
        if rms_match:
            rms_db = float(rms_match.group(1))
            # Approximate LUFS from RMS (roughly RMS ≈ LUFS + 3 for typical speech)
            estimated_lufs = round(rms_db + 3.0, 1)
            result["estimated_loudness_lufs"] = estimated_lufs
            # Clipping risk: if estimated loudness is very high
            if estimated_lufs > -6.0:
                result["clipping_risk"] = True
            # Check if too quiet
            if estimated_lufs < -30.0:
                result["silence_warnings"].append(
                    f"Audio very quiet (estimated {estimated_lufs} LUFS) — may be inaudible"
                )

        # True peak approximation from peak level
        peak_match = re.search(r"Peak level dB:\s*([-\d.]+)", stderr)
        if peak_match:
            peak_db = float(peak_match.group(1))
            result["true_peak_db"] = round(peak_db, 1)
            if peak_db > -0.5:
                result["clipping_risk"] = True

        # Abrupt ending check: if last 500ms is very loud (no fade)
        # We check this heuristically by looking for quick loudness drop
        result["abrupt_ending"] = False  # can't easily detect without full loudnorm

    except Exception as exc:
        logger.debug(f"_analyze_audio_quality error (non-fatal): {exc}")

    return result


def _aspect_string(width: Optional[int], height: Optional[int]) -> Optional[str]:
    if not width or not height:
        return None
    from math import gcd
    g = gcd(width, height)
    return f"{width // g}:{height // g}"


def score_video(
    video_path: str,
    job_id: str = "",
    expected_aspect: Optional[str] = None,   # "9:16" or "16:9"
    min_duration_secs: float = 9.0,
    music_applied: bool = False,
    ducking_applied: bool = False,
) -> QualityReport:
    """Run quality checks and return a QualityReport.

    Blocking issues abort export; warnings are advisory.
    expected_aspect: "9:16" for vertical, "16:9" for horizontal.
    """
    report = QualityReport(job_id=job_id, video_path=str(video_path))

    path = Path(video_path)
    if not path.exists():
        report.blocking_issues.append(f"Video file not found: {video_path}")
        report.approved_for_export = False
        report.audio = {
            "has_audio": False, "duration_secs": None, "target_loudness_lufs": -16.0,
            "estimated_loudness_lufs": None, "true_peak_db": None, "clipping_risk": False,
            "silence_warnings": [], "abrupt_ending": False, "audio_video_duration_diff_secs": None,
            "music_applied": music_applied, "ducking_applied": ducking_applied,
        }
        return report

    probe = _run_ffprobe(str(path))
    if not probe:
        report.warnings.append("ffprobe unavailable — skipping detailed quality check")
        report.overall_score = 50.0
        report.approved_for_export = True   # can't block if we can't check
        return report

    meta = _extract_metadata(probe)
    report.duration_secs = meta["duration_secs"]
    report.width = meta["width"]
    report.height = meta["height"]
    report.video_codec = meta["video_codec"]
    report.audio_codec = meta["audio_codec"]
    report.has_audio = meta["has_audio"]
    report.fps = meta["fps"]
    report.bitrate_kbps = meta["bitrate_kbps"]

    if report.width and report.height:
        report.resolution = f"{report.width}x{report.height}"
        report.aspect_ratio = _aspect_string(report.width, report.height)

    # ---------- Checks ----------

    # Audio presence (blocking)
    if not report.has_audio:
        report.blocking_issues.append("No audio track found — video would be silent")

    # Duration (blocking)
    if report.duration_secs is not None and report.duration_secs < min_duration_secs:
        report.blocking_issues.append(
            f"Video too short: {report.duration_secs:.1f}s < {min_duration_secs:.1f}s minimum"
        )

    # Aspect ratio (blocking)
    if expected_aspect and report.aspect_ratio:
        # Normalize: "9:16" stays, but "1080:1920" → "9:16"
        if report.aspect_ratio != expected_aspect:
            report.blocking_issues.append(
                f"Aspect ratio mismatch: got {report.aspect_ratio}, expected {expected_aspect}"
            )

    # Resolution (blocking if too low)
    if report.width and report.height:
        vertical = (report.height or 0) > (report.width or 0)
        if vertical:
            if report.width < MIN_WIDTH_VERTICAL or report.height < MIN_HEIGHT_VERTICAL:
                report.blocking_issues.append(
                    f"Resolution too low for vertical: {report.resolution} "
                    f"(min {MIN_WIDTH_VERTICAL}x{MIN_HEIGHT_VERTICAL})"
                )
        else:
            if report.width < MIN_WIDTH_HORIZONTAL or report.height < MIN_HEIGHT_HORIZONTAL:
                report.blocking_issues.append(
                    f"Resolution too low for horizontal: {report.resolution} "
                    f"(min {MIN_WIDTH_HORIZONTAL}x{MIN_HEIGHT_HORIZONTAL})"
                )

    # Video codec (warning)
    if report.video_codec and report.video_codec not in ("h264", "hevc", "av1"):
        report.warnings.append(f"Unusual video codec: {report.video_codec}")

    # FPS (warning)
    if report.fps and report.fps < 24:
        report.warnings.append(f"Low frame rate: {report.fps} fps (recommend ≥24)")

    # Bitrate (recommendation)
    if report.bitrate_kbps and report.bitrate_kbps < 2000:
        report.recommendations.append(
            f"Low bitrate ({report.bitrate_kbps:.0f} kbps) — consider increasing for TikTok uploads"
        )

    # ---------- Scoring ----------

    # Visual score: resolution + codec + fps
    visual = 100.0
    if report.width and report.width < 1080:
        visual -= 20
    if report.fps and report.fps < 24:
        visual -= 15
    if report.video_codec and report.video_codec not in ("h264", "hevc", "av1"):
        visual -= 10
    report.visual_score = max(0.0, visual)

    # Audio score: presence + codec
    audio = 100.0 if report.has_audio else 0.0
    if report.has_audio and report.audio_codec not in ("aac", "mp3", "opus"):
        audio -= 20
    report.audio_score = max(0.0, audio)

    # Platform score: aspect + duration
    platform = 100.0
    if report.blocking_issues:
        platform -= 30 * len([i for i in report.blocking_issues if "aspect" in i or "resolution" in i])
    if report.duration_secs and report.duration_secs < min_duration_secs:
        platform -= 40
    report.platform_score = max(0.0, platform)

    report.overall_score = round(
        (report.visual_score * 0.4 + report.audio_score * 0.35 + report.platform_score * 0.25),
        1,
    )

    report.approved_for_export = len(report.blocking_issues) == 0

    # M13: Advanced audio analysis
    report.audio = _analyze_audio_quality(
        str(path),
        duration_secs=report.duration_secs,
        music_applied=music_applied,
        ducking_applied=ducking_applied,
    )

    # Propagate audio warnings to report-level warnings
    for w in report.audio.get("silence_warnings", []):
        if w not in report.warnings:
            report.warnings.append(w)
    if report.audio.get("clipping_risk"):
        report.warnings.append("Clipping risk detected — check audio levels")

    return report


def save_quality_report(report: QualityReport, output_dir: Path) -> Path:
    """Write quality_report.json to output_dir and return the path."""
    path = output_dir / "quality_report.json"
    path.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    logger.info(
        f"Quality report: score={report.overall_score}, "
        f"approved={report.approved_for_export}, "
        f"blocking={report.blocking_issues}"
    )
    return path
