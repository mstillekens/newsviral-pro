# Generación Higgsfield — Plan de implementación (v1: solo video, CLI)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development o executing-plans. Steps use checkbox (`- [ ]`).

**Goal:** Un canal con `video_model: "higgsfield-seedance-2"` anima los stills con Seedance 2.0 de Higgsfield (CLI), conservando FLUX + MiniMax + composición. Falla con gracia a `"FAILED"`/slate.

**Architecture:** Provider routing en `model_router.py`; módulo nuevo `higgsfield_video.py` (shell async al CLI + parse defensivo + download); una rama en `replicate_orchestrator._animate_single`.

**Tech Stack:** Python 3 async, subprocess (CLI higgsfield), httpx, pytest. Venv: `/Users/jr/projects/NewsViral/.venv/bin/python`.

**Spec:** `docs/superpowers/specs/2026-06-02-higgsfield-generation-design.md`. Decisiones: v1 solo video; transporte CLI. Verificación con run real = manual (gasta créditos).

---

## File Structure
- **Modify** `model_router.py` — `VideoModelSpec.provider`/`higgsfield_jst` + entrada `higgsfield-seedance-2` + `resolve_video_provider` / `resolve_higgsfield_jst`.
- **Create** `higgsfield_video.py` — `_extract_video_url`, `animate_still_higgsfield` (+ helpers `_run_higgsfield_cli`, `_download`).
- **Modify** `replicate_orchestrator.py` — rama provider en `_animate_single` (~:499, antes de resolver Replicate).
- **Test** `tests/test_model_router.py` (existe?), `tests/test_higgsfield_video.py` (crear), `tests/test_higgsfield_orchestrator_branch.py` (crear).

---

## Task 1: Provider routing en `model_router.py`

**Files:** Modify `model_router.py`; Test `tests/test_model_router.py`

- [ ] **Step 1: Write the failing test** (crear `tests/test_model_router.py` si no existe, o añadir)
```python
def test_provider_routing():
    from model_router import resolve_video_provider, resolve_higgsfield_jst
    assert resolve_video_provider("higgsfield-seedance-2") == "higgsfield"
    assert resolve_video_provider("seedance-2-pro") == "replicate"
    assert resolve_video_provider("seedance-1-pro") == "replicate"
    assert resolve_higgsfield_jst("higgsfield-seedance-2") == "seedance_2_0"
```

- [ ] **Step 2: Run → FAIL** (`ImportError`)
Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_model_router.py::test_provider_routing -v`

- [ ] **Step 3: Implement**
En `model_router.py`, añadir a `VideoModelSpec` (tras `notes: str = ""`):
```python
    provider: str = "replicate"      # "replicate" | "higgsfield"
    higgsfield_jst: str = ""         # job_set_type del CLI (p. ej. "seedance_2_0")
```
Añadir a `VIDEO_MODELS` (junto a las otras entradas):
```python
    "higgsfield-seedance-2": VideoModelSpec(
        replicate_id="",
        cost_per_scene_usd=0.30,
        provider="higgsfield",
        higgsfield_jst="seedance_2_0",
        supports_9_16=True,
        max_duration_secs=15,
        supports_image_input=True,
        notes="Seedance 2.0 vía CLI de Higgsfield (i2v). Fallos auto-reembolsan.",
    ),
```
Añadir helpers a nivel módulo (junto a `resolve_replicate_video_id`):
```python
def resolve_video_provider(video_model: str) -> str:
    spec = VIDEO_MODELS.get(video_model)
    return spec.provider if spec else "replicate"


def resolve_higgsfield_jst(video_model: str) -> str:
    spec = VIDEO_MODELS.get(video_model)
    return spec.higgsfield_jst if spec else ""
```

- [ ] **Step 4: Run → PASS**

- [ ] **Step 5: Commit**
```bash
git add model_router.py tests/test_model_router.py
git commit -m "feat(router): provider routing (replicate|higgsfield) + modelo higgsfield-seedance-2

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 2: `higgsfield_video.py` — animar still vía CLI

**Files:** Create `higgsfield_video.py`; Test `tests/test_higgsfield_video.py`

- [ ] **Step 1: Write the failing test** (crear `tests/test_higgsfield_video.py`)
```python
import asyncio
import json
from unittest.mock import patch, AsyncMock

from higgsfield_video import _extract_video_url, animate_still_higgsfield


def test_extract_video_url_shapes():
    assert _extract_video_url({"results": {"raw": {"url": "http://a/raw.mp4"}}}) == "http://a/raw.mp4"
    assert _extract_video_url({"results": {"min": {"url": "http://a/min.mp4"}}}) == "http://a/min.mp4"
    assert _extract_video_url({"video_url": "http://a/v.mp4"}) == "http://a/v.mp4"
    assert _extract_video_url({"output": "http://a/o.mp4"}) == "http://a/o.mp4"
    assert _extract_video_url({"nope": 1}) is None


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def test_animate_success(tmp_path):
    job_json = json.dumps([{"results": {"raw": {"url": "http://x/v.mp4"}}}])
    with patch("higgsfield_video._run_higgsfield_cli", new=AsyncMock(return_value=(0, job_json, ""))), \
         patch("higgsfield_video._download", new=AsyncMock(return_value=None)):
        out = _run(animate_still_higgsfield("/tmp/img.png", "motion", 0, 5, "9:16", "720p", tmp_path))
    assert out.endswith("video_1.mp4")


def test_animate_cli_missing_returns_failed(tmp_path):
    with patch("higgsfield_video._run_higgsfield_cli", new=AsyncMock(side_effect=FileNotFoundError())):
        out = _run(animate_still_higgsfield("/tmp/img.png", "motion", 0, 5, "9:16", "720p", tmp_path))
    assert out == "FAILED"


def test_animate_nonzero_rc_returns_failed(tmp_path):
    with patch("higgsfield_video._run_higgsfield_cli", new=AsyncMock(return_value=(1, "", "Session expired"))):
        out = _run(animate_still_higgsfield("/tmp/img.png", "motion", 0, 5, "9:16", "720p", tmp_path))
    assert out == "FAILED"


def test_animate_no_url_returns_failed(tmp_path):
    with patch("higgsfield_video._run_higgsfield_cli", new=AsyncMock(return_value=(0, "[{}]", ""))):
        out = _run(animate_still_higgsfield("/tmp/img.png", "motion", 0, 5, "9:16", "720p", tmp_path))
    assert out == "FAILED"
```

- [ ] **Step 2: Run → FAIL** (`ModuleNotFoundError`)

- [ ] **Step 3: Implement** — crear `higgsfield_video.py`:
```python
"""Animación de stills con Seedance 2.0 de Higgsfield vía el CLI (SP3 v1).

`higgsfield generate create seedance_2_0 --image <still> --prompt <motion>
--duration N --aspect_ratio 9:16 --resolution 720p --wait --json`. Devuelve el
mp4 local o el sentinel "FAILED" (→ el compositor renderiza slate). Nunca rompe.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

FAILED = "FAILED"


def _extract_video_url(job: dict) -> Optional[str]:
    """Parser defensivo del job del CLI (el shape exacto se confirma en run real)."""
    if not isinstance(job, dict):
        return None
    res = job.get("results") or {}
    if isinstance(res, dict):
        for k in ("raw", "min"):
            v = res.get(k)
            if isinstance(v, dict) and isinstance(v.get("url"), str):
                return v["url"]
    for k in ("video_url", "url", "output"):
        v = job.get(k)
        if isinstance(v, str) and v.startswith("http"):
            return v
        if isinstance(v, list) and v and isinstance(v[0], str):
            return v[0]
    return None


async def _run_higgsfield_cli(args: list, timeout_s: int) -> tuple:
    proc = await asyncio.create_subprocess_exec(
        "higgsfield", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def _download(url: str, path: Path) -> None:
    async with httpx.AsyncClient(timeout=180) as client:
        r = await client.get(url)
        r.raise_for_status()
        path.write_bytes(r.content)


async def animate_still_higgsfield(
    image_path: str, motion_prompt: str, index: int,
    duration: int, aspect_ratio: str, resolution: str, output_dir,
    timeout_s: int = 900,
) -> str:
    args = [
        "generate", "create", "seedance_2_0",
        "--image", str(image_path),
        "--prompt", (motion_prompt or "subtle camera push-in, natural light")[:500],
        "--duration", str(int(duration)),
        "--aspect_ratio", aspect_ratio,
        "--resolution", resolution,
        "--wait", "--json",
    ]
    try:
        rc, out, err = await _run_higgsfield_cli(args, timeout_s)
    except (FileNotFoundError, asyncio.TimeoutError, OSError) as e:
        logger.warning(f"[HF-VID-{index+1}] CLI no disponible ({type(e).__name__}) → FAILED")
        return FAILED
    if rc != 0:
        logger.warning(f"[HF-VID-{index+1}] CLI rc={rc}: {err[-200:]} → FAILED")
        return FAILED
    try:
        data = json.loads(out)
        job = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else {})
        url = _extract_video_url(job)
    except (json.JSONDecodeError, IndexError, TypeError) as e:
        logger.warning(f"[HF-VID-{index+1}] JSON no parseable: {e} → FAILED")
        return FAILED
    if not url:
        logger.warning(f"[HF-VID-{index+1}] sin URL en el job → FAILED")
        return FAILED
    out_path = Path(output_dir) / f"video_{index+1}.mp4"
    try:
        await _download(url, out_path)
    except Exception as e:
        logger.warning(f"[HF-VID-{index+1}] descarga falló: {e} → FAILED")
        return FAILED
    try:
        from spend_tracker import record_spend
        record_spend("higgsfield/seedance_2_0", scene=f"escena_{index+1}")
    except Exception:
        pass
    logger.info(f"✅ [HF-VID-{index+1}] Seedance 2.0 (Higgsfield) → {out_path}")
    return str(out_path)
```
(Nota: el import de `record_spend` es defensivo — verificar el módulo real donde vive `record_spend` en el repo, p. ej. `replicate_orchestrator` lo importa; usar la misma fuente.)

- [ ] **Step 4: Run → PASS** (`pytest tests/test_higgsfield_video.py -v`)

- [ ] **Step 5: Commit**
```bash
git add higgsfield_video.py tests/test_higgsfield_video.py
git commit -m "feat(higgsfield): animate_still_higgsfield vía CLI con fallback FAILED

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 3: Rama de provider en `_animate_single`

**Files:** Modify `replicate_orchestrator.py` (~:499); Test `tests/test_higgsfield_orchestrator_branch.py`

- [ ] **Step 1: Write the failing test** (crear `tests/test_higgsfield_orchestrator_branch.py`)
```python
import asyncio
from unittest.mock import patch, AsyncMock

from replicate_orchestrator import ReplicateOrchestrator, ReplicateConfig


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def test_animate_single_routes_to_higgsfield(tmp_path):
    cfg = ReplicateConfig(api_token="x", video_model="higgsfield-seedance-2",
                          video_aspect_ratio="9:16")
    orch = ReplicateOrchestrator(cfg)
    orch.output_dir = tmp_path
    with patch("replicate_orchestrator.is_generic_scene", return_value=False), \
         patch("replicate_orchestrator.animate_still_higgsfield",
               new=AsyncMock(return_value=str(tmp_path / "video_1.mp4"))) as m:
        out = _run(orch._animate_single("/tmp/img.png", "anchor talking to camera", 0))
    assert m.called
    assert out.endswith("video_1.mp4")
```
(Si `ReplicateOrchestrator.__init__` hace trabajo pesado/red, construir con `__new__` y setear `config`/`output_dir`/`rate_limiter` mínimos — ajustar al patrón real del repo.)

- [ ] **Step 2: Run → FAIL**

- [ ] **Step 3: Implement**
En `replicate_orchestrator.py`: importar arriba `from higgsfield_video import animate_still_higgsfield` y `from model_router import resolve_video_provider` (junto a `resolve_replicate_video_id`). En `_animate_single`, tras el bloque Pexels (después de `return str(local)` del Pexels, antes de `rl_retries = 0` ~:499), añadir:
```python
        # Provider Higgsfield (SP3): anima con Seedance 2.0 vía CLI.
        if resolve_video_provider(self.config.video_model) == "higgsfield":
            return await animate_still_higgsfield(
                image_url, motion_prompt, index,
                duration=self.config.video_duration,
                aspect_ratio=self.config.video_aspect_ratio,
                resolution=self.config.video_resolution,
                output_dir=self.output_dir,
            )
```

- [ ] **Step 4: Run → PASS** + suite completa `pytest tests/ -q`

- [ ] **Step 5: Commit**
```bash
git add replicate_orchestrator.py tests/test_higgsfield_orchestrator_branch.py
git commit -m "feat(orchestrator): rutear video a Higgsfield cuando el canal lo elige

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review
- **Cobertura del spec:** provider routing (T1), módulo CLI con fallback (T2), rama en el orquestador (T3). ✓
- **Placeholders:** ninguno; código real en cada step.
- **Consistencia:** `resolve_video_provider(key)->str`, `resolve_higgsfield_jst(key)->str`, `animate_still_higgsfield(...)->str` (mp4 o "FAILED"), `_extract_video_url(job)->str|None`. Usados consistentes en T2/T3.
- **Riesgos:** (1) `record_spend` — verificar el módulo real (T2 lo importa defensivo). (2) `ReplicateConfig` campos `video_resolution`/`video_duration`/`video_aspect_ratio` — verificar nombres exactos en el repo antes de T3 (el spec/Agent map los usa así). (3) shape `--json` sin verificar → parser defensivo + "FAILED" (run real pendiente, manual).

## Execution Handoff
Subagent-driven: un implementer para los 3 tasks (acoplados al feature de provider). Controller-review (diff + suite). La verificación con generación real (gasta créditos) queda como paso manual del usuario.
