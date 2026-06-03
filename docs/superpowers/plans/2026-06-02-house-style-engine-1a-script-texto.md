# House Style Engine — Plan 1A: Script & Texto

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hacer que cada escena produzca un `on_screen_text` (escena 1 = el gancho) que **fluya** guion→escena→captions, con ganchos por tipo de noticia y lenguaje condicionado a credibilidad.

**Architecture:** Extender los prompts Python existentes (decisión aprobada) para emitir `on_screen_text`; conectar el campo a través de `build_scenes_from_script` y `_normalize_scenes` (hoy desconectados); añadir `HOOK_TEMPLATES` + clasificación de noticia + gating de credibilidad en `ScriptWriter.write()`. Sin nuevos servicios; solo `script_writer.py`, `scene_model.py`, y un pass-through en `webapp/server.py`.

**Tech Stack:** Python 3, `anthropic` SDK (mockeado en tests), pytest. Venv: `/Users/jr/projects/NewsViral/.venv/bin/python`.

**Refinamiento vs spec:** se unifica a un solo campo `on_screen_text` (no se añade un `hook` separado); el `on_screen_text` de la escena 1 ES el gancho textual y lo reusa el cover (Plan 1B, WS6).

---

## File Structure

- **Modify** `scene_model.py:263-276` — `build_scenes_from_script` mapea `on_screen_text` → `SceneState.on_screen_text`.
- **Modify** `script_writer.py` — llamar `_normalize_scenes` en `write()`; `_build_scene_template` emite `on_screen_text`; 3 system templates ganan la regla `on_screen_text` + beats; nuevos `HOOK_TEMPLATES` + `classify_news_type()`; param `credibility` en `write()`.
- **Modify** `webapp/server.py:371` — pasar `credibility` (de `item_dict`) a `writer.write`.
- **Test** `tests/test_scene_model.py` (existe) — mapeo de `on_screen_text`.
- **Test** `tests/test_script_writer_modes.py` (existe) — normalización, hooks, gating.

Ejecutar tests con: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest <archivo> -v`

---

## Task 1: `build_scenes_from_script` mapea `on_screen_text` (WS2)

**Files:**
- Modify: `scene_model.py:263-276`
- Test: `tests/test_scene_model.py`

- [ ] **Step 1: Write the failing test**

Añadir a `tests/test_scene_model.py`:
```python
def test_build_scenes_maps_on_screen_text():
    from scene_model import build_scenes_from_script
    scenes = {
        "escena_1": {
            "imagen_prompt": "x", "motion_prompt": "y",
            "audio_script": "z", "emotion": "neutral",
            "on_screen_text": "PLAYA CERRADA EN TULUM",
        }
    }
    states = build_scenes_from_script(scenes, narrative_mode="voiceover_only")
    assert states[0].on_screen_text == "PLAYA CERRADA EN TULUM"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_scene_model.py::test_build_scenes_maps_on_screen_text -v`
Expected: FAIL — `assert '' == 'PLAYA CERRADA EN TULUM'` (campo no mapeado, queda "").

- [ ] **Step 3: Write minimal implementation**

En `scene_model.py`, dentro del constructor `SceneState(...)` en `build_scenes_from_script` (tras la línea `voiceover_text=scene_data.get("audio_script", ""),` ~:273) añadir:
```python
            on_screen_text=scene_data.get("on_screen_text", ""),
```

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_scene_model.py::test_build_scenes_maps_on_screen_text -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scene_model.py tests/test_scene_model.py
git commit -m "fix(scenes): mapear on_screen_text del guion a SceneState

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 2: `write()` llama `_normalize_scenes` (WS2)

`_normalize_scenes` está definido pero nunca se llama → las escenas vivas no tienen `on_screen_text` ni defaults coercionados.

**Files:**
- Modify: `script_writer.py:423-449` (cuerpo de `write()` tras el `json.loads`)
- Test: `tests/test_script_writer_modes.py`

- [ ] **Step 1: Write the failing test**

Añadir a `tests/test_script_writer_modes.py`:
```python
def test_write_normalizes_scenes_adds_on_screen_text():
    # Claude devuelve solo 4 claves, sin on_screen_text
    scenes = _build_scenes(3)
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3, narrative_mode="anchor_camera")
    with patch.object(sw.client.messages, "create", return_value=_mock_claude_response(scenes)):
        script = sw.write(_make_item())
    assert "on_screen_text" in script.scenes["escena_1"]
    assert isinstance(script.scenes["escena_1"]["duration_seconds"], int)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py::test_write_normalizes_scenes_adds_on_screen_text -v`
Expected: FAIL — `KeyError: 'on_screen_text'` (las escenas vivas son el raw `json.loads`).

- [ ] **Step 3: Write minimal implementation**

En `script_writer.py`, dentro de `write()`, justo después del bloque `try: scenes = json.loads(text) ... raise` (tras la línea `raise` ~:427) y antes del conteo `actual = ...` (~:430), añadir:
```python
        _normalize_scenes(scenes)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py -v`
Expected: PASS (todos, incluido el nuevo).

- [ ] **Step 5: Commit**

```bash
git add script_writer.py tests/test_script_writer_modes.py
git commit -m "fix(script): llamar _normalize_scenes en write() para defaults de escena

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 3: `_build_scene_template` emite `on_screen_text` (WS1)

**Files:**
- Modify: `script_writer.py:206-213` (el f-string de cada escena)
- Test: `tests/test_script_writer_modes.py`

- [ ] **Step 1: Write the failing test**

```python
def test_scene_template_includes_on_screen_text():
    from script_writer import _build_scene_template
    tpl = _build_scene_template(3, "anchor_camera")
    assert "on_screen_text" in tpl
    # Escena 1 debe pedir el gancho on-screen
    assert tpl.count("on_screen_text") == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py::test_scene_template_includes_on_screen_text -v`
Expected: FAIL — `assert 'on_screen_text' in tpl` (hoy emite solo 4 claves).

- [ ] **Step 3: Write minimal implementation**

En `_build_scene_template`, reemplazar el bloque `scenes.append(...)` (`script_writer.py:206-213`) por:
```python
        if i == 1:
            ost_hint = "<Spanish; GANCHO on-screen, MAYÚSCULAS, ≤7 palabras, con cifra/lugar/pregunta>"
        else:
            ost_hint = "<Spanish; texto on-screen, ≤7 palabras, refuerza la escena, o vacío>"
        scenes.append(
            f'  "escena_{i}": {{\n'
            f'    "imagen_prompt": "{img_hint}",\n'
            f'    "motion_prompt": "<English; motion description; ends with style suffix>",\n'
            f'    "audio_script": "{audio_hint}",\n'
            f'    "on_screen_text": "{ost_hint}",\n'
            f'    "emotion": "<auto/neutral/happy/sad/angry/fearful/disgusted/surprised/calm/fluent>"\n'
            f'  }}'
        )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add script_writer.py tests/test_script_writer_modes.py
git commit -m "feat(script): pedir on_screen_text por escena (escena 1 = gancho)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 4: Regla `on_screen_text` + beats en los 3 system templates (WS1)

**Files:**
- Modify: `script_writer.py:63-67, :98-102, :133-137` (bloques `CAMPOS POR ESCENA` de cada template)
- Test: `tests/test_script_writer_modes.py`

- [ ] **Step 1: Write the failing test**

```python
import script_writer as _sw

def test_system_templates_mention_on_screen_text():
    for tpl in (_sw._ANCHOR_CAMERA_SYSTEM, _sw._VOICEOVER_ONLY_SYSTEM, _sw._HYBRID_REPORTAGE_SYSTEM):
        assert "on_screen_text" in tpl
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py::test_system_templates_mention_on_screen_text -v`
Expected: FAIL.

- [ ] **Step 3: Write minimal implementation**

En cada uno de los 3 system templates, dentro del bloque `CAMPOS POR ESCENA`, añadir una línea para `on_screen_text` justo antes de la línea `- emotion:`. Por ejemplo en `_ANCHOR_CAMERA_SYSTEM` (tras la línea `- audio_script: ...` `:66`):
```
- on_screen_text: ESPAÑOL, MAYÚSCULAS, ≤7 palabras. Escena 1 = GANCHO con cifra/lugar/pregunta; demás escenas refuerzan o quedan vacías.
```
Repetir la misma línea en `_VOICEOVER_ONLY_SYSTEM` (tras `:101`) y `_HYBRID_REPORTAGE_SYSTEM` (tras `:136`).

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add script_writer.py tests/test_script_writer_modes.py
git commit -m "feat(script): instruir on_screen_text en los 3 templates narrativos

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 5: `HOOK_TEMPLATES` + `classify_news_type` + inyección (WS1)

**Files:**
- Modify: `script_writer.py` (nuevas constantes + función + placeholder `{hook_guidance}` en `write()`)
- Test: `tests/test_script_writer_modes.py`

- [ ] **Step 1: Write the failing test**

```python
def test_classify_news_type():
    from script_writer import classify_news_type
    from news_sources import NewsItem
    def it(title): return NewsItem(title=title, url="u", source="s", published_at="", snippet="", body="", region_hits=[])
    assert classify_news_type(it("Clausuran 37 hoteles en Cancún")) == "breaking"
    assert classify_news_type(it("¿Por qué subió el predial en Chetumal?")) == "explainer"
    assert classify_news_type(it("El peso cierra: esto te cuesta más")) == "economica"

def test_hook_guidance_in_system_prompt():
    scenes = _build_scenes(3)
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3, narrative_mode="anchor_camera")
    captured = {}
    def _capture(**kw):
        captured["system"] = kw.get("system", "")
        return _mock_claude_response(scenes)
    with patch.object(sw.client.messages, "create", side_effect=_capture):
        sw.write(_make_item(title="Clausuran 37 hoteles en Cancún"))
    assert "GANCHO SUGERIDO" in captured["system"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py::test_classify_news_type tests/test_script_writer_modes.py::test_hook_guidance_in_system_prompt -v`
Expected: FAIL — `ImportError: cannot import name 'classify_news_type'`.

- [ ] **Step 3: Write minimal implementation**

En `script_writer.py`, tras `USER_PROMPT_TEMPLATE` (~:168) añadir:
```python
HOOK_TEMPLATES = {
    "breaking":   "Esto está pasando AHORA en {lugar}.",
    "economica":  "Esto te va a costar más en {lugar}.",
    "explainer":  "¿Por qué {tema} en {lugar}? La respuesta no es la que crees.",
    "human":      "Vecinos de {lugar} están molestos. Esto pasó.",
}

def classify_news_type(item) -> str:
    """Heurística simple por título: breaking / economica / explainer / human."""
    t = (item.title or "").lower()
    if any(w in t for w in ("clausur", "detien", "captur", "accidente", "operativo", "ahora", "última")):
        return "breaking"
    if any(w in t for w in ("peso", "predial", "precio", "costo", "tarifa", "impuesto", "gasolina", "$")):
        return "economica"
    if t.startswith("¿") or any(w in t for w in ("por qué", "cómo", "qué significa", "explica")):
        return "explainer"
    return "human"
```
Luego, en `write()`, antes del `system_prompt = system_tpl.format(...)` (~:379), construir la guía:
```python
        _news_type = classify_news_type(item)
        _hook_tpl = HOOK_TEMPLATES.get(_news_type, HOOK_TEMPLATES["human"])
        hook_guidance = (
            f"GANCHO SUGERIDO (tipo={_news_type}): adapta esta plantilla al hecho real "
            f"para el audio_script y el on_screen_text de la escena 1 → «{_hook_tpl}». "
            f"Una sola idea, con cifra/lugar/pregunta. No rompas la promesa después."
        )
```
Y añadir `hook_guidance=hook_guidance,` a los kwargs del `.format(...)` (~:379-392), y el placeholder `{hook_guidance}` dentro del bloque ESTRUCTURA de los 3 templates (p. ej. en `_ANCHOR_CAMERA_SYSTEM` tras la línea de Escena 1 `:46`):
```
{hook_guidance}
```
(`str.format` ignora kwargs no usados, así que es seguro pasar `hook_guidance` aunque un template lo omita; pero añadirlo a los 3 mantiene consistencia.)

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add script_writer.py tests/test_script_writer_modes.py
git commit -m "feat(script): HOOK_TEMPLATES + clasificación de noticia inyectada al prompt

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 6: Gating de credibilidad en `write()` (WS1)

**Files:**
- Modify: `script_writer.py:333-392` (firma + placeholder `{credibility_rule}`)
- Modify: `webapp/server.py:371` (pass-through)
- Test: `tests/test_script_writer_modes.py`

- [ ] **Step 1: Write the failing test**

```python
def _capture_system(sw, scenes, **write_kwargs):
    cap = {}
    def _c(**kw):
        cap["system"] = kw.get("system", "")
        return _mock_claude_response(scenes)
    with patch.object(sw.client.messages, "create", side_effect=_c):
        sw.write(_make_item(), **write_kwargs)
    return cap["system"]

def test_low_credibility_forces_tentative_language():
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3)
    sys_low = _capture_system(sw, _build_scenes(3), credibility=0.3)
    assert "tentativo" in sys_low.lower() or "reportan que" in sys_low.lower()

def test_high_credibility_allows_absolute_language():
    sw = ScriptWriter(api_key=_DUMMY_KEY, scene_count=3)
    sys_high = _capture_system(sw, _build_scenes(3), credibility=0.9)
    assert "confirmado" in sys_high.lower()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py::test_low_credibility_forces_tentative_language tests/test_script_writer_modes.py::test_high_credibility_allows_absolute_language -v`
Expected: FAIL — `TypeError: write() got an unexpected keyword argument 'credibility'`.

- [ ] **Step 3: Write minimal implementation**

En `write()` (firma `:333-341`) añadir el parámetro keyword-only:
```python
        target_duration_s: Optional[int] = None,
        credibility: Optional[float] = None,
```
Antes del `.format(...)` (~:379) construir la regla:
```python
        if credibility is not None and credibility >= 0.7:
            credibility_rule = (
                "CREDIBILIDAD ALTA: puedes usar lenguaje absoluto verificado "
                "(\"CONFIRMADO\", \"CLAUSURA\") siempre que el hecho esté en la fuente."
            )
        else:
            credibility_rule = (
                "CREDIBILIDAD NO VERIFICADA: usa lenguaje tentativo (\"Reportan que…\", "
                "\"Versiones apuntan a…\"). PROHIBIDO afirmar como absoluto (\"CONFIRMADO\")."
            )
```
Añadir `credibility_rule=credibility_rule,` a los kwargs de `.format(...)`, y el placeholder `{credibility_rule}` en el bloque de REGLAS/PSICOLOGÍA de los 3 templates (p. ej. en `_ANCHOR_CAMERA_SYSTEM` tras la regla 5 `:55`):
```
{credibility_rule}
```

Luego en `webapp/server.py:371`, cambiar:
```python
            script = await asyncio.to_thread(writer.write, item, anchor)
```
por:
```python
            _cred = item_dict.get("_credibility")
            script = await asyncio.to_thread(
                lambda: writer.write(item, anchor, credibility=_cred)
            )
```
(Si el paso `/decide` aún no puebla `_credibility`, `None` → regla tentativa por defecto, que es el lado seguro. Poblarlo desde `EnrichedNews.credibility` es un follow-up de una línea en el dispatch.)

- [ ] **Step 4: Run test to verify it passes**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_script_writer_modes.py -v`
Expected: PASS.

- [ ] **Step 5: Run the full suite (no regressions)**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/ -q`
Expected: PASS (verde; baseline 72 tests + los nuevos).

- [ ] **Step 6: Commit**

```bash
git add script_writer.py webapp/server.py tests/test_script_writer_modes.py
git commit -m "feat(script): condicionar lenguaje absoluto a credibilidad del enrichment

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review

**Spec coverage (vs Sub-proyecto 1, WS1+WS2):**
- WS2 conectar flujo de texto → Tasks 1 (mapeo) + 2 (`_normalize_scenes`). ✓
- WS1 ganchos → Tasks 3 (campo) + 5 (HOOK_TEMPLATES + clasificación). ✓
- WS1 beats → Task 4 (instrucción de estructura en templates; la estructura 3-actos ya existe, se refuerza con on_screen_text por posición). ✓ (la beat-map completa gancho→payoff→kicker es prompt-guidance; el enforcement duro es Sub-proyecto 2).
- WS1 credibilidad → Task 6. ✓ (promesa-payoff check duro → Sub-proyecto 2; aquí se instruye al modelo a no romper la promesa).
- Fuera de 1A (van en 1B): captions kinéticos, Ken Burns, safe-zones, cover, loudness, duración.

**Placeholder scan:** sin TBD/TODO; todo paso trae código real y comando.

**Type/consistency:** campo único `on_screen_text` (str) usado consistente en Tasks 1–4; `classify_news_type(item)->str` y `HOOK_TEMPLATES: dict` consistentes en Task 5; `credibility: Optional[float]` en Task 6. `.format()` tolera kwargs extra (verificado contra `script_writer.py:379-392`).

**Riesgo:** añadir `{hook_guidance}`/`{credibility_rule}` a un template **sí** requiere que `.format()` reciba esos kwargs (los añadimos). Un template que NO contenga el placeholder simplemente ignora el kwarg — seguro.

---

## Execution Handoff

Plan completo y guardado en `docs/superpowers/plans/2026-06-02-house-style-engine-1a-script-texto.md`. Dos opciones de ejecución:

1. **Subagent-Driven (recomendado)** — despacho un subagente fresco por task, reviso entre tasks, iteración rápida.
2. **Inline** — ejecuto los tasks en esta sesión con executing-plans, por lotes con checkpoints.

(Plan 1B — Render & Config — se escribe después, leyendo `video_compositor.py`/`overlay_renderer.py`/etc.)
