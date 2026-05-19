"""Uploads local voice reference files to Replicate's Files API.

Usage:
    url = upload_voice_reference("anchor_voices/don_polibruh.wav")
    # Returns a Replicate CDN URL valid for ~24h; cached in .voice_url_cache.json
    # so subsequent calls skip the upload if the file hasn't changed.

The cache stores {local_path: {mtime, size, url}} so we only re-upload when
the file itself has been replaced (different mtime or size).

XTTS v2 reference audio requirements:
  - 6–30 seconds of clean speech (no music, no echo)
  - WAV or MP3
  - Single speaker only
  - Same language as the target TTS text for best results
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_CACHE_FILE = Path(__file__).parent / ".voice_url_cache.json"
_SUPPORTED_EXTS = {".wav", ".mp3", ".ogg", ".flac", ".m4a"}


def _load_cache() -> dict:
    if _CACHE_FILE.exists():
        try:
            return json.loads(_CACHE_FILE.read_text())
        except Exception:
            return {}
    return {}


def _save_cache(cache: dict) -> None:
    try:
        _CACHE_FILE.write_text(json.dumps(cache, indent=2))
    except Exception as e:
        logger.warning(f"voice_uploader: could not save cache: {e}")


def _file_fingerprint(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_mtime:.0f}:{stat.st_size}"


def upload_voice_reference(local_path: str | Path, force: bool = False) -> str:
    """Upload a voice reference file to Replicate and return its CDN URL.

    Args:
        local_path: Path to the local audio file (WAV/MP3 recommended).
        force: Re-upload even if the file is cached.

    Returns:
        A Replicate CDN URL string usable as the `speaker` input for XTTS v2.

    Raises:
        FileNotFoundError: If local_path doesn't exist.
        ValueError: If the file extension is not supported.
        RuntimeError: If the Replicate upload fails.
    """
    import replicate

    path = Path(local_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"voice_uploader: file not found: {path}")
    if path.suffix.lower() not in _SUPPORTED_EXTS:
        raise ValueError(
            f"voice_uploader: unsupported extension {path.suffix!r}. "
            f"Use one of: {sorted(_SUPPORTED_EXTS)}"
        )

    cache = _load_cache()
    key = str(path)
    fingerprint = _file_fingerprint(path)

    if not force and key in cache and cache[key].get("fingerprint") == fingerprint:
        cached_url = cache[key]["url"]
        logger.info(f"🎙  voice_uploader: using cached URL for {path.name}")
        return cached_url

    logger.info(f"🎙  voice_uploader: uploading {path.name} ({path.stat().st_size // 1024} KB)…")
    try:
        with open(path, "rb") as f:
            file_obj = replicate.files.create(f)
        url = file_obj.urls["get"]
        cache[key] = {"fingerprint": fingerprint, "url": url}
        _save_cache(cache)
        logger.info(f"✅ voice_uploader: uploaded → {url[:80]}")
        return url
    except Exception as e:
        raise RuntimeError(f"voice_uploader: Replicate upload failed: {e}") from e


def resolve_voice_reference(ref: str, force_upload: bool = False) -> Optional[str]:
    """Resolve a voice reference to a URL suitable for XTTS v2 `speaker` input.

    Accepts:
      - An HTTPS URL → returned as-is (Replicate can fetch it directly)
      - A local file path → uploaded via Replicate Files API
      - Empty string / None → returns None (caller falls back to MiniMax)
    """
    if not ref:
        return None
    if ref.startswith("https://") or ref.startswith("http://"):
        return ref
    return upload_voice_reference(ref, force=force_upload)


def list_anchor_voices(voices_dir: str | Path = "anchor_voices") -> dict[str, Path]:
    """Return {anchor_id: path} for every audio file in anchor_voices/.

    Scans for files named <anchor_id>.<ext> (e.g. don_polibruh.wav).
    """
    d = Path(voices_dir)
    if not d.exists():
        return {}
    result = {}
    for f in sorted(d.iterdir()):
        if f.suffix.lower() in _SUPPORTED_EXTS:
            result[f.stem] = f
    return result
