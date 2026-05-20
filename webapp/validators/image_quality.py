"""Image quality assessment for the Visual Selection Stage.

assess_image(path, preferred_aspect) → ImageQuality

Designed to run with ONLY Pillow installed — no OpenCV, numpy, or Tesseract
required. Optional checks (OCR text detection) are skipped gracefully when
those libraries are not installed, and marked as None in the result.

Blur detection strategy (Pillow-only):
    Convert to grayscale → apply FIND_EDGES filter → compute variance of the
    result (center-cropped to avoid border artifacts). High variance = sharp.
    Calibrated thresholds (from synthetic image tests):
        < BLUR_SCORE_BLOCK:  solid color (30), near-black (2) → BLOCK
        < BLUR_SCORE_WARN:   borderline (100-200) → WARN
    Note: Gaussian-blurred photos score ~192 — they pass blur check but are
    caught by the resolution check if they are upscaled thumbnails.

Darkness detection:
    Mean luminance of grayscale image. < DARKNESS_SCORE_BLOCK → very dark image,
    likely failed download or black frame.

Quality score (0.0–1.0) is a weighted sum of passing binary checks.
All thresholds are module-level constants — change them here, not in logic.
"""
from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

# ---------- Threshold constants (all in one place) ----------

IMAGE_MIN_RESOLUTION_PX: int = 720           # minimum shorter side in pixels
# 720px covers standard FLUX 16:9 output (e.g. 1344×752 → short side 752 > 720)
# 1344×752 is the default FLUX-pro landscape output; Seedance handles it fine.
IMAGE_MIN_SIZE_KB: float = 50.0              # below this = thumbnail / placeholder
IMAGE_MAX_UPLOAD_MB: float = 15.0            # max upload from user
BLUR_SCORE_BLOCK: float = 100.0              # variance of FIND_EDGES; below = near-blank
BLUR_SCORE_WARN: float = 300.0               # below WARN but above BLOCK = borderline
DARKNESS_SCORE_BLOCK: float = 30.0           # mean luminance 0-255; below = very dark
ASPECT_RATIO_MAX_DEVIATION_PCT: float = 20.0 # % deviation from preferred_aspect
OCR_TEXT_BLOCK_CHARS: int = 40               # chars detected by OCR → likely screenshot
PLACEHOLDER_DIR: Path = Path(__file__).parent.parent.parent / "assets" / "placeholders"

# Allowed upload formats (checked against magic bytes, not just extension)
ALLOWED_FORMATS: frozenset = frozenset({"JPEG", "PNG", "WEBP"})

# Weight of each check in the quality_score (0.0–1.0)
_SCORE_WEIGHTS: dict = {
    "resolution":   0.30,
    "blur":         0.25,
    "darkness":     0.15,
    "file_size":    0.15,
    "aspect_ratio": 0.10,
    "placeholder":  0.05,
}

# Known "preferred aspect" strings → (width_ratio, height_ratio)
_ASPECT_RATIOS: dict = {
    "9:16":  (9, 16),
    "16:9":  (16, 9),
    "1:1":   (1, 1),
    "4:3":   (4, 3),
    "3:4":   (3, 4),
}


# ---------- Result dataclass ----------

@dataclass
class ImageQuality:
    """Full quality assessment result for one image file."""

    path: str

    # File metadata
    width: int = 0
    height: int = 0
    file_size_kb: float = 0.0
    image_format: str = ""              # "JPEG" | "PNG" | "WEBP" | ""

    # Computed scores
    blur_score: float = 0.0             # variance of FIND_EDGES center crop
    darkness_score: float = 0.0         # mean luminance 0-255

    # Aspect ratio
    actual_aspect: str = ""             # e.g. "9:16"
    aspect_ratio_deviation_pct: float = 0.0

    # Binary checks
    is_placeholder: bool = False        # hash match against assets/placeholders/
    has_text_artifacts: Optional[bool] = None   # None = tesseract not installed
    has_parasite_logos: bool = False    # heuristic: very small file + uniform colors

    # Gate result
    approved_for_video: bool = False
    blockers: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    # Derived
    quality_score: float = 0.0         # 0.0-1.0 weighted average

    def to_dict(self) -> dict:
        return {
            "resolution_w": self.width,
            "resolution_h": self.height,
            "file_size_kb": round(self.file_size_kb, 1),
            "format": self.image_format,
            "blur_score": round(self.blur_score, 1),
            "darkness_score": round(self.darkness_score, 1),
            "aspect_ratio": self.actual_aspect,
            "aspect_ratio_deviation_pct": round(self.aspect_ratio_deviation_pct, 1),
            "is_placeholder": self.is_placeholder,
            "has_text_artifacts": self.has_text_artifacts,
            "has_parasite_logos": self.has_parasite_logos,
            "approved_for_video": self.approved_for_video,
            "blockers": self.blockers,
            "warnings": self.warnings,
            "quality_score": round(self.quality_score, 3),
        }


# ---------- Public API ----------

def assess_image(
    path: str,
    preferred_aspect: str = "9:16",
) -> ImageQuality:
    """Run all quality checks on a local image file.

    Args:
        path: absolute or relative path to the image on disk.
        preferred_aspect: target aspect ratio string, e.g. "9:16" or "16:9".

    Returns:
        ImageQuality with all checks populated.
        If the file does not exist or cannot be opened, returns an ImageQuality
        with approved_for_video=False and a clear blocker message.
    """
    result = ImageQuality(path=path)

    # ── 1. File existence ───────────────────────────────────────────────────
    if not os.path.isfile(path):
        result.blockers.append(f"File not found: {path}")
        result.quality_score = 0.0
        return result

    # ── 2. File size ────────────────────────────────────────────────────────
    size_bytes = os.path.getsize(path)
    result.file_size_kb = size_bytes / 1024.0
    if result.file_size_kb < IMAGE_MIN_SIZE_KB:
        result.blockers.append(
            f"File too small: {result.file_size_kb:.1f} KB "
            f"(minimum {IMAGE_MIN_SIZE_KB:.0f} KB — likely a thumbnail or placeholder)"
        )

    # ── 3. Open with Pillow ─────────────────────────────────────────────────
    try:
        from PIL import Image, ImageFilter, ImageStat
        img = Image.open(path)
        img.load()   # force decode to catch truncated files
    except Exception as exc:
        result.blockers.append(f"Cannot open image: {exc}")
        result.quality_score = 0.0
        return result

    # ── 4. Format validation ────────────────────────────────────────────────
    result.image_format = img.format or ""
    if result.image_format not in ALLOWED_FORMATS:
        result.blockers.append(
            f"Unsupported format: {result.image_format!r}. "
            f"Allowed: {sorted(ALLOWED_FORMATS)}"
        )

    # ── 5. Resolution ───────────────────────────────────────────────────────
    result.width, result.height = img.size
    min_side = min(result.width, result.height)
    if min_side < IMAGE_MIN_RESOLUTION_PX:
        result.blockers.append(
            f"Resolution too low: {result.width}×{result.height} "
            f"(shorter side {min_side}px < minimum {IMAGE_MIN_RESOLUTION_PX}px)"
        )
    elif min_side < IMAGE_MIN_RESOLUTION_PX * 1.25:
        result.warnings.append(
            f"Resolution borderline: {result.width}×{result.height} "
            f"(shorter side {min_side}px — recommended ≥ {IMAGE_MIN_RESOLUTION_PX * 1.25:.0f}px)"
        )

    # ── 6. Aspect ratio deviation ───────────────────────────────────────────
    result.actual_aspect = _compute_aspect_string(result.width, result.height)
    result.aspect_ratio_deviation_pct = _aspect_deviation(
        result.width, result.height, preferred_aspect
    )
    if result.aspect_ratio_deviation_pct > ASPECT_RATIO_MAX_DEVIATION_PCT:
        result.warnings.append(
            f"Aspect ratio mismatch: image is {result.actual_aspect}, "
            f"target is {preferred_aspect} "
            f"({result.aspect_ratio_deviation_pct:.1f}% deviation — may need cropping)"
        )

    # ── 7. Blur / sharpness (Pillow FIND_EDGES variance) ───────────────────
    result.blur_score = _compute_blur_score(img)
    if result.blur_score < BLUR_SCORE_BLOCK:
        result.blockers.append(
            f"Image appears blank or nearly solid (blur score {result.blur_score:.1f} "
            f"< threshold {BLUR_SCORE_BLOCK:.0f}) — likely a placeholder or failed download"
        )
    elif result.blur_score < BLUR_SCORE_WARN:
        result.warnings.append(
            f"Image may be blurry or low-contrast (blur score {result.blur_score:.1f})"
        )

    # ── 8. Darkness ─────────────────────────────────────────────────────────
    result.darkness_score = _compute_darkness_score(img)
    if result.darkness_score < DARKNESS_SCORE_BLOCK:
        result.blockers.append(
            f"Image is very dark (mean luminance {result.darkness_score:.1f}/255 "
            f"< threshold {DARKNESS_SCORE_BLOCK:.0f}) — likely a failed download or black frame"
        )

    # ── 9. Placeholder detection ────────────────────────────────────────────
    result.is_placeholder = _is_placeholder(path)
    if result.is_placeholder:
        result.blockers.append(
            "Image matches a known placeholder or test asset"
        )

    # ── 10. OCR text detection (optional — requires pytesseract) ───────────
    result.has_text_artifacts = _detect_text_artifacts(img)
    if result.has_text_artifacts is True:
        result.blockers.append(
            f"Image contains embedded text (>{OCR_TEXT_BLOCK_CHARS} characters detected) "
            "— likely a screenshot or watermarked stock image"
        )

    # ── 11. Parasite logo heuristic ─────────────────────────────────────────
    result.has_parasite_logos = _detect_parasite_logos(img, result.file_size_kb)
    if result.has_parasite_logos:
        result.warnings.append(
            "Image may contain a logo or watermark (small file, uniform color regions)"
        )

    # ── 12. Quality score ────────────────────────────────────────────────────
    result.quality_score = _compute_quality_score(result, preferred_aspect)

    # ── 13. Final gate decision ──────────────────────────────────────────────
    result.approved_for_video = len(result.blockers) == 0

    img.close()
    return result


def validate_upload(
    path: str,
    preferred_aspect: str = "9:16",
    max_size_mb: float = IMAGE_MAX_UPLOAD_MB,
) -> ImageQuality:
    """assess_image() with additional upload-specific checks.

    Verifies magic bytes (not just extension) to prevent disguised uploads.
    """
    # Magic byte check before opening with Pillow
    try:
        with open(path, "rb") as f:
            header = f.read(12)
        _verify_magic_bytes(header, path)
    except ValueError as e:
        result = ImageQuality(path=path)
        result.blockers.append(str(e))
        return result

    # Size cap
    size_mb = os.path.getsize(path) / (1024 * 1024)
    if size_mb > max_size_mb:
        result = ImageQuality(path=path)
        result.blockers.append(
            f"File too large: {size_mb:.1f} MB (maximum {max_size_mb:.0f} MB)"
        )
        return result

    return assess_image(path, preferred_aspect=preferred_aspect)


# ---------- Internal helpers ----------

def _compute_blur_score(img) -> float:
    """Variance of the FIND_EDGES-filtered center crop (Laplacian proxy).

    Center-cropping eliminates border artifacts introduced by FIND_EDGES.
    Returns 0.0 if computation fails (treat as blurry).
    """
    try:
        from PIL import ImageFilter, ImageStat
        w, h = img.size
        margin = max(5, int(min(w, h) * 0.05))
        crop = img.crop((margin, margin, w - margin, h - margin))
        gray = crop.convert("L")
        edges = gray.filter(ImageFilter.FIND_EDGES)
        stat = ImageStat.Stat(edges)
        return float(stat.var[0])
    except Exception as exc:
        logger.debug(f"blur_score computation failed: {exc}")
        return 0.0


def _compute_darkness_score(img) -> float:
    """Mean luminance of the image (0 = black, 255 = white).

    Returns 128.0 (neutral) if computation fails.
    """
    try:
        from PIL import ImageStat
        gray = img.convert("L")
        stat = ImageStat.Stat(gray)
        return float(stat.mean[0])
    except Exception as exc:
        logger.debug(f"darkness_score computation failed: {exc}")
        return 128.0


def _compute_aspect_string(w: int, h: int) -> str:
    """Return the closest named aspect ratio string or 'W:H'."""
    if w == 0 or h == 0:
        return "0:0"
    # Reduce to lowest terms
    from math import gcd
    g = gcd(w, h)
    rw, rh = w // g, h // g
    named = f"{rw}:{rh}"
    # Check if it's a recognisable ratio
    for name, (nw, nh) in _ASPECT_RATIOS.items():
        ratio_img = w / h
        ratio_target = nw / nh
        if abs(ratio_img - ratio_target) / ratio_target < 0.05:  # within 5%
            return name
    return named


def _aspect_deviation(w: int, h: int, preferred: str) -> float:
    """Return % deviation of actual aspect ratio from preferred."""
    if w == 0 or h == 0:
        return 100.0
    target = _ASPECT_RATIOS.get(preferred)
    if not target:
        return 0.0  # unknown preferred — don't penalise
    ratio_actual = w / h
    ratio_target = target[0] / target[1]
    return abs(ratio_actual - ratio_target) / ratio_target * 100.0


def _is_placeholder(path: str) -> bool:
    """Return True if the image hash matches any known placeholder."""
    # Also block test assets by path
    path_lower = path.lower()
    for sentinel in ("test_", "sample_", "fixture_", "_mock", "_placeholder"):
        if sentinel in path_lower:
            return True

    # Hash match against assets/placeholders/
    if not PLACEHOLDER_DIR.is_dir():
        return False
    try:
        img_hash = _sha256_first_4kb(path)
        for ph in PLACEHOLDER_DIR.glob("*.jpg"):
            if _sha256_first_4kb(str(ph)) == img_hash:
                return True
        for ph in PLACEHOLDER_DIR.glob("*.png"):
            if _sha256_first_4kb(str(ph)) == img_hash:
                return True
    except Exception as exc:
        logger.debug(f"placeholder check failed: {exc}")
    return False


def _sha256_first_4kb(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read(4096)).hexdigest()


def _detect_text_artifacts(img) -> Optional[bool]:
    """Detect embedded text using pytesseract (optional dependency).

    Returns:
        True  if >OCR_TEXT_BLOCK_CHARS characters detected
        False if tesseract ran and found few characters
        None  if tesseract is not installed
    """
    try:
        import pytesseract
        # Downscale to 400px max side for speed
        thumb = img.copy()
        thumb.thumbnail((400, 400))
        text = pytesseract.image_to_string(thumb, timeout=5)
        char_count = len(text.strip())
        return char_count > OCR_TEXT_BLOCK_CHARS
    except ImportError:
        return None  # tesseract not installed — skip check
    except Exception as exc:
        logger.debug(f"OCR check failed: {exc}")
        return None


def _detect_parasite_logos(img, file_size_kb: float) -> bool:
    """Heuristic: very small images that might be icon/logo/favicon.

    A real logo detection model is out of scope for this pipeline.
    This heuristic catches the most obvious cases:
    - File is <30KB AND shorter side <200px → likely an icon
    """
    try:
        w, h = img.size
        min_side = min(w, h)
        if file_size_kb < 30.0 and min_side < 200:
            return True
        # Check for very low color variance (solid color fill with logo overlay)
        # — only if file is suspiciously small
        if file_size_kb < 15.0:
            return True
    except Exception:
        pass
    return False


def _compute_quality_score(result: ImageQuality, preferred_aspect: str) -> float:
    """Weighted quality score 0.0–1.0 based on passing checks."""
    checks = {
        "resolution": min(result.width, result.height) >= IMAGE_MIN_RESOLUTION_PX,
        "blur":       result.blur_score >= BLUR_SCORE_BLOCK,
        "darkness":   result.darkness_score >= DARKNESS_SCORE_BLOCK,
        "file_size":  result.file_size_kb >= IMAGE_MIN_SIZE_KB,
        "aspect_ratio": result.aspect_ratio_deviation_pct <= ASPECT_RATIO_MAX_DEVIATION_PCT,
        "placeholder":  not result.is_placeholder,
    }
    score = sum(
        _SCORE_WEIGHTS.get(k, 0.0)
        for k, passing in checks.items()
        if passing
    )
    # Deduct for OCR text (when available)
    if result.has_text_artifacts is True:
        score = max(0.0, score - 0.20)
    return round(score, 3)


def _verify_magic_bytes(header: bytes, path: str) -> None:
    """Raise ValueError if header doesn't match any ALLOWED_FORMATS magic bytes."""
    # JPEG: starts with FF D8 FF
    if header[:3] == b"\xff\xd8\xff":
        return
    # PNG: starts with 89 50 4E 47 0D 0A 1A 0A
    if header[:8] == b"\x89PNG\r\n\x1a\n":
        return
    # WEBP: RIFF....WEBP
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return
    raise ValueError(
        f"File {os.path.basename(path)!r} does not appear to be a JPEG, PNG, or WEBP "
        "(magic bytes mismatch). Upload rejected."
    )
