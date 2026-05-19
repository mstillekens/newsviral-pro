"""Unit tests for webapp/validators/image_quality.py.

All test images are generated synthetically with Pillow — no external files
required. Images are written to a temp dir and cleaned up after each test.
"""
import os
import random
import tempfile
from pathlib import Path

import pytest
from PIL import Image

from webapp.validators.image_quality import (
    assess_image,
    validate_upload,
    BLUR_SCORE_BLOCK,
    DARKNESS_SCORE_BLOCK,
    IMAGE_MIN_RESOLUTION_PX,
    IMAGE_MIN_SIZE_KB,
)


# ---------- Fixtures ----------

@pytest.fixture
def tmp_dir():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


def _save_image(directory: Path, filename: str, img: Image.Image, format: str = "JPEG") -> str:
    path = str(directory / filename)
    kwargs = {}
    if format == "JPEG":
        kwargs["quality"] = 95
    img.save(path, format=format, **kwargs)
    return path


def _make_news_photo(w: int = 1080, h: int = 1920, seed: int = 42) -> Image.Image:
    """Synthetic news photo: gradient + checkerboard + per-pixel noise.

    The noise (±25 per channel) simulates real photographic grain so that:
    - Pillow's FIND_EDGES variance scores well above BLUR_SCORE_BLOCK (100).
    - JPEG / PNG file sizes are large enough to pass IMAGE_MIN_SIZE_KB (50 KB).
    """
    rng = random.Random(seed)
    img = Image.new("RGB", (w, h))
    pixels = []
    for y in range(h):
        for x in range(w):
            r = int(200 * x / w) + 30 + rng.randint(-25, 25)
            g = int(160 * y / h) + 40 + rng.randint(-25, 25)
            b = 120 + (20 if (x // 40 + y // 40) % 2 == 0 else 0) + rng.randint(-25, 25)
            pixels.append((max(0, min(r, 255)), max(0, min(g, 255)), max(0, min(b, 255))))
    img.putdata(pixels)
    return img


def _make_blurry_solid(w: int = 1920, h: int = 1080, color=(128, 90, 60)) -> Image.Image:
    """Near-solid color image — simulates a failed download or extreme blur."""
    img = Image.new("RGB", (w, h), color)
    return img


def _make_dark_image(w: int = 1080, h: int = 1920) -> Image.Image:
    """Very dark image — luminance ~15/255."""
    img = Image.new("RGB", (w, h), (10, 15, 20))
    return img


def _make_thumbnail(w: int = 200, h: int = 150) -> Image.Image:
    """Small thumbnail image — too small for Seedance."""
    img = Image.new("RGB", (w, h), (180, 100, 60))
    return img


# ---------- Tests: File-level blockers ----------

class TestFileLevelChecks:

    def test_file_not_found_blocks(self):
        result = assess_image("/nonexistent/path/image.jpg")
        assert not result.approved_for_video
        assert any("not found" in b.lower() for b in result.blockers)

    def test_low_resolution_blocked(self, tmp_dir):
        img = _make_thumbnail(800, 600)
        path = _save_image(tmp_dir, "small.jpg", img)
        result = assess_image(path)
        assert not result.approved_for_video
        assert any("resolution" in b.lower() for b in result.blockers)
        assert result.width == 800
        assert result.height == 600

    def test_minimum_resolution_blocks_correctly(self, tmp_dir):
        """Exactly at the threshold minus 1 → blocked."""
        img = _make_thumbnail(IMAGE_MIN_RESOLUTION_PX - 1, IMAGE_MIN_RESOLUTION_PX + 100)
        path = _save_image(tmp_dir, "just_below.jpg", img)
        result = assess_image(path)
        assert not result.approved_for_video
        assert any("resolution" in b.lower() for b in result.blockers)

    def test_exactly_at_resolution_threshold_passes(self, tmp_dir):
        img = Image.new("RGB", (IMAGE_MIN_RESOLUTION_PX, int(IMAGE_MIN_RESOLUTION_PX * 16/9)))
        # Add content so it's not a solid color
        for x in range(IMAGE_MIN_RESOLUTION_PX):
            for y in range(0, int(IMAGE_MIN_RESOLUTION_PX * 16/9), 20):
                img.putpixel((x, min(y, img.height - 1)), (x % 255, y % 255, 100))
        path = _save_image(tmp_dir, "exact_threshold.jpg", img)
        result = assess_image(path)
        # No resolution blocker
        assert not any("resolution" in b.lower() for b in result.blockers)


# ---------- Tests: Blur / solid detection ----------

class TestBlurDetection:

    def test_solid_color_blocked_as_blank(self, tmp_dir):
        img = _make_blurry_solid(1080, 1920, color=(128, 90, 60))
        path = _save_image(tmp_dir, "solid.jpg", img)
        result = assess_image(path)
        assert not result.approved_for_video
        assert result.blur_score < BLUR_SCORE_BLOCK
        assert any("blank" in b.lower() or "solid" in b.lower() or "blur" in b.lower()
                   for b in result.blockers)

    def test_near_black_blocked(self, tmp_dir):
        img = _make_dark_image()
        path = _save_image(tmp_dir, "dark.jpg", img)
        result = assess_image(path)
        assert not result.approved_for_video
        # Should be blocked by darkness check
        assert result.darkness_score < DARKNESS_SCORE_BLOCK

    def test_valid_news_photo_passes_blur(self, tmp_dir):
        img = _make_news_photo()
        path = _save_image(tmp_dir, "news.jpg", img)
        result = assess_image(path)
        # blur_score should be well above threshold
        assert result.blur_score >= BLUR_SCORE_BLOCK, (
            f"News photo blur_score={result.blur_score:.1f} should be >= {BLUR_SCORE_BLOCK}"
        )
        # No blur blocker
        assert not any(
            "blank" in b.lower() or "solid" in b.lower() for b in result.blockers
        )


# ---------- Tests: Darkness ----------

class TestDarknessDetection:

    def test_dark_image_blocked(self, tmp_dir):
        img = _make_dark_image(400, 400)
        path = _save_image(tmp_dir, "dark400.jpg", img)
        result = assess_image(path)
        assert result.darkness_score < DARKNESS_SCORE_BLOCK
        assert not result.approved_for_video

    def test_normal_brightness_passes(self, tmp_dir):
        img = _make_news_photo(400, 600)
        path = _save_image(tmp_dir, "normal.jpg", img)
        result = assess_image(path)
        assert result.darkness_score >= DARKNESS_SCORE_BLOCK


# ---------- Tests: File size ----------

class TestFileSizeCheck:

    def test_very_small_file_blocked(self, tmp_dir):
        """A 1×1 pixel image → file size << 50KB → blocked."""
        img = Image.new("RGB", (1, 1), (200, 100, 50))
        path = _save_image(tmp_dir, "tiny.jpg", img)
        result = assess_image(path)
        assert not result.approved_for_video
        assert result.file_size_kb < IMAGE_MIN_SIZE_KB

    def test_adequate_file_size_passes_check(self, tmp_dir):
        img = _make_news_photo(500, 500)
        path = _save_image(tmp_dir, "adequate.jpg", img)
        result = assess_image(path)
        # File size blocker should not be present for a real image
        assert not any("small" in b.lower() for b in result.blockers)


# ---------- Tests: Placeholder / test asset detection ----------

class TestPlaceholderDetection:

    def test_path_with_test_sentinel_blocked(self, tmp_dir):
        img = _make_news_photo()
        path = _save_image(tmp_dir, "test_image_scene1.jpg", img)
        result = assess_image(path)
        # Should be identified as test asset
        assert result.is_placeholder
        assert not result.approved_for_video

    def test_path_with_sample_sentinel_blocked(self, tmp_dir):
        img = _make_news_photo()
        path = _save_image(tmp_dir, "sample_anchor.jpg", img)
        result = assess_image(path)
        assert result.is_placeholder

    def test_normal_path_not_flagged(self, tmp_dir):
        img = _make_news_photo()
        path = _save_image(tmp_dir, "escena_1_img_0_1234567.jpg", img)
        result = assess_image(path)
        assert not result.is_placeholder


# ---------- Tests: Valid image passes ----------

class TestValidImagePasses:

    def test_valid_9_16_news_photo_approved(self, tmp_dir):
        img = _make_news_photo(1080, 1920)
        path = _save_image(tmp_dir, "valid_9_16.jpg", img)
        result = assess_image(path, preferred_aspect="9:16")
        # May have warnings but must have NO blockers
        assert result.approved_for_video, (
            f"Valid image should pass. Blockers: {result.blockers}"
        )
        assert result.quality_score > 0.5

    def test_valid_16_9_horizontal_approved(self, tmp_dir):
        img = _make_news_photo(1920, 1080)
        path = _save_image(tmp_dir, "valid_16_9.jpg", img)
        result = assess_image(path, preferred_aspect="16:9")
        assert result.approved_for_video, (
            f"Valid horizontal image should pass. Blockers: {result.blockers}"
        )

    def test_quality_score_range(self, tmp_dir):
        img = _make_news_photo(1080, 1920)
        path = _save_image(tmp_dir, "quality_range.jpg", img)
        result = assess_image(path)
        assert 0.0 <= result.quality_score <= 1.0

    def test_dimensions_populated(self, tmp_dir):
        img = _make_news_photo(1080, 1920)
        path = _save_image(tmp_dir, "dims.jpg", img)
        result = assess_image(path)
        assert result.width == 1080
        assert result.height == 1920

    def test_to_dict_has_all_fields(self, tmp_dir):
        img = _make_news_photo(1080, 1920)
        path = _save_image(tmp_dir, "dict.jpg", img)
        result = assess_image(path)
        d = result.to_dict()
        required = {
            "resolution_w", "resolution_h", "file_size_kb", "format",
            "blur_score", "darkness_score", "aspect_ratio",
            "aspect_ratio_deviation_pct", "is_placeholder",
            "has_text_artifacts", "has_parasite_logos",
            "approved_for_video", "blockers", "warnings", "quality_score",
        }
        for key in required:
            assert key in d, f"to_dict() missing key: {key!r}"


# ---------- Tests: Upload validation ----------

class TestUploadValidation:

    def test_valid_jpeg_upload(self, tmp_dir):
        img = _make_news_photo(1080, 1920)
        path = _save_image(tmp_dir, "upload.jpg", img, "JPEG")
        result = validate_upload(path)
        assert result.approved_for_video, f"Blockers: {result.blockers}"

    def test_valid_png_upload(self, tmp_dir):
        img = _make_news_photo(1080, 1920)
        path = _save_image(tmp_dir, "upload.png", img, "PNG")
        result = validate_upload(path)
        assert result.approved_for_video, f"Blockers: {result.blockers}"

    def test_invalid_extension_disguised_as_jpg(self, tmp_dir):
        """Write a plain text file with .jpg extension — magic bytes mismatch."""
        path = str(tmp_dir / "fake.jpg")
        with open(path, "wb") as f:
            f.write(b"This is not a JPEG file at all, just text content here!")
        result = validate_upload(path)
        assert not result.approved_for_video
        assert any("magic bytes" in b.lower() or "jpeg" in b.lower()
                   for b in result.blockers)
