import subprocess
from pathlib import Path
from typing import Dict, List, Optional
from dataclasses import dataclass
import logging
import shutil
from datetime import datetime
import json
import re


def _pick_ffmpeg_with_drawtext() -> str:
    """The default `brew install ffmpeg` ships *without* libfreetype, so the
    `drawtext` filter isn't compiled in — branding overlays would silently
    fail. `brew install ffmpeg-full` provides a keg-only build at
    /opt/homebrew/opt/ffmpeg-full/bin that does include drawtext. Prefer it
    when present; otherwise fall back to the PATH ffmpeg and let the brand
    pass handle the absence gracefully."""
    candidate = "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"
    if Path(candidate).exists():
        return candidate
    found = shutil.which("ffmpeg")
    return found or "ffmpeg"


FFMPEG_BIN = _pick_ffmpeg_with_drawtext()

from brand_style import (
    BrandStyle,
    build_bug_filter,
    build_intro_card_cmd,
    build_tiktok_cover_cmd,
    build_lower_third_filter,
    build_outro_card_cmd,
)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@dataclass
class BrandingConfig:
    """Lightweight legacy wrapper kept for backwards compat with code that
    expects `colors=...`. The real brand definition is now `BrandStyle` in
    brand_style.py — this class just forwards into it for instantiation."""
    colors: Dict[str, str]
    watermark_text: str = "VOZ DEL PUEBLO"
    watermark_position: str = "bottom-right"
    watermark_opacity: float = 0.7
    vertical: bool = False    # True → 9:16 1080×1920 output for Reels/TikTok/cel
    narrative_mode: str = "anchor_camera"   # see script_writer.NARRATIVE_MODES
    cover_kicker: str = ""    # short kicker text shown above the title on TikTok cover

    def to_brand_style(self) -> BrandStyle:
        kwargs = dict(
            newsroom_name=self.watermark_text,
            primary_hex=self.colors.get("primary", "235B4E").lstrip("#"),
            accent_hex=self.colors.get("accent", "9F2241").lstrip("#"),
            bg_hex=self.colors.get("bg", "000000").lstrip("#"),
        )
        if self.vertical:
            return BrandStyle.vertical(**kwargs)
        return BrandStyle(**kwargs)


class VideoCompositor:
    """Compose video from images and audio using FFmpeg"""

    def __init__(
        self,
        config: BrandingConfig = None,
        news_title: str = "",
        news_source: str = "",
        anchor=None,
    ):
        self.config = config or BrandingConfig(
            colors={
                "primary": "#235B4E",
                "accent": "#9F2241",
                "bg": "#000000",
            }
        )
        self.branding = self.config   # alias used by apply_branding (narrative_mode, cover_kicker)
        self.style: BrandStyle = self.config.to_brand_style()
        self.news_title = news_title or "Noticias QR"
        self.news_source = news_source or self.style.tagline
        self.anchor = anchor   # AnchorCharacter or None
        self.work_dir = Path("video_work")
        self.output_dir = Path("video_output")
        self.work_dir.mkdir(exist_ok=True)
        self.output_dir.mkdir(exist_ok=True)
        self._check_ffmpeg()
        if self.style.font_path:
            logger.info(f"VideoCompositor initialized (brand font: {self.style.font_path})")
        else:
            logger.warning("VideoCompositor: no usable font found; branding overlays disabled")

    def _check_ffmpeg(self):
        """Verify FFmpeg and FFprobe are installed"""
        try:
            subprocess.run([FFMPEG_BIN, "-version"],
                         capture_output=True, check=True, timeout=5)
            subprocess.run(["ffprobe", "-version"],
                         capture_output=True, check=True, timeout=5)
            logger.info("✅ FFmpeg & FFprobe found")
        except Exception as e:
            raise RuntimeError(f"FFmpeg not found: {e}. Install: brew install ffmpeg")

    def compose_with_audio(self, elementos: Dict[str, Dict],
                          background_music: Optional[str] = None,
                          scene_duration: float = 12.0) -> str:
        """Compose final video from per-scene inputs.

        Two input modes — auto-detected from `elementos`:

        1. Video clips (elementos["videos"] populated):
           Each scene is a real mp4 from Seedance. We replace its silent (or
           non-existent) audio track with the matching MiniMax mp3 and concat
           all scenes. Scene duration = clip duration. Audio is trimmed to
           clip length if longer (loudnorm earlier ensures levels match).

        2. Still images (elementos["imagenes"] populated, no videos):
           Original Phase 2 path — loop each image for its audio's duration
           and concat. Used when --no-video.

        Input: {
            "videos":   {"escena_1": "clip1.mp4", ...},  # optional
            "imagenes": {"escena_1": "img1.jpg", ...},   # optional
            "audios":   {"escena_1": "aud1.mp3", ...},
            "metadata": {...}
        }
        """
        logger.info("=" * 70)
        logger.info("🎬 VIDEO COMPOSITION START")
        logger.info("=" * 70)

        videos = elementos.get("videos") or {}
        images = elementos.get("imagenes") or {}
        audios = elementos.get("audios") or {}

        if not audios:
            raise ValueError("Missing audios")
        if not videos and not images:
            raise ValueError("Missing both videos and images — nothing to compose")

        if videos:
            logger.info(f"🎨 Compose path: video clips ({len(videos)} scenes)")
            return self._compose_from_clips(videos, audios, images=images)
        logger.info(f"🎨 Compose path: still images ({len(images)} scenes)")
        return self._compose_from_images(images, audios, scene_duration)

    def _compose_from_clips(
        self, videos: Dict[str, str], audios: Dict[str, str],
        images: Optional[Dict[str, str]] = None,
    ) -> str:
        """Per-scene mux (clip + audio) then concat-demux the scenes.

        Splitting the work this way avoids the OOM we saw with a single 6-input
        filter_complex graph. Each scene's mux is bounded in memory; the final
        concat-demuxer step just copies streams, so it's fast and light.

        Audio is padded with silence (via `apad`) to be at least as long as
        the clip, and `-shortest` makes the output end at the clip's natural
        end. If MiniMax overran the clip duration, the tail is trimmed.
        """
        keys = sorted(videos.keys())

        # 1. One scene mp4 per (clip, audio) pair — uniform codec/res/sar so
        #    concat-demuxer can stream-copy them.
        scene_files: List[Path] = []
        for idx, key in enumerate(keys, start=1):
            raw_clip = videos[key]
            audio_path_str = audios.get(key, "")
            scene_file = self.work_dir / f"scene_{idx:02d}.mp4"

            # Sentinel handling: if Seedance failed for this scene, substitute
            # a Ken Burns still from the reference image (if available), or a
            # branded slate as last resort — so the rest of the video composes.
            if raw_clip == "FAILED":
                logger.warning(f"⚠️  Scene {idx} ({key}) is FAILED — substituting fallback")
                ref_image = (images or {}).get(key, "")
                if ref_image and Path(ref_image).exists():
                    slate_path = self._render_ken_burns(idx, ref_image)
                else:
                    slate_path = self._render_slate(idx, key)
                clip = Path(slate_path).resolve()
            else:
                clip = Path(raw_clip).resolve()

            # If audio failed/sentinel, use silence of the clip's duration.
            if audio_path_str in ("SILENT", ""):
                audio = None
            else:
                audio = Path(audio_path_str).resolve()

            input_args = ["-i", str(clip)]
            if audio and audio.exists():
                input_args += ["-i", str(audio)]
                # Per-scene audio chain (minimal — global processing happens later):
                #   1. aresample 48k:      harmonize sample rate.
                #   2. afade out (100ms):  prevent click at cut point only.
                #                          400ms was too long and created audible
                #                          gaps; acrossfade in the concat step
                #                          handles the actual blend.
                #   3. apad:               silence to fill clip duration.
                #
                # loudnorm and adelay are intentionally removed here.
                # loudnorm operates over the complete audio track post-concat
                # (_loudnorm_two_pass) for accurate measurement. adelay added
                # 300ms of silence that accentuated cuts between scenes.
                audio_dur = self._get_audio_duration(str(audio))
                fade_start = max(0.05, audio_dur - 0.1)
                audio_filter = (
                    "[1:a]aresample=48000,"
                    f"afade=t=out:st={fade_start:.3f}:d=0.1,"
                    "apad[aout]"
                )
                audio_map = ["-map", "[aout]"]
            else:
                input_args += [
                    "-f", "lavfi",
                    "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                ]
                audio_filter = "[1:a]aresample=48000[aout]"
                audio_map = ["-map", "[aout]"]

            cmd = [FFMPEG_BIN, "-y"] + input_args + [
                "-filter_complex",
                f"[0:v]scale={self.style.width}:{self.style.height}:force_original_aspect_ratio=decrease,"
                f"pad={self.style.width}:{self.style.height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={self.style.fps}[vout];"
                + audio_filter,
                "-map", "[vout]",
                *audio_map,
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-shortest",
                str(scene_file),
            ]
            logger.info(f"🎨 Compose scene {idx}/{len(keys)}: {clip.name} + {audio.name if audio else 'silence'}")
            try:
                subprocess.run(cmd, capture_output=True, check=True, timeout=900)
            except subprocess.CalledProcessError as e:
                logger.error(f"❌ Scene {idx} mux failed: {e.stderr.decode()[-800:]}")
                raise
            scene_files.append(scene_file)

        # 2. Concat scenes with acrossfade audio transitions.
        #    Video streams are re-encoded through the concat filter (fast CRF=18);
        #    audio streams are blended with acrossfade=d=0.15 between every pair
        #    of consecutive scenes — this eliminates the hard cuts that resulted
        #    from the old stream-copy approach.
        crossfaded_video = self.work_dir / "composed_crossfaded.mp4"
        logger.info(f"🔀 Concatenating {len(scene_files)} scenes with acrossfade…")
        try:
            self._concat_with_crossfade(scene_files, str(crossfaded_video))
            logger.info(f"✅ Crossfade concat → {crossfaded_video}")
        except subprocess.CalledProcessError as e:
            logger.error(f"❌ Crossfade concat failed: {e.stderr.decode()[-800:]}")
            raise

        # 3. Loudnorm two-pass over the complete audio track.
        #    Pass 1 measures the true integrated LUFS of the whole mix.
        #    Pass 2 applies linear correction with those exact measurements.
        #    This is far more accurate than the old per-scene loudnorm, which
        #    operated on 4-8s windows too short for a reliable EBU R128 reading.
        output_video = self.work_dir / "composed_raw.mp4"
        logger.info("🔊 Loudnorm two-pass on complete audio track…")
        try:
            self._loudnorm_two_pass(str(crossfaded_video), str(output_video))
            logger.info(f"✅ Loudnorm two-pass → {output_video}")
        except subprocess.CalledProcessError as e:
            logger.warning(f"⚠️ Loudnorm two-pass failed, using crossfaded output: {e}")
            output_video = crossfaded_video

        # 4. Branding pass (watermark; falls back to copy if drawtext fails).
        logger.info("🎨 Applying brand pass…")
        branded_video = self.work_dir / "composed_branded.mp4"
        self.apply_branding(str(output_video), str(branded_video))
        return str(branded_video)

    def _concat_with_crossfade(self, scene_files: List[Path], output_path: str) -> None:
        """Concatenate N scene mp4s with acrossfade audio transitions.

        Video: re-encoded through the concat filter (same CRF/codec as scenes).
        Audio: chain of acrossfade=d=0.15:c1=tri:c2=tri between consecutive
               scenes, then re-encoded as AAC 192k.

        For N scenes, (N-1) acrossfade operations are chained:
            [0:a][1:a]acrossfade[ac1]; [ac1][2:a]acrossfade[ac2]; ... [aout]

        Total audio duration = sum(scene_durations) - (N-1) × 0.15 s.
        """
        n = len(scene_files)
        input_args: List[str] = []
        for f in scene_files:
            input_args += ["-i", str(f.resolve())]

        # ── Video concat ─────────────────────────────────────────────────────
        v_inputs = "".join(f"[{i}:v]" for i in range(n))
        video_part = f"{v_inputs}concat=n={n}:v=1:a=0[vout]"

        # ── Audio acrossfade chain ────────────────────────────────────────────
        if n == 1:
            audio_part = "[0:a]anull[aout]"
        else:
            parts: List[str] = []
            prev_label = "0:a"
            for i in range(1, n):
                out_label = f"ac{i}" if i < n - 1 else "aout"
                parts.append(
                    f"[{prev_label}][{i}:a]"
                    f"acrossfade=d=0.15:c1=tri:c2=tri"
                    f"[{out_label}]"
                )
                prev_label = out_label
            audio_part = ";".join(parts)

        filter_complex = f"{video_part};{audio_part}"

        cmd = [
            FFMPEG_BIN, "-y",
            *input_args,
            "-filter_complex", filter_complex,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            output_path,
        ]
        logger.info(
            f"🔀 _concat_with_crossfade: {n} scenes, "
            f"acrossfade d=0.15 × {max(0, n-1)} transitions"
        )
        subprocess.run(cmd, capture_output=True, check=True, timeout=1800)

    def _loudnorm_two_pass(self, input_video: str, output_video: str) -> None:
        """EBU R128 loudnorm two-pass over the full video's audio track.

        Pass 1: measure true integrated LUFS, true peak, LRA, threshold, and
                offset of the complete audio (not per-scene windows).
        Pass 2: apply linear loudnorm with the measured values so the gain
                correction is perfectly accurate.

        Video stream is stream-copied (no re-encode).
        """
        # ── Pass 1: measure ──────────────────────────────────────────────────
        result = subprocess.run(
            [
                FFMPEG_BIN, "-i", input_video,
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
                "-f", "null", "-",
            ],
            capture_output=True, text=True, timeout=300,
        )
        # FFmpeg writes the JSON to stderr.
        stderr = result.stderr
        json_match = re.search(r"\{[^}]+\}", stderr, re.DOTALL)
        measured: dict = {}
        if json_match:
            try:
                measured = json.loads(json_match.group(0))
            except json.JSONDecodeError:
                logger.warning("⚠️ loudnorm pass-1: could not parse JSON — falling back to single-pass")

        # ── Pass 2: apply ────────────────────────────────────────────────────
        if (
            measured.get("input_i")
            and measured.get("input_tp")
            and measured.get("input_lra")
            and measured.get("input_thresh")
            and measured.get("target_offset")
        ):
            ln_filter = (
                "loudnorm=I=-16:TP=-1.5:LRA=11"
                f":measured_I={measured['input_i']}"
                f":measured_TP={measured['input_tp']}"
                f":measured_LRA={measured['input_lra']}"
                f":measured_thresh={measured['input_thresh']}"
                f":offset={measured['target_offset']}"
                ":linear=true:print_format=summary"
            )
            logger.info(
                f"🔊 loudnorm two-pass: measured {measured['input_i']} LUFS → target -16 LUFS"
            )
        else:
            ln_filter = "loudnorm=I=-16:TP=-1.5:LRA=11"
            logger.warning("⚠️ loudnorm two-pass: no measured values, using single-pass fallback")

        subprocess.run(
            [
                FFMPEG_BIN, "-y", "-i", input_video,
                "-af", ln_filter,
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                output_video,
            ],
            capture_output=True, check=True, timeout=600,
        )

    def _compose_from_images(
        self,
        images: Dict[str, str],
        audios: Dict[str, str],
        scene_duration: float,
    ) -> str:
        """Original Phase 2 path: loop each still image over its audio."""
        scenes = []
        for key in sorted(images.keys()):
            img_path = Path(images[key]).resolve()
            audio_path_str = audios.get(key, "")
            audio_path = Path(audio_path_str).resolve() if audio_path_str else None
            dur = self._get_audio_duration(str(audio_path)) if audio_path and audio_path.exists() else scene_duration
            scenes.append((img_path, audio_path, dur))

        input_args: List[str] = []
        for img_path, audio_path, dur in scenes:
            input_args += ["-loop", "1", "-t", f"{dur:.3f}", "-i", str(img_path)]
            if audio_path and audio_path.exists():
                input_args += ["-i", str(audio_path)]
            else:
                input_args += [
                    "-f", "lavfi", "-t", f"{dur:.3f}",
                    "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                ]

        filter_parts: List[str] = []
        concat_inputs: List[str] = []
        for idx in range(len(scenes)):
            v_in = idx * 2
            a_in = idx * 2 + 1
            filter_parts.append(
                f"[{v_in}:v]scale={self.style.width}:{self.style.height}:force_original_aspect_ratio=decrease,"
                f"pad={self.style.width}:{self.style.height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={self.style.fps}[v{idx}]"
            )
            concat_inputs.append(f"[v{idx}][{a_in}:a]")
        filter_parts.append(
            "".join(concat_inputs) + f"concat=n={len(scenes)}:v=1:a=1[v][a]"
        )
        filter_complex = ";".join(filter_parts)

        output_video = self.work_dir / "composed_raw.mp4"
        cmd = [FFMPEG_BIN, "-y"] + input_args + [
            "-filter_complex", filter_complex,
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            str(output_video),
        ]

        try:
            subprocess.run(cmd, capture_output=True, check=True, timeout=7200)
            logger.info(f"✅ Video composed: {output_video}")
        except subprocess.CalledProcessError as e:
            logger.error(f"❌ Composition failed: {e.stderr.decode()[-1000:]}")
            raise

        logger.info("🎨 Applying brand pass...")
        branded_video = self.work_dir / "composed_branded.mp4"
        self.apply_branding(str(output_video), str(branded_video))
        return str(branded_video)

    def _render_slate(self, scene_idx: int, message: str) -> str:
        """Render a 5s solid slate with a message. Used when an upstream
        scene fails (e.g. Seedance returns FAILED sentinel) so the
        compositor can still produce a complete video instead of crashing.

        Returns the local mp4 path."""
        slate_file = self.work_dir / f"slate_{scene_idx:02d}.mp4"
        font = self.style.font_path or "/System/Library/Fonts/Supplemental/Arial.ttf"
        primary = self.style.primary_hex
        text = message.replace("'", "")[:50]
        vf = (
            f"drawbox=x=0:y=0:w=iw:h=ih:color=0x{primary}:t=fill,"
            f"drawtext=fontfile='{font}':text='{text}':"
            f"x=(w-text_w)/2:y=(h-text_h)/2:fontsize=64:fontcolor=white"
        )
        cmd = [
            FFMPEG_BIN, "-y",
            "-f", "lavfi", "-t", "5",
            "-i", f"color=c=0x{primary}:s={self.style.width}x{self.style.height}:r={self.style.fps}",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            str(slate_file),
        ]
        subprocess.run(cmd, capture_output=True, check=True, timeout=60)
        logger.info(f"🛑 Slate rendered: {slate_file}")
        return str(slate_file)

    def _render_ken_burns(self, scene_idx: int, image_path: str, duration: float = 8.0) -> str:
        """Animate a still reference image with a Ken Burns zoom-pan effect.

        Used as a graceful fallback when Seedance fails: the reference image
        is far more informative than a blank teal slate.  The effect is a
        slow 15 % zoom-in from centre so motion graphics tools won't flag it
        as a frozen frame.
        """
        kb_file = self.work_dir / f"kb_{scene_idx:02d}.mp4"
        w, h = self.style.width, self.style.height
        fps = self.style.fps
        total_frames = int(duration * fps)

        # zoompan: start at 1.0, end at 1.15, centre-anchored.
        # d = total frames; s = output resolution.
        zoom_expr = f"'min(zoom+0.0008,1.15)'"
        x_expr = "'iw/2-(iw/zoom/2)'"
        y_expr = "'ih/2-(ih/zoom/2)'"
        vf = (
            f"scale={w*2}:{h*2}:flags=lanczos,"
            f"zoompan=z={zoom_expr}:x={x_expr}:y={y_expr}:d={total_frames}:s={w}x{h}:fps={fps},"
            "setsar=1"
        )
        cmd = [
            FFMPEG_BIN, "-y",
            "-loop", "1", "-t", str(duration), "-i", image_path,
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-an",
            str(kb_file),
        ]
        subprocess.run(cmd, capture_output=True, check=True, timeout=120)
        logger.info(f"🖼  Ken Burns fallback rendered: {kb_file}")
        return str(kb_file)

    def _get_audio_duration(self, audio_path: str) -> float:
        """Get duration of audio file in seconds"""
        try:
            cmd = [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                audio_path
            ]

            result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
            return float(result.stdout.strip())
        except Exception as e:
            logger.warning(f"Could not determine duration, using default: {e}")
            return 12.0

    def apply_branding(self, input_video: str, output_video: str) -> str:
        """Wrap the composed video with the newsroom brand pass:
        - desaturated/contrast grade
        - top-right 'VOZ DEL PUEBLO' bug
        - lower third with news title + source
        - 2s intro card and 2s outro card concatenated at the ends

        If the system has no usable font (style.font_path is None), this falls
        back to a simple copy so the pipeline never breaks on a font-less host.
        """
        if not self.style.font_path:
            logger.warning("Branding skipped (no font available); copying through")
            subprocess.run(["cp", input_video, output_video], check=True)
            return output_video

        graded_path = self.work_dir / "branded_graded.mp4"
        intro_path = self.work_dir / "card_intro.mp4"
        outro_path = self.work_dir / "card_outro.mp4"
        wrapped_path = Path(output_video)

        # 1. Grade + overlays in one pass.
        grade = self.style.grade_filter
        lower_third = build_lower_third_filter(self.style, self.news_title, self.news_source)
        bug = build_bug_filter(self.style)
        chain = ",".join(part for part in [grade, lower_third, bug] if part)
        cmd = [
            FFMPEG_BIN, "-y",
            "-i", input_video,
            "-vf", chain,
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            str(graded_path),
        ]
        logger.info("🎨 Brand pass: grade + lower-third + bug")
        try:
            subprocess.run(cmd, capture_output=True, check=True, timeout=1800)
        except subprocess.CalledProcessError as e:
            logger.warning(f"Brand pass failed, copying through: {e.stderr.decode()[-500:]}")
            subprocess.run(["cp", input_video, output_video], check=True)
            return output_video

        # 2. Render intro + outro cards. In voiceover_only mode we use a
        #    flat TikTok-style cover (no iris animation, no anchor signature
        #    lines) — the brand requirement for vertical scroll-stopping
        #    content. Other modes keep the looney-tunes iris cards.
        narrative_mode = getattr(self.branding, "narrative_mode", "anchor_camera")
        if narrative_mode == "voiceover_only":
            intro_cmd = build_tiktok_cover_cmd(
                self.style, intro_path, self.news_title,
                kicker=getattr(self.branding, "cover_kicker", ""),
                duration_s=self.style.intro_seconds,
            )
            # Same TikTok-style card for outro, no anchor signature line.
            outro_cmd = build_tiktok_cover_cmd(
                self.style, outro_path,
                title=self.style.newsroom_name,
                kicker="",
                duration_s=self.style.outro_seconds,
            )
        else:
            intro_cmd = build_intro_card_cmd(
                self.style, intro_path, self.news_title, self.news_source, anchor=self.anchor
            )
            outro_cmd = build_outro_card_cmd(self.style, outro_path, anchor=self.anchor)
        if not intro_cmd or not outro_cmd:
            # If we suddenly can't build cards, just return the graded body.
            logger.warning("Intro/outro skipped; returning graded body only")
            subprocess.run(["cp", str(graded_path), output_video], check=True)
            return output_video

        try:
            logger.info("🎬 Rendering intro card")
            subprocess.run(intro_cmd, capture_output=True, check=True, timeout=300)
            logger.info("🎬 Rendering outro card")
            subprocess.run(outro_cmd, capture_output=True, check=True, timeout=300)
        except subprocess.CalledProcessError as e:
            logger.warning(f"Card render failed, skipping wrap: {e.stderr.decode()[-500:]}")
            subprocess.run(["cp", str(graded_path), output_video], check=True)
            return output_video

        # 3. Concat intro + body + outro via the demuxer (stream copy).
        concat_list = self.work_dir / "wrap_concat.txt"
        concat_list.write_text(
            f"file '{intro_path.resolve()}'\n"
            f"file '{graded_path.resolve()}'\n"
            f"file '{outro_path.resolve()}'\n"
        )
        cmd = [
            FFMPEG_BIN, "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_list),
            "-c", "copy",
            str(wrapped_path),
        ]
        try:
            subprocess.run(cmd, capture_output=True, check=True, timeout=600)
            logger.info(f"✅ Branded with intro/outro: {wrapped_path}")
            return str(wrapped_path)
        except subprocess.CalledProcessError as e:
            logger.warning(f"Intro/outro concat failed: {e.stderr.decode()[-500:]}")
            subprocess.run(["cp", str(graded_path), output_video], check=True)
            return output_video

    def normalize_audio(self, audio_path: str, output_path: Optional[str] = None) -> str:
        """Normalize audio levels"""
        if not output_path:
            output_path = str(self.work_dir / f"norm_{Path(audio_path).name}")

        logger.info(f"🔊 Normalizing audio: {audio_path}")

        cmd = [
            FFMPEG_BIN, "-y",
            "-i", audio_path,
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
            output_path
        ]

        try:
            subprocess.run(cmd, capture_output=True, check=True, timeout=600)
            logger.info(f"✅ Audio normalized: {output_path}")
            return output_path
        except Exception as e:
            logger.warning(f"Audio normalization failed: {e}")
            return audio_path

    def apply_global_audio_qa(self, input_video: str, output_video: str) -> str:
        """Apply a global 500ms fade-out on the final composite audio.

        Each scene already has its own 400ms per-scene fade, but the outro
        card is generated with anullsrc (silence) and ends abruptly after
        the stream-copy concat. This pass adds one final fade that prevents
        the hard click at the very end of the exported file.

        Video stream is stream-copied (no re-encode), so this is fast.
        """
        total_dur = self._get_audio_duration(input_video)
        fade_start = max(0.0, total_dur - 0.5)
        cmd = [
            FFMPEG_BIN, "-y",
            "-i", input_video,
            "-af", f"afade=t=out:st={fade_start:.3f}:d=0.5",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            output_video,
        ]
        try:
            subprocess.run(cmd, capture_output=True, check=True, timeout=300)
            logger.info(f"🔊 Global audio QA: fade-out at {fade_start:.1f}s")
        except subprocess.CalledProcessError as e:
            logger.warning(f"Global audio QA failed, copying through: {e.stderr.decode()[-300:]}")
            import shutil as _shutil
            _shutil.copy2(input_video, output_video)
        return output_video

    def export_mp4(self, video_path: str,
                   bitrate: Optional[str] = None,
                   resolution: Optional[str] = None) -> Dict:
        """Export final MP4 video. Defaults pulled from the active BrandStyle
        so a 9:16 vertical pipeline exports at 1080×1920 (not 1920×1080).

        Belt-and-suspenders audio safety on the final encode:
          - apad: ensure the audio track is at least as long as the video
            (prevents a black hole at the tail that some players glitch on)
          - afade=t=out 600ms before end: clean cinematic close, no clicks
          - loudnorm: broadcast standard, prevents loud surprises
        """
        bitrate = bitrate or self.style.bitrate
        resolution = resolution or f"{self.style.width}x{self.style.height}"
        logger.info(f"📤 Exporting MP4...")
        logger.info(f"   Resolution: {resolution}")
        logger.info(f"   Bitrate: {bitrate}")

        # Audio QA pass: global fade-out on the branded composite before encode.
        qa_path = self.work_dir / "composed_qa.mp4"
        video_path = self.apply_global_audio_qa(video_path, str(qa_path))

        output_file = self.output_dir / "video_viral.mp4"

        width, height = resolution.split("x")

        # Build the audio filter chain with a tail-anchored fade-out.
        # `afade=t=out` with `st=<input-duration - 0.6>` cleanly closes the
        # last 600ms of audio, on top of the per-scene 400ms fades already
        # applied during composition. This is the final firewall against
        # the "ruido trabado al final" issue we observed.
        dur_s = self._probe_duration_seconds(video_path)
        af_chain_parts = []
        if dur_s and dur_s > 1.0:
            fade_start = max(0.1, dur_s - 0.6)
            af_chain_parts.append(f"afade=t=out:st={fade_start:.3f}:d=0.6")
        # Always apply loudnorm at export for consistency.
        af_chain_parts.append("loudnorm=I=-16:TP=-1.5:LRA=11")
        af_chain = ",".join(af_chain_parts)

        cmd = [
            FFMPEG_BIN, "-y",
            "-i", video_path,
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-b:v", bitrate,
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease",
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "48000",
            "-af", af_chain,
            str(output_file)
        ]

        start = datetime.now()
        logger.info("🔄 Encoding video (this may take a while)...")

        try:
            subprocess.run(cmd, capture_output=True, check=True, timeout=7200)
            elapsed = (datetime.now() - start).total_seconds() / 60

            file_size = output_file.stat().st_size / (1024*1024)
            duration = self._get_video_duration(str(output_file))

            resultado = {
                "video_path": str(output_file),
                "duration": duration,
                "resolution": resolution,
                "file_size_mb": round(file_size, 2),
                "bitrate": bitrate,
                "export_time_minutes": round(elapsed, 1),
                "status": "ready_for_publication",
                "timestamp": datetime.now().isoformat()
            }

            logger.info("="*70)
            logger.info("✅ VIDEO EXPORT COMPLETE")
            logger.info(f"   File: {output_file}")
            logger.info(f"   Size: {file_size:.1f}MB")
            logger.info(f"   Duration: {duration}")
            logger.info(f"   Export time: {elapsed:.1f} minutes")
            logger.info("="*70)

            return resultado

        except subprocess.CalledProcessError as e:
            logger.error(f"❌ Export failed: {e.stderr.decode()}")
            raise

    def _probe_duration_seconds(self, video_path: str) -> Optional[float]:
        """Return container duration in seconds, or None if probe fails."""
        try:
            cmd = [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                video_path,
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True, check=True, timeout=30
            )
            return float(result.stdout.strip())
        except Exception as e:
            logger.warning(f"ffprobe duration failed: {e}")
            return None

    def _get_video_duration(self, video_path: str) -> str:
        """Get video duration as MM:SS"""
        try:
            cmd = [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                video_path
            ]

            result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
            seconds = float(result.stdout.strip())

            mins = int(seconds // 60)
            secs = int(seconds % 60)
            return f"{mins}:{secs:02d}"
        except Exception as e:
            logger.warning(f"Could not determine duration: {e}")
            return "unknown"

    def cleanup(self):
        """Clean up temporary files"""
        logger.info("🧹 Cleaning up temporary files...")
        for file in self.work_dir.glob("*"):
            if file.is_file():
                file.unlink()
        logger.info("✅ Cleanup complete")
