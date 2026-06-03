# House Style Engine — Plan 1B: Render & Config

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Aplicar el estilo viral al render: Ken Burns en stills, captions kinéticos, loudness unificado (−14/−1.5), duración 22–28s, cover coherente con el gancho, y validación de safe-zones.

**Architecture:** Conectar/mejorar el sistema M12 existente (`overlay_renderer`, `subtitle_generator`, `safe_zones`) y el compositor FFmpeg. Cambios localizados en `video_compositor.py`, `overlay_renderer.py`, `subtitle_generator.py`, `video_config.py`, `channel_engine/config.py`, `cover_generator.py`, `webapp/server.py`. Depende de Plan 1A (el `on_screen_text` ya fluye a `SceneState`).

**Tech Stack:** Python 3, FFmpeg (drawtext/zoompan/loudnorm), pytest. Venv: `/Users/jr/projects/NewsViral/.venv/bin/python`. Correr tests: `… -m pytest <archivo> -v`.

**Prerequisito:** Plan 1A mergeado/aplicado (Task 1 de 1A: `SceneState.on_screen_text` poblado).

---

## File Structure

- **Modify** `video_compositor.py` — Ken Burns en `_compose_from_images` (WS4); helper `_loudnorm()` + params de loudness en `__init__` (WS7).
- **Modify** `overlay_renderer.py` — animación (alpha fade-in) en `build_drawtext_filter` + estilo `tiktok_kinetic` (WS3a).
- **Modify** `subtitle_generator.py` — `generate_hook_words()` word-by-word para el gancho (WS3b).
- **Modify** `video_config.py` — default loudness −14; helper de duración (WS7/WS8).
- **Modify** `channel_engine/config.py` — `ExportConfig.true_peak_dbtp` −1.5 (WS7).
- **Modify** `webapp/server.py` — consumir `duration_target_s` (WS8); `cover_text` = gancho (WS6).
- **Create** `cover_text.py` — helper `cover_text_for(script, item)` testeable (WS6).
- **Test** `tests/test_overlays.py`, `tests/test_video_config.py`, `tests/test_channel_engine.py`, nuevos `tests/test_kenburns.py`, `tests/test_cover_text.py`.

---

## Task 1: Ken Burns en stills normales (WS4)

Hoy `_compose_from_images` usa `-loop 1` estático. Reusar la expresión zoompan de `_render_ken_burns`.

**Files:**
- Modify: `video_compositor.py:303-316` (el loop `filter_parts`)
- Test: `tests/test_kenburns.py` (crear)

- [ ] **Step 1: Write the failing test**

Crear `tests/test_kenburns.py`:
```python
from video_compositor import _still_scene_filter

def test_still_scene_filter_has_zoompan():
    f = _still_scene_filter(v_in=0, idx=0, dur=6.0, width=1080, height=1920, fps=30)
    assert "zoompan" in f
    assert "[v0]" in f
    # push lento centrado (reusa la expresión de _render_ken_burns)
    assert "min(zoom+0.0008,1.15)" in f
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_kenburns.py -v`
Expected: FAIL — `ImportError: cannot import name '_still_scene_filter'`.

- [ ] **Step 3: Write minimal implementation**

En `video_compositor.py`, a nivel de módulo (junto a otras funciones helper), añadir:
```python
def _still_scene_filter(v_in: int, idx: int, dur: float, width: int, height: int, fps: int) -> str:
    """Filtro por-escena para un still: scale 2x + zoompan push lento + pad → [vidx].

    Reusa la expresión de _render_ken_burns para que ningún frame quede estático.
    """
    frames = max(1, int(dur * fps))
    return (
        f"[{v_in}:v]scale={width*2}:{height*2}:flags=lanczos,"
        f"zoompan=z='min(zoom+0.0008,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={frames}:s={width}x{height}:fps={fps},"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{idx}]"
    )
```
Luego en `_compose_from_images`, reemplazar el bloque que arma `filter_parts.append(... [v{idx}])` (`video_compositor.py:308-311`) por:
```python
            filter_parts.append(
                _still_scene_filter(v_in, idx, scenes[idx][2], self.style.width, self.style.height, self.style.fps)
            )
```
(`scenes[idx][2]` es la duración `dur` de esa escena, según la tupla `(img_path, audio_path, dur)`.)

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_kenburns.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add video_compositor.py tests/test_kenburns.py
git commit -m "feat(compositor): Ken Burns en stills normales (no solo fallback)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 2: Loudness unificado −14 / −1.5 (WS7)

Hoy 3 strings hardcoded `loudnorm=I=-14:TP=-1.0:LRA=11` (`:219, :530, :608`) y `__init__` no recibe target.

**Files:**
- Modify: `video_compositor.py:71-97` (`__init__`) + `:219, :530, :608` (loudnorm)
- Modify: `channel_engine/config.py:76` (`true_peak_dbtp`)
- Modify: `video_config.py:76` (default `target_loudness_lufs`)
- Test: `tests/test_video_config.py`

- [ ] **Step 1: Write the failing test**

Añadir a `tests/test_video_config.py`:
```python
def test_compositor_loudnorm_filter_uses_targets():
    from video_compositor import VideoCompositor
    c = VideoCompositor.__new__(VideoCompositor)  # bypass ffmpeg check
    c._lufs = -14.0
    c._tp = -1.5
    assert c._loudnorm() == "loudnorm=I=-14.0:TP=-1.5:LRA=11"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_video_config.py::test_compositor_loudnorm_filter_uses_targets -v`
Expected: FAIL — `AttributeError: 'VideoCompositor' object has no attribute '_loudnorm'`.

- [ ] **Step 3: Write minimal implementation**

En `VideoCompositor.__init__` (`video_compositor.py:71-77`), añadir params y guardarlos (tras `self.anchor = anchor`):
```python
    def __init__(
        self,
        config: BrandingConfig = None,
        news_title: str = "",
        news_source: str = "",
        anchor=None,
        target_lufs: float = -14.0,
        true_peak: float = -1.5,
    ):
```
y dentro del cuerpo (tras `self.anchor = anchor`):
```python
        self._lufs = float(target_lufs)
        self._tp = float(true_peak)
```
Añadir el método helper a la clase:
```python
    def _loudnorm(self) -> str:
        return f"loudnorm=I={self._lufs}:TP={self._tp}:LRA=11"
```
Reemplazar los 3 usos hardcoded `loudnorm=I=-14:TP=-1.0:LRA=11` (`:219`, `:530`, `:608`) por `{self._loudnorm()}` dentro de su f-string (p. ej. en el chain de `:219` y en `export_mp4` `:608`). Verificar visualmente cada uno.

Alinear las otras fuentes:
- `video_config.py:76`: `target_loudness_lufs: float = -14.0` (era −16.0).
- `channel_engine/config.py:76`: `true_peak_dbtp: float = -1.5` (era −1.0).

En `webapp/server.py`, donde se construye el `VideoCompositor` (`:468-476`), pasar los targets desde cfg:
```python
            compositor = VideoCompositor(
                BrandingConfig(
                    colors={"primary": "#235B4E", "accent": "#9F2241", "bg": "#000000"},
                    vertical=cfg.vertical,
                ),
                news_title=item.title,
                news_source=item.source,
                anchor=anchor,
                target_lufs=cfg.target_loudness_lufs,
                true_peak=cfg.true_peak_db,
            )
```
(Hacer lo mismo en los otros sitios donde se instancia `VideoCompositor` — Phase B `:954`-ish y regen — buscando `VideoCompositor(`.)

- [ ] **Step 4: Run test + full suite**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_video_config.py tests/test_channel_engine.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add video_compositor.py video_config.py channel_engine/config.py webapp/server.py tests/test_video_config.py
git commit -m "fix(audio): unificar loudness a -14 LUFS / -1.5 dBTP configurable

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 3: Duración 22–28s desde `duration_target_s` (WS8)

Hoy `duration_target_s` del canal se descarta (`server.py:329-338`); largo = `scene_count × scene_duration_secs`.

**Files:**
- Create: helper en `video_config.py`
- Modify: `webapp/server.py:335-338` (consumir `duration_target_s`)
- Modify: `channel_engine/config.py:55` (default `duration_target_s` → 25)
- Test: `tests/test_video_config.py`

- [ ] **Step 1: Write the failing test**

```python
def test_scene_duration_from_target():
    from video_config import scene_duration_from_target
    # 25s / 5 escenas = 5s/escena
    assert scene_duration_from_target(25, 5) == 5
    # clamp inferior 3s (escenas <3s degradan Seedance)
    assert scene_duration_from_target(12, 8) == 3
    # clamp superior 15s
    assert scene_duration_from_target(90, 3) == 15
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_video_config.py::test_scene_duration_from_target -v`
Expected: FAIL — `ImportError`.

- [ ] **Step 3: Write minimal implementation**

En `video_config.py` (nivel módulo) añadir:
```python
def scene_duration_from_target(target_s: int, scene_count: int) -> int:
    """Deriva duración por escena de la duración objetivo, con clamps 3–15s."""
    if scene_count <= 0:
        return 8
    return max(3, min(15, round(target_s / scene_count)))
```
En `channel_engine/config.py:55`, cambiar el default del campo:
```python
    duration_target_s: int = Field(default=25, ge=15, le=90)
```
En `webapp/server.py`, dentro del bloque de overrides de canal (`:335-338`), después de fijar `cfg.scene_count`, derivar la duración:
```python
            if _kw.get("scenes") and not opts.get("scene_count"):
                cfg.scene_count = _kw["scenes"]
            if _kw.get("duration_target_s") and not opts.get("scene_duration_secs"):
                from video_config import scene_duration_from_target
                cfg.scene_duration_secs = scene_duration_from_target(
                    _kw["duration_target_s"], cfg.scene_count
                )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_video_config.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add video_config.py channel_engine/config.py webapp/server.py tests/test_video_config.py
git commit -m "feat(config): derivar scene_duration de duration_target_s (banda 22-28s)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 4: Captions con animación de entrada (WS3a)

Añadir un estilo `tiktok_kinetic` con fade-in (alpha) para dar "pop". `build_drawtext_filter` hoy no anima.

**Files:**
- Modify: `overlay_renderer.py:29-85` (`OVERLAY_STYLES`) + `:146-170` (`build_drawtext_filter`)
- Test: `tests/test_overlays.py`

- [ ] **Step 1: Write the failing test**

```python
def test_kinetic_style_adds_alpha_fadein():
    from overlay_renderer import build_drawtext_filter, OVERLAY_STYLES
    from overlay_model import OverlayItem
    from safe_zones import get_safe_zone
    assert "tiktok_kinetic" in OVERLAY_STYLES
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    ov = OverlayItem(scene_id="escena_1", scene_index=0, text="Gancho",
                     start_time=0.0, end_time=2.0, position="center",
                     style="tiktok_kinetic", font_size=72)
    result = build_drawtext_filter(ov, sz, "/tmp/font.ttf")
    assert "alpha=" in result
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_overlays.py::test_kinetic_style_adds_alpha_fadein -v`
Expected: FAIL — `assert 'tiktok_kinetic' in OVERLAY_STYLES`.

- [ ] **Step 3: Write minimal implementation**

En `overlay_renderer.py`, añadir el estilo al dict `OVERLAY_STYLES` (tras `"urgent"`):
```python
    "tiktok_kinetic": {
        "fontcolor": "white",
        "bordercolor": "black",
        "borderw": 5,
        "shadowcolor": "0x000000@0.6",
        "shadowx": 2,
        "shadowy": 2,
        "box": 0,
        "boxcolor": "0x000000@0.0",
        "boxborderw": 0,
        "animate": True,
    },
```
En `build_drawtext_filter`, justo antes del `return ":".join(parts)` (`:170`), añadir el alpha fade-in cuando el estilo lo pide:
```python
    if style_cfg.get("animate"):
        # fade-in 150ms desde el inicio del overlay
        parts.append(
            f"alpha='if(lt(t\\,{start:.3f}+0.15)\\,(t-{start:.3f})/0.15\\,1)'"
        )
```

- [ ] **Step 4: Run test + overlay suite**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_overlays.py -v`
Expected: PASS (incluye los 40+ existentes).

- [ ] **Step 5: Commit**

```bash
git add overlay_renderer.py tests/test_overlays.py
git commit -m "feat(overlays): estilo tiktok_kinetic con fade-in para captions

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 5: Gancho word-by-word (WS3b)

Para la escena 1, revelar el gancho palabra por palabra (build-up acumulativo) en vez de un solo bloque.

**Files:**
- Modify: `subtitle_generator.py` (nueva función `generate_hook_words`)
- Test: `tests/test_overlays.py`

- [ ] **Step 1: Write the failing test**

```python
def test_generate_hook_words_cumulative():
    from subtitle_generator import generate_hook_words
    items = generate_hook_words("Playa cerrada en Tulum", "escena_1", 0, 6.0)
    # 4 palabras → 4 overlays acumulativos con starts crecientes
    assert len(items) == 4
    assert items[0].text == "PLAYA"
    assert items[-1].text == "PLAYA CERRADA EN TULUM"
    assert items[0].start_time < items[-1].start_time
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_overlays.py::test_generate_hook_words_cumulative -v`
Expected: FAIL — `ImportError: cannot import name 'generate_hook_words'`.

- [ ] **Step 3: Write minimal implementation**

En `subtitle_generator.py`, añadir:
```python
def generate_hook_words(
    hook_text: str,
    scene_id: str,
    scene_index: int,
    duration_secs: float,
    style: str = "tiktok_kinetic",
) -> List[OverlayItem]:
    """Revela el gancho palabra por palabra (texto acumulado), centrado.

    Cada palabra aparece en orden; el bloque acumulado se mantiene hasta el
    final de la ventana del gancho (máx 0.4×duración o 3s).
    """
    words = (hook_text or "").strip().upper().split()
    if not words:
        return []
    window = min(3.0, max(1.2, duration_secs * 0.4))
    per_word = window / len(words)
    items: List[OverlayItem] = []
    end = round(window, 2)
    for i in range(len(words)):
        start = round(i * per_word, 3)
        items.append(OverlayItem(
            scene_id=scene_id,
            scene_index=scene_index,
            type="on_screen_text",
            text=" ".join(words[: i + 1]),
            start_time=start,
            end_time=end,
            position="center",
            style=style,
            font_size=72,
            max_width_pct=0.82,
            safe_zone=True,
            background="none",
        ))
    return items
```
Y en `generate_overlays_for_job`, para la escena de índice 0, usar `generate_hook_words(scene.on_screen_text, ...)` en lugar de `generate_on_screen_text_overlay(...)` cuando `scene.scene_index == 0 and scene.on_screen_text`. Reemplazar el bloque `if scene.on_screen_text:` (`subtitle_generator.py:300-309`) por:
```python
        if scene.on_screen_text:
            if scene.scene_index == 0:
                all_overlays.extend(
                    generate_hook_words(scene.on_screen_text, scene.scene_id, scene.scene_index, duration)
                )
            else:
                ost = generate_on_screen_text_overlay(
                    scene.on_screen_text, scene.scene_id, scene.scene_index, duration,
                    has_subtitles=bool(subtitles),
                )
                if ost:
                    all_overlays.append(ost)
```

- [ ] **Step 4: Run test + suite**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_overlays.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add subtitle_generator.py tests/test_overlays.py
git commit -m "feat(overlays): gancho word-by-word en la escena 1

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 6: Cover coherente con el gancho (WS6)

Hoy `cover_text = item.title[:60]` (`server.py:450`). Usar el gancho (`on_screen_text` de la escena 1).

**Files:**
- Create: `cover_text.py`
- Modify: `webapp/server.py:450`
- Test: `tests/test_cover_text.py` (crear)

- [ ] **Step 1: Write the failing test**

Crear `tests/test_cover_text.py`:
```python
from cover_text import cover_text_for

class _S:  # stub Script-like
    def __init__(self, scenes): self.scenes = scenes
class _I:  # stub item
    def __init__(self, title): self.title = title

def test_cover_uses_hook_when_present():
    s = _S({"escena_1": {"on_screen_text": "PLAYA CERRADA EN TULUM"}})
    assert cover_text_for(s, _I("Cierran playa por marea roja en Tulum")) == "PLAYA CERRADA EN TULUM"

def test_cover_falls_back_to_title():
    s = _S({"escena_1": {"on_screen_text": ""}})
    assert cover_text_for(s, _I("Cierran playa")) == "Cierran playa"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_cover_text.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'cover_text'`.

- [ ] **Step 3: Write minimal implementation**

Crear `cover_text.py`:
```python
"""Deriva el texto del cover, priorizando el gancho on-screen de la escena 1."""
from __future__ import annotations


def cover_text_for(script, item) -> str:
    """Cover text = gancho de la escena 1 (on_screen_text) si existe, si no el título."""
    hook = ""
    try:
        hook = (script.scenes.get("escena_1", {}).get("on_screen_text") or "").strip()
    except Exception:
        hook = ""
    return hook or (item.title or "")[:60]
```
En `webapp/server.py:450`, cambiar:
```python
                cover_text = item.title[:60]
```
por:
```python
                from cover_text import cover_text_for
                cover_text = cover_text_for(script, item)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_cover_text.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cover_text.py webapp/server.py tests/test_cover_text.py
git commit -m "feat(cover): texto del cover = gancho de la escena 1 (coherencia)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 7: Validación de safe-zones pre-export (WS5)

Guard testeable: dada una lista de overlays + safe-zone, ninguno cae en las zonas UI (top/bottom/right). Los captions ya usan `safe_zones`; esto añade el chequeo explícito.

**Files:**
- Modify: `safe_zones.py` (helper `violates_safe_zone`)
- Test: `tests/test_overlays.py`

- [ ] **Step 1: Write the failing test**

```python
def test_violates_safe_zone():
    from safe_zones import get_safe_zone, violates_safe_zone
    sz = get_safe_zone("tiktok", "9:16", 1080, 1920)
    # y dentro de banda segura → False
    assert violates_safe_zone(y=int(1920*0.55), font_size=64, line_count=1, sz=sz) is False
    # y pegado al fondo (zona caption) → True
    assert violates_safe_zone(y=1900, font_size=64, line_count=1, sz=sz) is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_overlays.py::test_violates_safe_zone -v`
Expected: FAIL — `ImportError: cannot import name 'violates_safe_zone'`.

- [ ] **Step 3: Write minimal implementation**

En `safe_zones.py` (nivel módulo, tras `get_safe_zone`):
```python
def violates_safe_zone(y: int, font_size: int, line_count: int, sz: "SafeZone") -> bool:
    """True si un bloque de texto en `y` pisa la zona UI superior o inferior."""
    text_block_h = font_size * line_count + 10
    top_limit = sz.top_margin
    bottom_limit = sz.canvas_height - sz.bottom_margin
    return y < top_limit or (y + text_block_h) > bottom_limit
```

- [ ] **Step 4: Run test + suite**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_overlays.py -v`
Expected: PASS.

- [ ] **Step 5: Run the full suite (no regressions)**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/ -q`
Expected: PASS (verde).

- [ ] **Step 6: Commit**

```bash
git add safe_zones.py tests/test_overlays.py
git commit -m "feat(safe-zones): helper violates_safe_zone para validación pre-export

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review

**Spec coverage (Sub-proyecto 1, render/config):**
- WS3 captions kinéticos → Task 4 (animación) + Task 5 (word-by-word gancho). ✓
- WS4 Ken Burns en stills → Task 1. ✓
- WS5 safe-zones → Task 7 (validación; captions ya ruteaban por `safe_zones`). ✓ (rutear el lower-third legacy por SafeZone se deja como mejora opcional — el cover ya está en banda 0.62 y el lower-third es elemento legacy de baja prioridad.)
- WS6 cover ↔ gancho → Task 6. ✓
- WS7 loudness −14/−1.5 → Task 2. ✓
- WS8 duración 22–28s → Task 3. ✓

**Placeholder scan:** sin TBD/TODO; cada paso trae código real + comando + resultado esperado.

**Type/consistency:** `_still_scene_filter(...)->str` (Task 1); `_loudnorm()->str`, `self._lufs/self._tp` floats (Task 2); `scene_duration_from_target(int,int)->int` (Task 3); estilo `tiktok_kinetic` con flag `animate` consumido en `build_drawtext_filter` (Task 4) y usado por `generate_hook_words` (Task 5); `cover_text_for(script,item)->str` (Task 6); `violates_safe_zone(y,font_size,line_count,sz)->bool` (Task 7). Nombres consistentes entre tasks.

**Riesgos:**
- Task 1: `scenes[idx][2]` asume la tupla `(img_path, audio_path, dur)` de `_compose_from_images` — verificada contra `video_compositor.py:290`. El zoompan con `scale 2x` sube memoria/CPU por escena; aceptable (mismo costo que el fallback Ken Burns ya en uso).
- Task 2: hay >1 sitio que instancia `VideoCompositor` (Phase B, regen) — pasar los targets en todos. El test usa `__new__` para evitar el `_check_ffmpeg`.
- Task 5: `generate_hook_words` cambia el comportamiento de la escena 1; las escenas medias siguen con `generate_on_screen_text_overlay`.

---

## Execution Handoff

Plan completo y guardado en `docs/superpowers/plans/2026-06-02-house-style-engine-1b-render-config.md`. Con Plan 1A, cubre todo el Sub-proyecto 1 (Motor de Estilo). Dos opciones de ejecución:

1. **Subagent-Driven (recomendado)** — subagente fresco por task, review entre tasks.
2. **Inline** — executing-plans, por lotes con checkpoints.

Orden sugerido de ejecución global: **Plan 1A (Tasks 1→6) primero** (desbloquea el flujo de texto), luego **Plan 1B (Tasks 1→7)**.
