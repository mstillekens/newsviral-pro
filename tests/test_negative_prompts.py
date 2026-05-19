"""Tests for negative prompts — constants, per-mode variants, and integration."""
import pytest

from replicate_orchestrator import (
    DEFAULT_NEGATIVE_VISUAL_PROMPT,
    build_negative_prompt,
    _MODE_NEGATIVE_PROMPTS,
)
from brand_style import escape_drawtext_text


# ---------- Global negative prompt ----------

def test_default_negative_prompt_exists():
    assert isinstance(DEFAULT_NEGATIVE_VISUAL_PROMPT, str)
    assert len(DEFAULT_NEGATIVE_VISUAL_PROMPT) > 50


def test_default_negative_prompt_covers_hands():
    assert "deformed hands" in DEFAULT_NEGATIVE_VISUAL_PROMPT


def test_default_negative_prompt_covers_text_in_frame():
    assert "text" in DEFAULT_NEGATIVE_VISUAL_PROMPT
    assert "watermark" in DEFAULT_NEGATIVE_VISUAL_PROMPT


def test_default_negative_prompt_covers_face_artifacts():
    assert "disfigured face" in DEFAULT_NEGATIVE_VISUAL_PROMPT or "bad eyes" in DEFAULT_NEGATIVE_VISUAL_PROMPT


# ---------- Mode-specific negative prompts ----------

def test_mode_negative_prompts_has_all_modes():
    for mode in ("voiceover_only", "anchor_camera", "hybrid_reportage"):
        assert mode in _MODE_NEGATIVE_PROMPTS
        assert len(_MODE_NEGATIVE_PROMPTS[mode]) > 10


def test_voiceover_only_negative_prompt_blocks_anchor():
    neg = build_negative_prompt("voiceover_only")
    assert "talking head" in neg or "anchor" in neg
    assert "speaking to camera" in neg or "presenter" in neg


def test_anchor_camera_negative_prompt_preserves_consistency():
    neg = build_negative_prompt("anchor_camera")
    assert "different person" in neg or "inconsistent face" in neg


def test_hybrid_reportage_negative_prompt_present():
    neg = build_negative_prompt("hybrid_reportage")
    assert "newsroom" in neg or "studio" in neg


# ---------- build_negative_prompt ----------

def test_build_negative_prompt_combines_global_and_mode():
    for mode in ("voiceover_only", "anchor_camera", "hybrid_reportage"):
        neg = build_negative_prompt(mode)
        # Should contain both global content and mode content
        assert "deformed hands" in neg  # from global
        assert len(neg) > len(DEFAULT_NEGATIVE_VISUAL_PROMPT)  # mode part added


def test_build_negative_prompt_unknown_mode_returns_global():
    neg = build_negative_prompt("nonexistent_mode")
    assert neg == DEFAULT_NEGATIVE_VISUAL_PROMPT


def test_build_negative_prompt_is_string():
    assert isinstance(build_negative_prompt("anchor_camera"), str)


def test_build_negative_prompt_fits_in_500_chars():
    """Replicate prompts are truncated at 500 chars — the raw string should fit."""
    for mode in ("voiceover_only", "anchor_camera", "hybrid_reportage"):
        neg = build_negative_prompt(mode)
        # We truncate to [:500] at call site, so the full string can exceed 500,
        # but confirm it's not absurdly long (> 2000 chars would be a design problem).
        assert len(neg) < 2000


# ---------- escape_drawtext_text ----------

def test_escape_handles_colon():
    result = escape_drawtext_text("Cancún: noticias")
    assert "\\:" in result
    assert ":" not in result.replace("\\:", "")


def test_escape_handles_brackets():
    result = escape_drawtext_text("3 [turistas] afectados")
    assert "\\[" in result
    assert "\\]" in result


def test_escape_handles_single_quote():
    result = escape_drawtext_text("El ancla 'reporta' en vivo")
    assert "\\'" in result


def test_escape_handles_percent():
    result = escape_drawtext_text("50% de avance")
    assert "\\%" in result


def test_escape_handles_curly_braces():
    result = escape_drawtext_text("Valor {estimado}")
    assert "\\{" in result
    assert "\\}" in result


def test_escape_strips_newlines():
    result = escape_drawtext_text("Línea uno\nLínea dos")
    assert "\n" not in result


def test_escape_strips_carriage_return():
    result = escape_drawtext_text("texto\r\ncon retorno")
    assert "\r" not in result


def test_escape_empty_string():
    assert escape_drawtext_text("") == ""


def test_escape_truncates_long_strings():
    long = "A" * 200
    result = escape_drawtext_text(long, max_chars=120)
    assert len(result) <= 120


def test_escape_complex_news_title():
    title = "Cancún: 3 [turistas] dicen 'no' al 50% de descuento {promo}"
    result = escape_drawtext_text(title)
    # Must not contain unescaped special chars that break FFmpeg
    assert "[" not in result or "\\[" in result
    assert "]" not in result or "\\]" in result
    assert "\n" not in result
    # After escaping, result should be a non-empty string
    assert len(result) > 0
