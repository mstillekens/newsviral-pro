"""Replicate orchestration: FLUX images → Seedance video clips → MiniMax audio.

Two execution modes controlled by `ReplicateConfig.enable_video`:

- enable_video=False  (cheap, ~$0.17/video):
    FLUX images + MiniMax audios → compositor loops stills as the video track.
    This is the original Phase 2 path. Kept as the cost-conscious fallback.

- enable_video=True   (default, ~$1.50/video):
    FLUX images → Seedance 1 Pro animates each image into a 5s clip with a
    per-scene motion_prompt. MiniMax audios run in parallel. The compositor
    receives real mp4 clips and just concatenates them with their audios.

The pipeline is structured so audios run in parallel with the FLUX→Seedance
chain — audio is independent and finishes long before Seedance does.
"""
import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import aiohttp
import httpx
import replicate

from spend_logger import record as record_spend
from voice_uploader import resolve_voice_reference
from model_router import VIDEO_MODELS, IMAGE_MODELS, resolve_replicate_video_id

# ── ElevenLabs constants ──────────────────────────────────────────────────────
_ELEVENLABS_API_BASE = "https://api.elevenlabs.io/v1"
# eleven_multilingual_v2 supports previous_request_ids for prosody chaining.
# eleven_v3 does NOT support this feature yet (returns 400 unsupported_model).
_ELEVENLABS_MODEL_ID = "eleven_multilingual_v2"

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
)
logger = logging.getLogger(__name__)


# ---------- Negative prompts ----------

# Global negative prompt applied to every FLUX and Seedance call.
# These are the most common IA artifacts that destroy video credibility.
DEFAULT_NEGATIVE_VISUAL_PROMPT = (
    "text, watermark, logo, signature, subtitles, captions, "
    "blurry, low quality, out of focus, "
    "deformed hands, extra fingers, missing fingers, malformed hands, "
    "distorted anatomy, extra limbs, missing limbs, "
    "disfigured face, bad eyes, cross eyed, asymmetric eyes, "
    "unnatural skin texture, duplicate body parts, "
    "warped background, visual artifacts, "
    "AI generated look, plastic skin, uncanny valley, "
    "distorted text, illegible signs, random letters in frame"
)

# Per-mode negative prompts — appended to DEFAULT_NEGATIVE_VISUAL_PROMPT.
_MODE_NEGATIVE_PROMPTS = {
    "voiceover_only": (
        "talking head, news anchor speaking to camera, lip sync, "
        "presenter behind desk, person speaking directly to camera, "
        "studio set, newsroom backdrop"
    ),
    "anchor_camera": (
        "different person, inconsistent face, second anchor, "
        "distorted mouth, bad lip sync, duplicate presenter, "
        "floating head, disembodied face"
    ),
    "hybrid_reportage": (
        "artificial newsroom, generic stock footage look, "
        "news studio presenter desk, corporate boardroom aesthetic"
    ),
}


def build_negative_prompt(narrative_mode: str = "anchor_camera") -> str:
    """Return the combined negative prompt for the given narrative mode."""
    mode_extra = _MODE_NEGATIVE_PROMPTS.get(narrative_mode, "")
    if mode_extra:
        return DEFAULT_NEGATIVE_VISUAL_PROMPT + ", " + mode_extra
    return DEFAULT_NEGATIVE_VISUAL_PROMPT


@dataclass
class ReplicateConfig:
    """Configuration for Replicate orchestration."""
    api_token: str
    max_concurrent: int = 10
    rate_limit_per_min: int = 5     # Conservative default for free-tier accounts
                                     # (<$5 credit = 1 burst / ~6 per min on Replicate).
                                     # Override to 50+ once you've added credit.
    timeout_image_min: int = 15
    timeout_audio_min: int = 5
    timeout_video_min: int = 10
    max_retries: int = 3
    skip_replicate: bool = False

    # Phase 4: image → video
    enable_video: bool = True
    video_model: str = "seedance-1-pro"   # model_router key, NOT a raw Replicate ID
    video_duration: int = 8
    video_resolution: str = "1080p"
    video_aspect_ratio: str = "16:9"   # keep horizontal for now; 9:16 is a v2 flag

    # Phase 12: lip-sync (Wav2Lip via devxpy/cog-wav2lip)
    enable_lip_sync: bool = False
    lip_sync_model: str = "devxpy/cog-wav2lip"
    timeout_lip_sync_min: int = 8

    # Voice model selection: "minimax" (default) | "xtts-v2" | "elevenlabs"
    # XTTS v2: voice cloning from a reference audio file (6-30s of clean speech).
    # Set XTTS_VOICE_<ANCHOR_ID_UPPER> env vars or drop files in anchor_voices/.
    voice_model: str = "minimax"
    xtts_language: str = "es"        # BCP-47 language code for XTTS output
    xtts_cleanup_voice: bool = False  # denoise reference audio (for mic recordings)

    # Negative prompts — reduces AI artifacts (deformed hands, text in frame, etc.)
    # Set to "" to disable globally if a specific model doesn't support it.
    narrative_mode: str = "anchor_camera"   # used to pick mode-specific negative prompt
    use_negative_prompts: bool = True


class RateLimiter:
    """Simple rate limiter for API calls."""

    def __init__(self, requests_per_minute: int):
        self.rate = requests_per_minute
        self.min_interval = 60.0 / requests_per_minute
        self.last_request = 0

    async def acquire(self):
        elapsed = time.time() - self.last_request
        if elapsed < self.min_interval:
            await asyncio.sleep(self.min_interval - elapsed)
        self.last_request = time.time()


def _is_rate_limit_error(exc: Exception) -> bool:
    """Detect Replicate's 429 / throttled responses across SDK versions."""
    msg = str(exc).lower()
    return "429" in msg or "throttled" in msg or "rate limit" in msg


def _is_model_unavailable_error(exc: Exception) -> bool:
    """Detect errors that mean the model itself doesn't exist or isn't accessible.

    These should NOT be retried — the model is gone, not temporarily busy.
    """
    msg = str(exc).lower()
    return (
        "not found" in msg or
        "404" in msg or
        "model not found" in msg or
        "does not exist" in msg or
        "no such model" in msg or
        "model is not available" in msg
    )


async def _backoff_for_rate_limit(label: str, attempt: int) -> None:
    """Replicate's free-tier (< $5 credit) caps at 1 burst / 6 per minute and
    resets every ~10 seconds. Wait 13s to be safely past the reset window."""
    wait = 13 + 3 * (attempt - 1)
    logger.warning(f"⏳ {label} rate-limited (rl-retry {attempt}); sleeping {wait}s")
    await asyncio.sleep(wait)


class ReplicateOrchestrator:
    """Parallel FLUX + Seedance + MiniMax orchestrator."""

    def __init__(self, config: ReplicateConfig):
        self.config = config
        if not config.skip_replicate:
            self.client = replicate.Client(api_token=config.api_token)
        self.rate_limiter = RateLimiter(config.rate_limit_per_min)
        self.output_dir = Path("replicate_outputs")
        self.output_dir.mkdir(exist_ok=True)
        logger.info(
            f"ReplicateOrchestrator initialized (enable_video={config.enable_video})"
        )

    # ----- IMAGES (FLUX) -----

    async def _generate_image_url(
        self,
        prompt: str,
        index: int,
        reference_image_url: Optional[str] = None,
        anchor_portrait_url: Optional[str] = None,
    ) -> str:
        """Generate (or return) an image URL for Seedance's first frame.

        Three modes, in priority order:
        - anchor_portrait_url=<url> → SKIP FLUX entirely and return the
          cached anchor portrait URL. The anchor looks the SAME in every
          video. This is the brand-consistency win.
        - reference_image_url=<url> → flux-canny-pro with the URL as
          control_image. Preserves the composition of a real news photo
          while applying the style prompt. Used to caricaturize event
          shots so the subjects remain recognizable.
        - neither → plain text-to-image via flux-pro.
        """
        if anchor_portrait_url:
            logger.info(f"🎭 [IMG-{index+1}] using cached anchor portrait (FLUX skipped)")
            return anchor_portrait_url

        use_canny = bool(reference_image_url)
        model = IMAGE_MODELS["flux-canny-pro"].replicate_id if use_canny else IMAGE_MODELS["flux-pro"].replicate_id

        rl_retries = 0  # rate-limit retries don't count against real failures
        attempt = 0
        while attempt < self.config.max_retries:
            try:
                await self.rate_limiter.acquire()
                mode = "CANNY+ref" if use_canny else "TXT"
                logger.info(f"🎨 [IMG-{index+1}] FLUX {mode} (try {attempt+1}/{self.config.max_retries})")

                if self.config.skip_replicate:
                    mock = self.output_dir / f"img_{index+1}_mock.jpg"
                    mock.touch()
                    return f"mock://{mock}"

                neg = (
                    build_negative_prompt(self.config.narrative_mode)
                    if self.config.use_negative_prompts else ""
                )
                if use_canny:
                    # flux-canny-pro: still uses guidance/steps
                    inputs = {
                        "prompt": prompt[:500],
                        "control_image": reference_image_url,
                        "guidance": 30,
                        "steps": 50,
                        "output_format": "jpg",
                    }
                    if neg:
                        inputs["negative_prompt"] = neg[:500]
                else:
                    # flux-2-pro: no guidance/steps params — aspect_ratio + output_format only
                    flux_aspect = self.config.video_aspect_ratio  # "9:16" or "16:9"
                    inputs = {
                        "prompt": prompt[:500],
                        "aspect_ratio": flux_aspect,
                        "output_format": "jpg",
                        "output_quality": 90,
                        "safety_tolerance": 3,
                    }

                output = await asyncio.wait_for(
                    asyncio.to_thread(self.client.run, model, input=inputs),
                    timeout=self.config.timeout_image_min * 60 + 30,
                )
                url = str(output)
                record_spend(model, scene=f"escena_{index+1}")
                logger.info(f"✅ [IMG-{index+1}] URL: {url[:80]}")
                return url

            except asyncio.TimeoutError as _e:
                logger.warning(f"⏱  [IMG-{index+1}] Timeout (try {attempt+1})")
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise
            except Exception as e:
                if _is_rate_limit_error(e):
                    rl_retries += 1
                    if rl_retries > 10:
                        raise
                    await _backoff_for_rate_limit(f"IMG-{index+1}", rl_retries)
                    continue   # don't advance attempt — rate limits are transient
                logger.error(f"❌ [IMG-{index+1}] {e}")
                # Canny-specific failures (e.g. unreadable control_image) →
                # retry once without canny so the pipeline doesn't stall.
                if use_canny and attempt == self.config.max_retries - 2:
                    logger.warning(f"⚠️  [IMG-{index+1}] canny failing, falling back to text-only")
                    use_canny = False
                    model = IMAGE_MODELS["flux-pro"].replicate_id
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise

    async def _generate_and_download_image(self, prompt: str, index: int) -> str:
        """FLUX → URL → local file. Returns local path string."""
        url = await self._generate_image_url(prompt, index)
        if url.startswith("mock://"):
            return url[len("mock://"):]
        local = await self._download_file(url, f"img_{index+1}.jpg")
        return str(local)

    async def generate_image_batch(self, prompts: List[str]) -> Dict[str, str]:
        """Parallel FLUX gen + local download. {scene_N: local_path}."""
        logger.info(f"📷 Image batch: {len(prompts)} prompts")
        tasks = [self._generate_and_download_image(p, i) for i, p in enumerate(prompts)]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        out: Dict[str, str] = {}
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                logger.error(f"❌ Image {i+1}: {r}")
            else:
                out[f"escena_{i+1}"] = r
        logger.info(f"✅ Images: {len(out)}/{len(prompts)}")
        return out

    async def generate_image_url_batch(
        self,
        prompts: List[str],
        reference_image_urls: Optional[List[Optional[str]]] = None,
        anchor_portrait_urls: Optional[List[Optional[str]]] = None,
    ) -> Dict[str, str]:
        """Parallel FLUX gen returning URLs only. Used as input to Seedance.

        Per-scene options (i is the scene index):
          anchor_portrait_urls[i]   → use the cached anchor portrait URL
                                       directly. FLUX is skipped for that
                                       scene (saves $0.055 + ensures the
                                       anchor looks the same every time).
          reference_image_urls[i]   → flux-canny-pro with the URL as
                                       control_image (preserves composition
                                       of a real news photo).
          neither                   → plain text-to-image flux-pro.
        """
        logger.info(f"📷 Image URL batch: {len(prompts)} prompts")
        if reference_image_urls is None:
            reference_image_urls = [None] * len(prompts)
        if anchor_portrait_urls is None:
            anchor_portrait_urls = [None] * len(prompts)
        tasks = [
            self._generate_image_url(
                p, i,
                reference_image_url=reference_image_urls[i] if i < len(reference_image_urls) else None,
                anchor_portrait_url=anchor_portrait_urls[i] if i < len(anchor_portrait_urls) else None,
            )
            for i, p in enumerate(prompts)
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        out: Dict[str, str] = {}
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                logger.error(f"❌ ImageURL {i+1}: {r}")
            else:
                out[f"escena_{i+1}"] = r
        logger.info(f"✅ Image URLs: {len(out)}/{len(prompts)}")
        return out

    # ----- VIDEO CLIPS (Seedance) -----

    async def _animate_single(self, image_url: str, motion_prompt: str, index: int) -> str:
        """Seedance (or other video model) image-to-video. Returns local mp4 path."""
        rl_retries = 0
        attempt = 0
        # Resolve raw Replicate model ID from the model_router key.
        try:
            replicate_video_id = resolve_replicate_video_id(self.config.video_model)
        except ValueError as e:
            logger.error(f"❌ [VID-{index+1}] {e}")
            raise
        active_model_key = self.config.video_model
        while attempt < self.config.max_retries:
            try:
                await self.rate_limiter.acquire()
                logger.info(
                    f"🎬 [VID-{index+1}] {active_model_key} (try {attempt+1}/{self.config.max_retries}) "
                    f"motion={motion_prompt[:60]!r}"
                )

                if self.config.skip_replicate:
                    mock = self.output_dir / f"video_{index+1}_mock.mp4"
                    mock.touch()
                    return str(mock)

                if image_url.startswith("mock://"):
                    mock = self.output_dir / f"video_{index+1}_mock.mp4"
                    mock.touch()
                    return str(mock)

                model_spec = VIDEO_MODELS.get(active_model_key)
                supports_image = model_spec.supports_image_input if model_spec else True
                is_veo = active_model_key.startswith("veo")
                is_seedance2 = active_model_key == "seedance-2-pro"

                # Veo duration must be 4, 6, or 8 — clamp to nearest valid value
                duration_val = self.config.video_duration
                if is_veo:
                    veo_valid = [4, 6, 8]
                    duration_val = min(veo_valid, key=lambda d: abs(d - duration_val))

                video_inputs: Dict = {
                    "prompt": motion_prompt[:500] or "subtle camera push-in, natural light",
                    "duration": duration_val,
                    "aspect_ratio": self.config.video_aspect_ratio,
                }
                if supports_image and image_url and not image_url.startswith("mock://"):
                    video_inputs["image"] = image_url
                # Seedance 2.0 generates native audio — we always disable it since we use MiniMax/Gemini TTS
                if is_seedance2:
                    video_inputs["generate_audio"] = False
                # resolution param: Seedance accepts it, Veo accepts it too (720p/1080p)
                video_inputs["resolution"] = self.config.video_resolution
                if self.config.use_negative_prompts and (model_spec is None or model_spec.supports_negative_prompt):
                    neg = build_negative_prompt(self.config.narrative_mode)
                    video_inputs["negative_prompt"] = neg[:500]
                    logger.debug(f"🚫 [VID-{index+1}] negative_prompt set ({len(neg)} chars)")

                output = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.client.run,
                        replicate_video_id,
                        input=video_inputs,
                    ),
                    timeout=self.config.timeout_video_min * 60 + 60,
                )
                url = str(output)
                record_spend(replicate_video_id, scene=f"escena_{index+1}")
                logger.info(f"✅ [VID-{index+1}] mp4 URL ready")
                local = await self._download_file(url, f"video_{index+1}.mp4")
                return str(local)

            except asyncio.TimeoutError:
                logger.warning(f"⏱  [VID-{index+1}] Timeout (try {attempt+1})")
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise
            except Exception as e:
                if _is_rate_limit_error(e):
                    rl_retries += 1
                    if rl_retries > 10:
                        raise
                    await _backoff_for_rate_limit(f"VID-{index+1}", rl_retries)
                    continue
                if _is_model_unavailable_error(e) and active_model_key != "seedance-1-pro":
                    # Experimental model not available — fall back ONCE to the stable default.
                    logger.warning(
                        f"⚠️  [VID-{index+1}] Model {active_model_key!r} unavailable "
                        f"({e}). Falling back to seedance-1-pro."
                    )
                    active_model_key = "seedance-1-pro"
                    replicate_video_id = resolve_replicate_video_id("seedance-1-pro")
                    attempt = 0   # reset retries for the fallback model
                    continue
                logger.error(f"❌ [VID-{index+1}] {e}")
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise

    # ----- LIP-SYNC (Wav2Lip) -----

    async def _lipsync_single(
        self, video_url: str, audio_url: str, index: int
    ) -> str:
        """Run Wav2Lip on a single (video, audio) pair. Returns local mp4 path.

        Wav2Lip preserves the original video EXCEPT for the mouth/jaw region,
        which it re-renders frame-by-frame to match the audio's phonemes.
        Result: the anchor's mouth actually moves with the words.

        Sensible only for scenes that show a face talking. We invoke this
        only from `apply_lipsync_to_anchor_scenes` which already filters.
        """
        rl_retries = 0
        attempt = 0
        while attempt < self.config.max_retries:
            try:
                await self.rate_limiter.acquire()
                logger.info(f"👄 [LIPSYNC-{index+1}] Wav2Lip (try {attempt+1}/{self.config.max_retries})")

                if self.config.skip_replicate:
                    mock = self.output_dir / f"lipsync_{index+1}_mock.mp4"
                    mock.touch()
                    return str(mock)

                output = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.client.run,
                        self.config.lip_sync_model,
                        input={
                            "face": video_url,
                            "audio": audio_url,
                            "smooth": True,
                            "pads": "0 10 0 0",
                            "fps": 30,
                        },
                    ),
                    timeout=self.config.timeout_lip_sync_min * 60 + 30,
                )
                url = str(output)
                record_spend(self.config.lip_sync_model, scene=f"lipsync_{index+1}")
                logger.info(f"✅ [LIPSYNC-{index+1}] mp4 URL ready")
                local = await self._download_file(url, f"lipsync_{index+1}.mp4")
                return str(local)

            except asyncio.TimeoutError:
                logger.warning(f"⏱  [LIPSYNC-{index+1}] Timeout (try {attempt+1})")
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise
            except Exception as e:
                if _is_rate_limit_error(e):
                    rl_retries += 1
                    if rl_retries > 10:
                        raise
                    await _backoff_for_rate_limit(f"LIPSYNC-{index+1}", rl_retries)
                    continue
                logger.error(f"❌ [LIPSYNC-{index+1}] {e}")
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise

    async def apply_lipsync_to_anchor_scenes(
        self,
        videos: Dict[str, str],
        audios: Dict[str, str],
        is_anchor_scene: List[bool],
    ) -> Dict[str, str]:
        """For each scene marked anchor=True, replace the Seedance clip with
        a Wav2Lip'd version that has mouth motion matching the audio.

        We upload the local video + audio files (the Replicate SDK handles
        the upload automatically when you pass file paths). For non-anchor
        scenes we leave the original Seedance clip untouched.

        Returns a new dict with the same keys; anchor scenes now point at
        the lip-synced mp4, non-anchor scenes at the original Seedance mp4.
        """
        out: Dict[str, str] = dict(videos)
        keys = sorted(videos.keys())
        targets = []
        for i, key in enumerate(keys):
            if i < len(is_anchor_scene) and is_anchor_scene[i]:
                targets.append((i, key))

        if not targets:
            return out

        logger.info(f"👄 Lip-sync: {len(targets)} anchor scene(s)")
        tasks = []
        for i, key in targets:
            video_path = videos.get(key)
            audio_path = audios.get(key)
            if not video_path or not audio_path:
                continue
            # devxpy/cog-wav2lip accepts file handles or URLs. Open the local
            # files so the SDK uploads them.
            tasks.append((key, self._lipsync_with_local_files(video_path, audio_path, i)))

        results = await asyncio.gather(*[t[1] for t in tasks], return_exceptions=True)
        for (key, _), result in zip(tasks, results):
            if isinstance(result, Exception):
                logger.error(f"❌ lip-sync {key}: {result} — keeping original Seedance clip")
                continue
            out[key] = result
        return out

    async def _lipsync_with_local_files(
        self, video_path: str, audio_path: str, index: int
    ) -> str:
        """Wrap _lipsync_single but pass local file paths (which the SDK
        will upload to Replicate). For Wav2Lip we need both face video and
        audio reachable from Replicate's servers, so we let the SDK upload."""
        for attempt in range(self.config.max_retries):
            try:
                await self.rate_limiter.acquire()
                logger.info(f"👄 [LIPSYNC-{index+1}] Wav2Lip (upload+sync, try {attempt+1})")

                if self.config.skip_replicate:
                    mock = self.output_dir / f"lipsync_{index+1}_mock.mp4"
                    mock.touch()
                    return str(mock)

                with open(video_path, "rb") as fv, open(audio_path, "rb") as fa:
                    output = await asyncio.wait_for(
                        asyncio.to_thread(
                            self.client.run,
                            self.config.lip_sync_model,
                            input={
                                "face": fv,
                                "audio": fa,
                                "smooth": True,
                                "pads": "0 10 0 0",
                                "fps": 30,
                            },
                        ),
                        timeout=self.config.timeout_lip_sync_min * 60 + 30,
                    )
                url = str(output)
                record_spend(self.config.lip_sync_model, scene=f"lipsync_{index+1}")
                logger.info(f"✅ [LIPSYNC-{index+1}] mp4 URL ready")
                local = await self._download_file(url, f"lipsync_{index+1}.mp4")
                return str(local)

            except asyncio.TimeoutError:
                logger.warning(f"⏱  [LIPSYNC-{index+1}] Timeout (try {attempt+1})")
                if attempt < self.config.max_retries - 1:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise
            except Exception as e:
                if _is_rate_limit_error(e):
                    await _backoff_for_rate_limit(f"LIPSYNC-{index+1}", attempt + 1)
                    continue
                logger.error(f"❌ [LIPSYNC-{index+1}] {e}")
                if attempt < self.config.max_retries - 1:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise


    async def generate_video_batch(
        self,
        image_urls: Dict[str, str],
        motion_prompts: List[str],
    ) -> Dict[str, str]:
        """Parallel video animations. {scene_N: local_mp4_path}.

        Returns empty dict when video_model is 'disabled' — callers should
        fall back to the still-image compose path in that case.
        """
        if self.config.video_model == "disabled":
            logger.info("🎬 Video model disabled; skipping animation")
            return {}
        logger.info(f"🎬 Video batch: {len(image_urls)} clips via {self.config.video_model}")
        tasks = []
        for i, mp in enumerate(motion_prompts):
            url = image_urls.get(f"escena_{i+1}")
            if not url:
                continue
            tasks.append(self._animate_single(url, mp, i))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        out: Dict[str, str] = {}
        failed: List[str] = []
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                logger.error(f"❌ Video {i+1}: {r}")
                out[f"escena_{i+1}"] = "FAILED"   # sentinel → compositor renders a slate
                failed.append(f"escena_{i+1}")
            else:
                out[f"escena_{i+1}"] = r
        if failed:
            logger.warning(f"⚠️  Substituting slates for {len(failed)} failed scenes: {failed}")
        logger.info(f"✅ Videos: {len(out) - len(failed)}/{len(motion_prompts)}")
        return out

    # ----- AUDIO (ElevenLabs primary / MiniMax fallback) -----

    async def generate_audio_batch(
        self,
        scripts: List[str],
        voice_params: Dict,
        emotions: Optional[List[str]] = None,
        audio_tags_list: Optional[List[List[str]]] = None,
    ) -> Dict[str, str]:
        """Generate audios, routing to ElevenLabs or MiniMax.

        TTS_PROVIDER env var controls the engine (default: "elevenlabs").

        - ElevenLabs path: sequential calls with previous_request_ids chaining
          so each scene inherits prosodic context from prior scenes.
          Falls back to MiniMax if ELEVENLABS_API_KEY / ELEVENLABS_VOICE_ID
          are missing or if the first call fails.
        - MiniMax path: parallel asyncio.gather (original behavior, kept intact).
        """
        logger.info(f"🎤 Audio batch: {len(scripts)} scripts")

        tts_provider = os.environ.get("TTS_PROVIDER", "elevenlabs").lower()

        if tts_provider == "elevenlabs":
            api_key = os.environ.get("ELEVENLABS_API_KEY", "")
            voice_id = os.environ.get("ELEVENLABS_VOICE_ID", "")
            if not api_key or not voice_id:
                logger.warning(
                    "⚠️ TTS_PROVIDER=elevenlabs but ELEVENLABS_API_KEY or "
                    "ELEVENLABS_VOICE_ID not set — falling back to MiniMax"
                )
                tts_provider = "minimax"
            else:
                return await self._generate_audio_batch_elevenlabs(
                    scripts, api_key, voice_id,
                    audio_tags_list=audio_tags_list,
                )

        # ── MiniMax path (original, unchanged) ─────────────────────────────
        emotions = emotions or ["auto"] * len(scripts)
        tasks = [
            self._generate_single_audio(
                s, i, voice_params, emotions[i] if i < len(emotions) else "auto"
            )
            for i, s in enumerate(scripts)
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        out: Dict[str, str] = {}
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                logger.error(f"❌ Audio {i+1}: {r}")
                out[f"escena_{i+1}"] = "SILENT"   # sentinel → compositor uses silence
            else:
                out[f"escena_{i+1}"] = r
        n_ok = sum(1 for v in out.values() if v != "SILENT")
        logger.info(f"✅ Audios: {n_ok}/{len(scripts)}")
        return out

    async def _generate_audio_batch_elevenlabs(
        self,
        scripts: List[str],
        api_key: str,
        voice_id: str,
        audio_tags_list: Optional[List[List[str]]] = None,
    ) -> Dict[str, str]:
        """Sequential ElevenLabs batch: each scene receives previous request IDs.

        Scenes run in order (escena_1 → escena_2 → … → escena_N) so that
        ElevenLabs can use prior audio as prosodic context, producing a
        consistent voice across the entire video.

        If the first scene fails, falls back to MiniMax for ALL scenes so
        no video ever mixes TTS providers (mixing causes worse inconsistency
        than a pure MiniMax run).
        """
        # Apply audio tags and emphasis markers BEFORE sending to ElevenLabs.
        # narration_tags.apply_tags_to_script_batch converts:
        #   *word* → [emphasis]word[/emphasis]
        #   audio_tags[0] → prepended global expression tag (e.g. "[serious] ...")
        #   [pause:X] → preserved as-is
        try:
            from narration_tags import apply_tags_to_script_batch
            processed_scripts = apply_tags_to_script_batch(scripts, audio_tags_list)
            logger.info(
                f"🏷  Audio tags applied to {len(processed_scripts)} scripts "
                f"(audio_tags_list={'present' if audio_tags_list else 'none'})"
            )
        except ImportError:
            logger.warning("narration_tags not available — using raw scripts")
            processed_scripts = scripts

        out: Dict[str, str] = {}
        request_ids_history: List[str] = []
        fallback_to_minimax = False

        for i, script in enumerate(processed_scripts):
            scene_key = f"escena_{i+1}"
            try:
                path, request_id = await self._generate_single_audio_elevenlabs(
                    script=script,
                    index=i,
                    voice_id=voice_id,
                    api_key=api_key,
                    previous_request_ids=request_ids_history.copy(),
                )
                out[scene_key] = path
                if request_id:
                    request_ids_history.append(request_id)
            except Exception as e:
                if i == 0:
                    logger.warning(
                        f"⚠️ ElevenLabs failed on first scene ({e}). "
                        "Falling back to MiniMax for all scenes."
                    )
                    fallback_to_minimax = True
                    break
                else:
                    logger.error(f"❌ Audio {i+1} ElevenLabs: {e}")
                    out[scene_key] = "SILENT"

        if fallback_to_minimax:
            tasks = [
                self._generate_single_audio(s, j, {}, "auto")
                for j, s in enumerate(scripts)
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            out = {}
            for j, r in enumerate(results):
                if isinstance(r, Exception):
                    logger.error(f"❌ Audio {j+1} MiniMax fallback: {r}")
                    out[f"escena_{j+1}"] = "SILENT"
                else:
                    out[f"escena_{j+1}"] = r

        n_ok = sum(1 for v in out.values() if v != "SILENT")
        logger.info(f"✅ Audios: {n_ok}/{len(scripts)}")
        return out

    async def _generate_single_audio_elevenlabs(
        self,
        script: str,
        index: int,
        voice_id: str,
        api_key: str,
        previous_request_ids: Optional[List[str]] = None,
    ) -> Tuple[str, str]:
        """ElevenLabs eleven_multilingual_v2 TTS call with prosody chaining.

        Passes previous_request_ids so ElevenLabs uses prior scene audio as
        acoustic context — this keeps timbre, pace, and pitch consistent
        across scenes without any post-processing.

        Args:
            script: Text to synthesize (up to 5000 chars for eleven_multilingual_v2).
            index: 0-based scene index (for output filename + logging).
            voice_id: ElevenLabs voice ID (set via ELEVENLABS_VOICE_ID).
            api_key: ElevenLabs API key (set via ELEVENLABS_API_KEY).
            previous_request_ids: Request IDs from prior scenes (max 3).

        Returns:
            (output_path, request_id) — caller appends request_id to history
            and passes it as previous_request_ids for the next scene.
        """
        attempt = 0
        while attempt < self.config.max_retries:
            try:
                logger.info(
                    f"🎙 [AUD-{index+1}] ElevenLabs eleven_multilingual_v2 "
                    f"prev_ids={len(previous_request_ids or [])} "
                    f"(try {attempt+1}/{self.config.max_retries})"
                )

                if self.config.skip_replicate:
                    mock = self.output_dir / f"audio_{index+1}_mock.mp3"
                    mock.touch()
                    return str(mock), f"mock-req-id-{index+1}"

                url = f"{_ELEVENLABS_API_BASE}/text-to-speech/{voice_id}"
                headers = {
                    "xi-api-key": api_key,
                    "Content-Type": "application/json",
                    "Accept": "audio/mpeg",
                }
                payload: Dict = {
                    "text": script[:5000],   # eleven_v3 char limit
                    "model_id": _ELEVENLABS_MODEL_ID,
                    "voice_settings": {
                        "stability": 0.5,
                        "similarity_boost": 0.75,
                        "style": 0.3,
                        "use_speaker_boost": True,
                    },
                }
                if previous_request_ids:
                    payload["previous_request_ids"] = previous_request_ids[-3:]

                timeout = self.config.timeout_audio_min * 60 + 30
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(url, json=payload, headers=headers)
                    response.raise_for_status()

                # ElevenLabs returns the request ID in the response header.
                # Try both known header names defensively.
                request_id = (
                    response.headers.get("request-id", "")
                    or response.headers.get("x-request-id", "")
                )

                output_path = self.output_dir / f"audio_{index+1}.mp3"
                output_path.write_bytes(response.content)
                logger.info(
                    f"✅ [AUD-{index+1}] ElevenLabs → {output_path} "
                    f"(req_id={request_id[:12] if request_id else 'N/A'})"
                )
                return str(output_path), request_id

            except Exception as e:
                logger.error(f"❌ [AUD-{index+1}] ElevenLabs attempt {attempt+1}: {e}")
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise

    # MiniMax speech-02-hd's full emotion enum, validated empirically.
    _VALID_EMOTIONS = {
        "auto", "happy", "sad", "angry", "fearful",
        "disgusted", "surprised", "calm", "fluent", "neutral",
    }

    async def _generate_single_audio(
        self, script: str, index: int, voice_params: Dict, emotion: str = "auto"
    ) -> str:
        """Route TTS to MiniMax or XTTS v2 based on voice_model config."""
        if self.config.voice_model == "xtts-v2":
            return await self._generate_single_audio_xtts(script, index, voice_params)
        return await self._generate_single_audio_minimax(script, index, voice_params, emotion)

    async def _generate_single_audio_xtts(
        self, script: str, index: int, voice_params: Dict
    ) -> str:
        """XTTS v2 (lucataco/xtts-v2) — voice cloning from a reference audio URL.

        voice_params must contain 'voice_reference' (URL or local path).
        Falls back to MiniMax if no reference is available.
        """
        raw_ref = voice_params.get("voice_reference", "")
        speaker_url = resolve_voice_reference(raw_ref)

        if not speaker_url:
            logger.warning(
                f"[AUD-{index+1}] XTTS v2: no voice_reference configured — "
                "falling back to MiniMax"
            )
            emotion = voice_params.get("emotion", "auto")
            return await self._generate_single_audio_minimax(script, index, voice_params, emotion)

        rl_retries = 0
        attempt = 0
        while attempt < self.config.max_retries:
            try:
                await self.rate_limiter.acquire()
                logger.info(
                    f"🎙  [AUD-{index+1}] XTTS v2 lang={self.config.xtts_language} "
                    f"ref={speaker_url[:60]} (try {attempt+1}/{self.config.max_retries})"
                )

                if self.config.skip_replicate:
                    mock = self.output_dir / f"audio_{index+1}_mock.wav"
                    mock.touch()
                    return str(mock)

                output = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.client.run,
                        "lucataco/xtts-v2",
                        input={
                            "text": script[:3000],
                            "speaker": speaker_url,
                            "language": self.config.xtts_language,
                            "cleanup_voice": self.config.xtts_cleanup_voice,
                        },
                    ),
                    timeout=self.config.timeout_audio_min * 60 + 30,
                )
                record_spend("lucataco/xtts-v2", scene=f"escena_{index+1}")
                local = await self._download_file(output, f"audio_{index+1}.wav")
                logger.info(f"✅ [AUD-{index+1}] XTTS v2 → {local}")
                return str(local)

            except Exception as e:
                if _is_rate_limit_error(e):
                    rl_retries += 1
                    if rl_retries > 10:
                        raise
                    await _backoff_for_rate_limit(f"AUD-{index+1}", rl_retries)
                    continue
                logger.error(f"❌ [AUD-{index+1}] XTTS v2: {e}")
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise

    async def _generate_single_audio_minimax(
        self, script: str, index: int, voice_params: Dict, emotion: str = "auto"
    ) -> str:
        # If Claude (or the caller) gave us a non-canonical emotion (e.g.
        # 'curious', 'excited'), MiniMax will hard-reject. Fall back to 'auto'
        # so a bad label never costs us the audio for a scene.
        if emotion not in self._VALID_EMOTIONS:
            logger.warning(f"emotion {emotion!r} not in MiniMax enum, falling back to 'auto'")
            emotion = "auto"

        rl_retries = 0
        attempt = 0
        while attempt < self.config.max_retries:
            try:
                await self.rate_limiter.acquire()
                logger.info(
                    f"🔊 [AUD-{index+1}] MiniMax emotion={emotion} (try {attempt+1}/{self.config.max_retries})"
                )

                if self.config.skip_replicate:
                    mock = self.output_dir / f"audio_{index+1}_mock.mp3"
                    mock.touch()
                    return str(mock)

                audio_input = {
                    "text": script[:3000],
                    "language_boost": voice_params.get("language_boost", "Spanish"),
                    "emotion": emotion,
                }
                vid = voice_params.get("voice_id")
                if vid:
                    audio_input["voice_id"] = vid

                output = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.client.run,
                        "minimax/speech-02-hd",
                        input=audio_input,
                    ),
                    timeout=self.config.timeout_audio_min * 60 + 30,
                )
                record_spend("minimax/speech-02-hd", scene=f"escena_{index+1}")
                local = await self._download_file(output, f"audio_{index+1}.mp3")
                logger.info(f"✅ [AUD-{index+1}] {local}")
                return str(local)

            except Exception as e:
                if _is_rate_limit_error(e):
                    rl_retries += 1
                    if rl_retries > 10:
                        raise
                    await _backoff_for_rate_limit(f"AUD-{index+1}", rl_retries)
                    continue
                logger.error(f"❌ [AUD-{index+1}] {e}")
                attempt += 1
                if attempt < self.config.max_retries:
                    await asyncio.sleep(min(2 ** attempt, 60))
                else:
                    raise

    # ----- DOWNLOAD HELPER -----

    async def _download_file(self, url, filename: str) -> Path:
        filepath = self.output_dir / filename
        if self.config.skip_replicate:
            return filepath

        url_str = str(url)
        logger.info(f"⬇️  Downloading {filename}")
        async with aiohttp.ClientSession() as session:
            async with session.get(url_str, timeout=aiohttp.ClientTimeout(total=600)) as resp:
                if resp.status != 200:
                    raise Exception(f"Download failed: HTTP {resp.status}")
                with open(filepath, "wb") as f:
                    f.write(await resp.read())
        logger.info(f"✅ Saved {filepath}")
        return filepath

    # ----- ORCHESTRATION -----

    async def orchestrate_parallel(
        self,
        prompts: Dict[str, Dict],
        config=None,
        cover_params: Optional[Dict] = None,
    ) -> Dict:
        """Run full Replicate pipeline.

        Input shape: {
            "escena_1": {"imagen_prompt": "...", "motion_prompt": "...", "audio_script": "..."},
            "escena_2": {...},
            ...
        }
        Optional cover_params: {
            "news_title": str, "anchor": AnchorCharacter, "style": StyleVariant,
            "narrative_mode": str, "brand_style": BrandStyle,
            "cover_text": str, "filename": str, "ffmpeg_bin": str,
        }

        Output shape (enable_video=True):
            {"imagenes": {...},     # local paths (optional)
             "videos":   {...},     # local mp4 paths
             "audios":   {...},     # local mp3 paths
             "cover":    str|None,  # local cover jpg path
             "metadata": {...}}

        Output shape (enable_video=False):
            {"imagenes": {...},
             "audios":   {...},
             "cover":    str|None,
             "metadata": {...}}
        """
        logger.info("=" * 70)
        logger.info("🎬 REPLICATE ORCHESTRATION START")
        logger.info("=" * 70)

        # Iterate only over per-scene entries (keys starting "escena_") so that
        # auxiliary keys like voice_params don't leak into the prompt lists.
        scene_entries = [
            (k, v) for k, v in prompts.items()
            if k.startswith("escena_") and isinstance(v, dict)
        ]
        image_prompts = [v.get("imagen_prompt", "") for _, v in scene_entries]
        motion_prompts = [v.get("motion_prompt", "") for _, v in scene_entries]
        audio_scripts = [v.get("audio_script", "") for _, v in scene_entries]
        emotions = [v.get("emotion", "auto") for _, v in scene_entries]
        reference_image_urls = [v.get("reference_image_url") for _, v in scene_entries]
        anchor_portrait_urls = [v.get("anchor_portrait_url") for _, v in scene_entries]
        voice_params = prompts.get("voice_params", {}) if isinstance(prompts.get("voice_params"), dict) else {}

        if not image_prompts or not audio_scripts:
            raise ValueError("Invalid prompts format: missing imagen_prompt/audio_script")

        start = datetime.now()
        audios_task = asyncio.create_task(
            self.generate_audio_batch(audio_scripts, voice_params, emotions)
        )

        # Cover generation runs in parallel with everything else (no dependencies).
        cover_task = None
        if cover_params and not self.config.skip_replicate:
            from cover_generator import CoverGenerator
            cover_gen = CoverGenerator(output_dir=self.output_dir)
            cover_task = asyncio.create_task(
                cover_gen.generate_and_save(
                    news_title=cover_params.get("news_title", ""),
                    anchor=cover_params["anchor"],
                    style=cover_params["style"],
                    narrative_mode=cover_params.get("narrative_mode", "anchor_camera"),
                    brand_style=cover_params["brand_style"],
                    replicate_client=self.client,
                    rate_limiter=self.rate_limiter,
                    cover_text=cover_params.get("cover_text", ""),
                    filename=cover_params.get("filename", "cover.jpg"),
                    ffmpeg_bin=cover_params.get("ffmpeg_bin", "ffmpeg"),
                )
            )

        if self.config.enable_video:
            # FLUX URLs (text-only, canny, or cached anchor portrait) → Seedance → local mp4
            image_urls = await self.generate_image_url_batch(
                image_prompts, reference_image_urls, anchor_portrait_urls
            )
            videos = await self.generate_video_batch(image_urls, motion_prompts)
            images: Dict[str, str] = {}  # not needed; compositor uses videos

            # Lip-sync pass: replace anchor scenes' Seedance clips with
            # Wav2Lip-synchronized versions. Non-anchor scenes (event-only)
            # are skipped because there's nobody talking to camera there.
            if self.config.enable_lip_sync:
                # Need audios to be ready before we can sync.
                audios_local = await audios_task
                is_anchor = [bool(u) for u in anchor_portrait_urls]
                videos = await self.apply_lipsync_to_anchor_scenes(
                    videos, audios_local, is_anchor
                )
                # Stash so the post-await below doesn't try to await twice.
                audios = audios_local
                audios_task = None  # marker so we skip the await below
        else:
            # Original Phase 2 path: download images, no Seedance.
            images = await self.generate_image_batch(image_prompts)
            videos = {}

        if audios_task is not None:
            audios = await audios_task

        # Collect cover (non-blocking — if it failed, cover_path is None)
        cover_path: Optional[str] = None
        if cover_task is not None:
            try:
                cover_path = await cover_task
            except Exception as e:
                logger.warning(f"Cover task raised unexpectedly: {e}")

        elapsed = (datetime.now() - start).total_seconds() / 60

        n_scenes = len(image_prompts)
        primary_count = len(videos) if self.config.enable_video else len(images)
        status = "completed" if primary_count == n_scenes and len(audios) == n_scenes else "partial"

        resultado = {
            "imagenes": images,
            "videos": videos,
            "audios": audios,
            "cover": cover_path,
            "metadata": {
                "total_escenas": n_scenes,
                "elapsed_minutes": round(elapsed, 1),
                "timestamp": datetime.now().isoformat(),
                "status": status,
                "enable_video": self.config.enable_video,
            },
        }

        logger.info("=" * 70)
        logger.info(f"✅ ORCHESTRATION {status.upper()}")
        logger.info(f"   Duration: {elapsed:.1f} min")
        if self.config.enable_video:
            logger.info(f"   Videos: {len(videos)}/{n_scenes}")
        else:
            logger.info(f"   Images: {len(images)}/{n_scenes}")
        logger.info(f"   Audios: {len(audios)}/{n_scenes}")
        logger.info("=" * 70)
        return resultado

    async def validate_outputs(self, output_dict: Dict) -> bool:
        """Confirm every scene has *some* output, including sentinels.

        Returns True if every scene resolved to either a real file or a
        sentinel marker the compositor knows how to handle. Returns False
        only if we have ZERO usable scenes (total failure)."""
        videos = output_dict.get("videos", {}) or {}
        images = output_dict.get("imagenes", {}) or {}
        audios = output_dict.get("audios", {}) or {}

        primary = videos if videos else images
        n_real_primary = sum(
            1 for v in primary.values()
            if v not in ("FAILED", "SILENT") and Path(v).exists()
        )
        if n_real_primary == 0:
            logger.error("❌ Zero real primary visuals; cannot compose")
            return False

        # Coerce missing audio files to the SILENT sentinel so compositor can
        # substitute silence instead of crashing.
        for key, path in list(audios.items()):
            if path == "SILENT":
                continue
            if not Path(path).exists():
                logger.warning(f"⚠️  Audio missing for {key}: {path}; treating as silent")
                audios[key] = "SILENT"

        logger.info(f"✅ Validated: {n_real_primary} real visuals + {len(audios)} audio slots")
        return True
