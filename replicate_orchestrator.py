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
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import aiohttp
import replicate

from spend_logger import record as record_spend
from voice_uploader import resolve_voice_reference
from elevenlabs_tts import synthesize_elevenlabs
from model_router import VIDEO_MODELS, IMAGE_MODELS, resolve_replicate_video_id, resolve_video_provider
from higgsfield_video import animate_still_higgsfield
from bfl_client import generate_image_bfl, BFL_COST_PER_IMAGE
from pexels_client import is_generic_scene, search_video, prompt_to_pexels_query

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

        # Intentar BFL API directa primero (más barata, misma calidad)
        if not use_canny and not self.config.skip_replicate:
            bfl_model = "flux-pro-1.1"
            w, h = (576, 1024) if self.config.video_aspect_ratio == "9:16" else (1024, 576)
            bfl_url = await generate_image_bfl(prompt=prompt[:500], width=w, height=h, model=bfl_model)
            if bfl_url:
                record_spend(f"bfl/{bfl_model}", scene=f"escena_{index+1}")
                logger.info(f"✅ [IMG-{index+1}] BFL directa (Replicate no usado)")
                return bfl_url
            logger.debug(f"[IMG-{index+1}] BFL no disponible — usando Replicate")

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

    async def generate_scene_candidates(
        self,
        job_id: str,
        scene_id: str,
        prompt: str,
        negative_prompt: str = "",
        n_variants: int = 1,
        reference_image_url: Optional[str] = None,
        anchor_portrait_url: Optional[str] = None,
        override_prompt: Optional[str] = None,
        override_negative: Optional[str] = None,
    ) -> List[Dict]:
        """Generate N FLUX candidates for a single scene (Visual Selection Phase A / regen).

        Downloads each image to replicate_outputs/{job_id}/ and runs assess_image().
        Returns a list of ImageCandidate-compatible dicts (NOT ImageCandidate objects
        to avoid circular imports — the caller constructs ImageCandidate from the dict).

        Failures on individual variants are logged and skipped (not raised);
        the caller receives fewer candidates than requested if some fail.
        """
        from webapp.validators.image_quality import assess_image as _assess
        import time as _time

        effective_prompt = override_prompt or prompt
        effective_negative = override_negative or negative_prompt

        job_output_dir = self.output_dir / job_id
        job_output_dir.mkdir(parents=True, exist_ok=True)

        source = "flux_canny" if reference_image_url else "flux_generated"
        model_used = "flux-canny-pro" if reference_image_url else "flux-pro"

        candidates: List[Dict] = []
        for n in range(n_variants):
            ts = int(_time.time() * 1000)
            candidate_id = f"{scene_id}_img_{n}_{ts}"
            filename = f"{candidate_id}.jpg"
            try:
                # Generate image URL (FLUX)
                image_url = await self._generate_image_url(
                    effective_prompt,
                    n,
                    reference_image_url=reference_image_url,
                    anchor_portrait_url=anchor_portrait_url,
                )

                # Download to job-scoped path
                if image_url.startswith("mock://"):
                    local_path = Path(image_url[len("mock://"):])
                    local_path.touch()
                else:
                    local_path = await self._download_file(str(image_url), filename)
                    # _download_file writes to self.output_dir; move to job-scoped dir
                    target = job_output_dir / filename
                    if local_path != target and local_path.exists():
                        import shutil
                        shutil.move(str(local_path), str(target))
                        local_path = target

                # Quality assessment
                quality_result = await asyncio.to_thread(_assess, str(local_path))
                checks_dict = quality_result.to_dict()

                # Build visual_risks list from blockers + warnings
                risks = list(quality_result.blockers) + list(quality_result.warnings)

                candidates.append({
                    "candidate_id": candidate_id,
                    "scene_id": scene_id,
                    "image_path": str(local_path),
                    "image_url": str(image_url),
                    "source": source,
                    "why_suggested": (
                        f"FLUX {'Canny+reference' if reference_image_url else 'text-to-image'} "
                        f"variant {n+1}/{n_variants}"
                    ),
                    "rights_warning": None,
                    "prompt": effective_prompt,
                    "negative_prompt": effective_negative,
                    "model_used": model_used,
                    "model_params": {
                        "reference_image_url": reference_image_url,
                        "variant_index": n,
                    },
                    "quality_score": quality_result.quality_score,
                    "quality_checks": checks_dict,
                    "visual_risks": risks,
                    "approved": False,
                    "rejected": False,
                    "rejection_reason": None,
                })
                logger.info(
                    f"✅ [CAND] {candidate_id} quality={quality_result.quality_score:.2f} "
                    f"approved_for_video={quality_result.approved_for_video}"
                )
            except Exception as exc:
                logger.error(f"❌ [CAND] {scene_id} variant {n}: {exc}")
                # Record a failed candidate so the UI knows something was attempted
                candidates.append({
                    "candidate_id": candidate_id,
                    "scene_id": scene_id,
                    "image_path": "",
                    "image_url": "",
                    "source": "failed",
                    "why_suggested": f"FLUX variant {n+1}/{n_variants} — generation failed",
                    "rights_warning": None,
                    "prompt": effective_prompt,
                    "negative_prompt": effective_negative,
                    "model_used": model_used,
                    "model_params": {},
                    "quality_score": 0.0,
                    "quality_checks": {"approved_for_video": False, "error": str(exc)},
                    "visual_risks": [f"generation_failed: {exc}"],
                    "approved": False,
                    "rejected": True,
                    "rejection_reason": f"Generation failed: {exc}",
                })

        return candidates

    # ----- VIDEO CLIPS (Seedance) -----

    async def _animate_single(self, image_url: str, motion_prompt: str, index: int) -> str:
        """Seedance (or other video model) image-to-video. Returns local mp4 path.

        Intenta Pexels B-roll gratuito primero para escenas genéricas.
        Solo llama a Seedance si Pexels no tiene match adecuado.
        """
        # Pexels B-roll: intentar primero para escenas genéricas (ahorra $0.45/escena)
        if not self.config.skip_replicate and is_generic_scene(motion_prompt):
            pexels_query = prompt_to_pexels_query(motion_prompt)
            orientation = "portrait" if self.config.video_aspect_ratio == "9:16" else "landscape"
            pexels = await search_video(pexels_query, orientation=orientation)
            if pexels:
                local = await self._download_file(pexels.url, f"video_{index+1}.mp4")
                record_spend("pexels/stock", scene=f"escena_{index+1}")
                logger.info(f"✅ [VID-{index+1}] Pexels B-roll ({pexels.photographer}) — Seedance no usado")
                return str(local)

        # Provider Higgsfield (SP3): anima con Seedance 2.0 vía CLI.
        if resolve_video_provider(self.config.video_model) == "higgsfield":
            return await animate_still_higgsfield(
                image_url, motion_prompt, index,
                duration=self.config.video_duration,
                aspect_ratio=self.config.video_aspect_ratio,
                resolution=self.config.video_resolution,
                output_dir=self.output_dir,
            )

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
                    # Phase B: local file path — pass Path object so Replicate SDK uploads it.
                    if Path(image_url).is_file():
                        video_inputs["image"] = Path(image_url)
                        logger.info(f"📂 [VID-{index+1}] using local image: {image_url}")
                    else:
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

    # ----- AUDIO (MiniMax) -----

    async def generate_audio_batch(
        self,
        scripts: List[str],
        voice_params: Dict,
        emotions: Optional[List[str]] = None,
    ) -> Dict[str, str]:
        """Generate audios in parallel. `emotions[i]` is the MiniMax emotion
        for scene i+1; falls back to "auto" per scene if not provided."""
        logger.info(f"🎤 Audio batch: {len(scripts)} scripts")
        emotions = emotions or ["auto"] * len(scripts)
        tasks = [
            self._generate_single_audio(s, i, voice_params, emotions[i] if i < len(emotions) else "auto")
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

    # MiniMax speech-02-hd's full emotion enum, validated empirically.
    _VALID_EMOTIONS = {
        "auto", "happy", "sad", "angry", "fearful",
        "disgusted", "surprised", "calm", "fluent", "neutral",
    }

    async def _generate_single_audio(
        self, script: str, index: int, voice_params: Dict, emotion: str = "auto"
    ) -> str:
        """Route TTS to MiniMax, XTTS v2, or ElevenLabs based on voice_model config."""
        if self.config.voice_model == "xtts-v2":
            return await self._generate_single_audio_xtts(script, index, voice_params)
        if self.config.voice_model == "elevenlabs":
            return await self._generate_single_audio_elevenlabs(script, index, voice_params)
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

    async def _generate_single_audio_elevenlabs(
        self, script: str, index: int, voice_params: Dict
    ) -> str:
        """ElevenLabs TTS via direct API (not Replicate).

        Reads ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID from env.
        voice_params may override 'voice_id'.
        Falls back to MiniMax on ANY failure (missing key, billing 401, network)
        so the pipeline is never blocked.
        """
        import os

        api_key = os.environ.get("ELEVENLABS_API_KEY", "")
        voice_id = voice_params.get("voice_id") or os.environ.get("ELEVENLABS_VOICE_ID", "")

        if not api_key or not voice_id:
            logger.warning(
                f"[AUD-{index+1}] ElevenLabs: ELEVENLABS_API_KEY or ELEVENLABS_VOICE_ID "
                "not set — falling back to MiniMax"
            )
            emotion = voice_params.get("emotion", "auto")
            return await self._generate_single_audio_minimax(script, index, voice_params, emotion)

        logger.info(f"🎙  [AUD-{index+1}] ElevenLabs voice_id={voice_id[:12]}…")

        if self.config.skip_replicate:
            mock = self.output_dir / f"audio_{index+1}_mock.mp3"
            mock.touch()
            return str(mock)

        try:
            mp3_bytes = await asyncio.to_thread(
                synthesize_elevenlabs,
                script[:3000],
                api_key,
                voice_id,
            )
            out_path = self.output_dir / f"audio_{index+1}.mp3"
            out_path.write_bytes(mp3_bytes)
            record_spend("elevenlabs/multilingual_v2", scene=f"escena_{index+1}")
            logger.info(f"✅ [AUD-{index+1}] ElevenLabs → {out_path}")
            return str(out_path)
        except Exception as exc:
            logger.warning(
                f"[AUD-{index+1}] ElevenLabs error ({exc!r}) — falling back to MiniMax"
            )
            emotion = voice_params.get("emotion", "auto")
            return await self._generate_single_audio_minimax(script, index, voice_params, emotion)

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
                        "minimax/speech-2.8-hd",
                        input=audio_input,
                    ),
                    timeout=self.config.timeout_audio_min * 60 + 30,
                )
                record_spend("minimax/speech-2.8-hd", scene=f"escena_{index+1}")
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
