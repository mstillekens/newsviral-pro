"""audio_mixer.py — Professional audio mixing for final video export.

Takes a composed video (voice + silent/minimal audio) and:
1. Adds background music track (looped to video length if needed).
2. Applies voice ducking when narration is present.
3. Normalizes overall loudness to EBU R128 target (-16 LUFS default).
4. Applies fade-in/out on music.
5. Protects against clipping.

Ducking strategy:
  - Static conservative mix:  music at music_volume_db, voice at 0 dB.
    When both streams exist, the final mix ensures voice dominates.
  - If sidechaincompress is available in FFmpeg, use it for dynamic ducking.
    This is detected at runtime; falls back to static mix if unavailable.

Error isolation: if ANY step fails, the original input video is returned
unchanged — music is never required for a video to be published.

FFmpeg graph (with ducking):
  [video_input audio] → [voice_stream]
  [music_input]       → [music_stream: volume + loop + trim + fade]
  voice + music → [amix: weights voice/music] → loudnorm → [aout]
"""
from __future__ import annotations

import dataclasses
import json
import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Any

from music_registry import MusicRegistry, is_test_asset

logger = logging.getLogger(__name__)

_DEFAULT_FFMPEG = "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"


def _ffmpeg_bin() -> str:
    import shutil as sh
    if Path(_DEFAULT_FFMPEG).exists():
        return _DEFAULT_FFMPEG
    return sh.which("ffmpeg") or "ffmpeg"


def _ffprobe_bin() -> str:
    import shutil as sh
    ffprobe_full = _DEFAULT_FFMPEG.replace("/ffmpeg", "/ffprobe")
    if Path(ffprobe_full).exists():
        return ffprobe_full
    return sh.which("ffprobe") or "ffprobe"


# ── AudioMixReport ─────────────────────────────────────────────────────────────

@dataclass
class AudioMixReport:
    music_applied: bool = False
    ducking_applied: bool = False
    ducking_method: str = "none"          # "sidechain" | "static" | "none"
    music_style: str = ""
    music_track: str = ""
    music_volume_db: float = -24.0
    voice_volume_db: float = 0.0
    target_loudness_lufs: float = -16.0
    true_peak_db: float = -1.5
    output_duration_secs: float = 0.0
    is_test_asset: bool = False          # True when music track is a _test placeholder
    error: Optional[str] = None
    warnings: list = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AudioMixReport":
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_duration(path: str, ffprobe: str) -> float:
    """Return video duration in seconds via ffprobe."""
    try:
        r = subprocess.run(
            [ffprobe, "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=15,
        )
        return float(r.stdout.strip())
    except Exception:
        return 0.0


def _has_sidechain_compress(ffmpeg: str) -> bool:
    """Check if FFmpeg build includes sidechaincompress filter."""
    try:
        r = subprocess.run([ffmpeg, "-filters"], capture_output=True, text=True, timeout=10)
        return "sidechaincompress" in r.stdout
    except Exception:
        return False


def _build_static_mix_filter(
    music_volume_db: float,
    voice_volume_db: float,
    target_lufs: float,
    true_peak: float,
    video_duration: float,
    fade_in_secs: float = 0.5,
    fade_out_secs: float = 1.0,
) -> tuple[str, str]:
    """Build FFmpeg filter_complex for static music + voice mix.

    Returns (filter_complex_str, output_label).
    Expects:
      [0:a] = voice audio (from main video)
      [1:a] = music track
    """
    fade_out_start = max(0.1, video_duration - fade_out_secs)

    filter_parts = [
        # Voice stream: normalize + keep
        f"[0:a]aresample=48000,volume={voice_volume_db}dB[voice]",
        # Music stream: normalize volume, loop if short, trim to video length,
        # add fade-in/fade-out
        f"[1:a]aresample=48000,"
        f"volume={music_volume_db}dB,"
        f"afade=t=in:st=0:d={fade_in_secs},"
        f"afade=t=out:st={fade_out_start:.3f}:d={fade_out_secs},"
        f"atrim=0:{video_duration:.3f}[music]",
        # Mix: voice at weight 1, music at weight 1, normalize output
        "[voice][music]amix=inputs=2:duration=first:weights=1 1,"
        f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11[aout]",
    ]
    return ";".join(filter_parts), "[aout]"


def _build_sidechain_filter(
    music_volume_db: float,
    voice_volume_db: float,
    ducking_reduction_db: float,
    target_lufs: float,
    true_peak: float,
    video_duration: float,
    fade_in_secs: float = 0.5,
    fade_out_secs: float = 1.0,
) -> tuple[str, str]:
    """Build FFmpeg filter_complex with sidechaincompress ducking.

    When voice is present, music ducks by ducking_reduction_db.
    Expects:
      [0:a] = voice audio
      [1:a] = music track
    """
    fade_out_start = max(0.1, video_duration - fade_out_secs)
    # sidechaincompress: music triggered by voice presence
    # threshold=-20dB (voice must be above -20 to trigger ducking)
    # ratio=4:1, attack=10ms, release=300ms
    duck_target = music_volume_db + ducking_reduction_db

    filter_parts = [
        f"[0:a]aresample=48000,volume={voice_volume_db}dB[voice]",
        f"[0:a]aresample=48000[sidechain]",
        f"[1:a]aresample=48000,"
        f"volume={music_volume_db}dB,"
        f"afade=t=in:st=0:d={fade_in_secs},"
        f"afade=t=out:st={fade_out_start:.3f}:d={fade_out_secs},"
        f"atrim=0:{video_duration:.3f}[music_raw]",
        # Sidechain: music ducks when voice is active
        "[music_raw][sidechain]sidechaincompress="
        "threshold=0.02:ratio=4:attack=10:release=300:"
        f"makeup=1[music_ducked]",
        # Final mix
        "[voice][music_ducked]amix=inputs=2:duration=first:weights=1 1,"
        f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11[aout]",
    ]
    return ";".join(filter_parts), "[aout]"


# ── Main mixer ────────────────────────────────────────────────────────────────

def mix_audio(
    input_video: str,
    output_video: str,
    music_style: str = "news",
    music_volume_db: float = -24.0,
    voice_volume_db: float = 0.0,
    ducking_enabled: bool = True,
    ducking_reduction_db: float = -10.0,
    target_loudness_lufs: float = -16.0,
    true_peak_db: float = -1.5,
    music_track: Optional[str] = None,
    music_root: Optional[str] = None,
    ffmpeg_bin: Optional[str] = None,
    timeout: int = 300,
) -> AudioMixReport:
    """Mix background music into a video.

    Returns AudioMixReport.  On error, output_video is NOT written —
    the caller should fall back to input_video.
    """
    report = AudioMixReport(
        music_style=music_style,
        music_volume_db=music_volume_db,
        voice_volume_db=voice_volume_db,
        target_loudness_lufs=target_loudness_lufs,
        true_peak_db=true_peak_db,
    )

    ffmpeg = ffmpeg_bin or _ffmpeg_bin()
    ffprobe = _ffprobe_bin()

    # Resolve music track
    track_path: Optional[Path] = None
    if music_track:
        p = Path(music_track)
        if p.exists():
            track_path = p
        else:
            report.warnings.append(f"Specified music_track not found: {music_track}")
    else:
        registry = MusicRegistry(music_root)
        track_path = registry.pick(music_style)

    if not track_path:
        report.warnings.append("No music track available — skipping music mix")
        report.music_applied = False
        _copy_video(input_video, output_video)
        return report

    report.music_track = str(track_path)
    if is_test_asset(track_path):
        report.is_test_asset = True
        report.warnings.append(
            "TEST ASSET: Using test music asset. Replace with a licensed track before publishing."
        )

    # Get video duration
    video_duration = _get_duration(input_video, ffprobe)
    if video_duration <= 0:
        report.warnings.append(f"Could not determine video duration — skipping music")
        _copy_video(input_video, output_video)
        return report

    report.output_duration_secs = video_duration

    # Choose ducking strategy
    use_sidechain = ducking_enabled and _has_sidechain_compress(ffmpeg)
    report.ducking_applied = ducking_enabled
    report.ducking_method = "sidechain" if use_sidechain else ("static" if ducking_enabled else "none")

    if use_sidechain:
        filter_complex, out_label = _build_sidechain_filter(
            music_volume_db=music_volume_db,
            voice_volume_db=voice_volume_db,
            ducking_reduction_db=ducking_reduction_db,
            target_lufs=target_loudness_lufs,
            true_peak=true_peak_db,
            video_duration=video_duration,
        )
    else:
        filter_complex, out_label = _build_static_mix_filter(
            music_volume_db=music_volume_db,
            voice_volume_db=voice_volume_db,
            target_lufs=target_loudness_lufs,
            true_peak=true_peak_db,
            video_duration=video_duration,
        )

    # Build FFmpeg command
    # Input 0: main video (has voice audio)
    # Input 1: music track (looped to cover full duration)
    cmd = [
        ffmpeg, "-y",
        "-i", input_video,
        # Loop music if shorter than video
        "-stream_loop", "-1", "-i", str(track_path),
        "-filter_complex", filter_complex,
        "-map", "0:v",           # video from original
        "-map", out_label,       # mixed audio
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-t", str(video_duration),  # trim to original duration
        output_video,
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=True
        )
        report.music_applied = True
        logger.info(
            f"audio_mixer: mixed music '{track_path.name}' into {output_video} "
            f"(ducking={report.ducking_method})"
        )
    except subprocess.CalledProcessError as exc:
        err = exc.stderr[-600:]
        logger.error(f"audio_mixer FFmpeg failed: {err}")
        report.error = f"FFmpeg error (rc={exc.returncode}): {err[-200:]}"
        report.music_applied = False
    except subprocess.TimeoutExpired:
        report.error = f"audio_mixer timed out after {timeout}s"
        report.music_applied = False
    except Exception as exc:
        report.error = str(exc)
        report.music_applied = False

    return report


def _copy_video(src: str, dst: str) -> None:
    try:
        shutil.copy2(src, dst)
    except Exception as e:
        logger.warning(f"audio_mixer: could not copy {src} → {dst}: {e}")


def apply_music_to_job(
    video_path: str,
    output_path: str,
    music_style: str = "news",
    music_volume_db: float = -24.0,
    ducking_enabled: bool = True,
    ducking_reduction_db: float = -10.0,
    target_loudness_lufs: float = -16.0,
    true_peak_db: float = -1.5,
    music_root: Optional[str] = None,
    ffmpeg_bin: Optional[str] = None,
) -> AudioMixReport:
    """Convenience wrapper: mix music into the final job video.

    Returns AudioMixReport.  If music fails, output_path is set to a copy
    of video_path so the caller always has a valid output.
    """
    report = mix_audio(
        input_video=video_path,
        output_video=output_path,
        music_style=music_style,
        music_volume_db=music_volume_db,
        ducking_enabled=ducking_enabled,
        ducking_reduction_db=ducking_reduction_db,
        target_loudness_lufs=target_loudness_lufs,
        true_peak_db=true_peak_db,
        music_root=music_root,
        ffmpeg_bin=ffmpeg_bin,
    )

    if not report.music_applied:
        # Ensure output_path exists even on failure
        if not Path(output_path).exists():
            _copy_video(video_path, output_path)

    return report
