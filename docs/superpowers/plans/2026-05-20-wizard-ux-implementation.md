# Wizard UX — job_detail Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the flat job_detail page with a 4-phase wizard (stepper sticky) that guides users from generation to publish, fixing 404 links and technical jargon along the way.

**Architecture:** Add two pure Python helpers (`get_wizard_phase`, `human_status_label`) to `server.py`, pass `wizard_phase` and `human_status` to the template, then restructure `job_detail.html` into 4 conditional phase blocks behind a sticky stepper. CSS changes are additive — existing classes remain, new wizard/stepper classes are added.

**Tech Stack:** FastAPI, Jinja2, vanilla CSS (no JS framework — stepper is server-rendered)

---

## File Map

| File | Role |
|---|---|
| `webapp/server.py` | Add `get_wizard_phase(job)` + `human_status_label(status)` helpers; pass to template; guard overlay/music links |
| `webapp/templates/job_detail.html` | Add sticky stepper; wrap sections in `{% if wizard_phase == N %}` blocks; fix technical labels |
| `webapp/static/app.css` | Add stepper styles, wizard phase panels, blocked-scene banner, recommendations list |
| `tests/test_wizard_helpers.py` | Unit tests for both helpers (new file) |

---

## Task 1: Server helpers + template context

**Files:**
- Modify: `webapp/server.py` (lines 926–1033, the `job_detail` function and its surrounding module scope)
- Create: `tests/test_wizard_helpers.py`

### Step 1.1 — Write failing tests for `get_wizard_phase`

- [ ] Create `tests/test_wizard_helpers.py`:

```python
"""Tests for wizard UX helpers in webapp.server."""
import pytest


def _make_job(status, scenes=None, all_approved=False, has_video=True):
    """Build a minimal job dict for testing."""
    s = scenes or {}
    if scenes is None and all_approved:
        # auto-build a simple approved scene
        s = {
            "escena_1": {
                "approved": True,
                "status": "done",
                "video_url": "http://example.com/v.mp4",
                "clip_path": "/tmp/clip.mp4",
            }
        }
    return {"status": status, "scenes": s}


# Import lazily so the test can be collected even before server.py is modified
def _import():
    from webapp.server import get_wizard_phase, human_status_label
    return get_wizard_phase, human_status_label


def test_phase1_queued():
    get_wizard_phase, _ = _import()
    job = _make_job("queued")
    assert get_wizard_phase(job) == 1


def test_phase1_video_generating():
    get_wizard_phase, _ = _import()
    job = _make_job("video_generating")
    assert get_wizard_phase(job) == 1


def test_phase4_done():
    get_wizard_phase, _ = _import()
    job = _make_job("done")
    assert get_wizard_phase(job) == 4


def test_phase2_needs_review_unapproved():
    get_wizard_phase, _ = _import()
    job = _make_job("needs_review", scenes={
        "escena_1": {"approved": False, "status": "done", "video_url": "x", "clip_path": "y"},
    })
    assert get_wizard_phase(job) == 2


def test_phase3_all_approved_no_blocked():
    get_wizard_phase, _ = _import()
    job = _make_job("needs_review", scenes={
        "escena_1": {"approved": True, "status": "done", "video_url": "x", "clip_path": "y"},
        "escena_2": {"approved": True, "status": "done", "video_url": "x", "clip_path": "y"},
    })
    assert get_wizard_phase(job) == 3


def test_phase2_has_blocked_scene():
    get_wizard_phase, _ = _import()
    # approved=True but no video_url and no clip_path → blocked
    job = _make_job("needs_review", scenes={
        "escena_1": {"approved": True, "status": "done", "video_url": None, "clip_path": None},
    })
    assert get_wizard_phase(job) == 2


def test_phase2_failed_scene():
    get_wizard_phase, _ = _import()
    job = _make_job("needs_attention", scenes={
        "escena_1": {"approved": False, "status": "failed"},
    })
    assert get_wizard_phase(job) == 2


def test_phase2_no_scenes_needs_review():
    get_wizard_phase, _ = _import()
    job = _make_job("needs_review", scenes={})
    assert get_wizard_phase(job) == 2


# --- human_status_label ---

def test_human_status_needs_review():
    _, human_status_label = _import()
    assert human_status_label("needs_review") == "Revisión pendiente"


def test_human_status_video_generating():
    _, human_status_label = _import()
    assert human_status_label("video_generating") == "Generando…"


def test_human_status_done():
    _, human_status_label = _import()
    assert human_status_label("done") == "Listo"


def test_human_status_failed():
    _, human_status_label = _import()
    assert human_status_label("failed") == "Falló · requiere atención"


def test_human_status_queued():
    _, human_status_label = _import()
    assert human_status_label("queued") == "En cola"


def test_human_status_unknown_passthrough():
    _, human_status_label = _import()
    assert human_status_label("some_weird_status") == "some_weird_status"
```

- [ ] **Step 1.2: Run tests — verify they fail**

```bash
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_wizard_helpers.py -v 2>&1 | head -40
```

Expected: `ImportError` or `AttributeError` — `get_wizard_phase` does not exist yet.

- [ ] **Step 1.3: Add helpers to `webapp/server.py`**

Find the line after all imports and before `logging.basicConfig(...)` — around line 74. Insert the two helpers **after** all the `from … import …` lines and before `logging.basicConfig`. (They are module-level functions, not async.)

Locate the line `logging.basicConfig(` and insert ABOVE it:

```python
# ── Wizard UX helpers ──────────────────────────────────────────────────────

def get_wizard_phase(job: dict) -> int:
    """Return the active wizard phase (1-4) for the given job dict.

    Phase 1 — Generating  (queued / video_generating)
    Phase 2 — Reviewing   (needs_review / needs_attention with unapproved scenes)
    Phase 3 — Exporting   (all scenes approved, no blocked, not yet done)
    Phase 4 — Done        (status == done)
    """
    status = job.get("status", "")
    scenes = job.get("scenes") or {}

    if status in ("queued", "video_generating"):
        return 1

    if status == "done":
        return 4

    if scenes:
        has_blocked = any(
            s.get("status") == "failed"
            or (
                s.get("status") == "done"
                and not s.get("video_url")
                and not s.get("clip_path")
            )
            for s in scenes.values()
        )
        all_approved = all(s.get("approved") for s in scenes.values())
        if all_approved and not has_blocked:
            return 3
        return 2

    return 2  # default: reviewing


_HUMAN_STATUS: dict[str, str] = {
    "queued": "En cola",
    "video_generating": "Generando…",
    "needs_review": "Revisión pendiente",
    "needs_attention": "Atención requerida",
    "done": "Listo",
    "failed": "Falló · requiere atención",
    "running": "Ejecutando…",
}


def human_status_label(status: str) -> str:
    """Return a human-readable label for a job/scene status string."""
    return _HUMAN_STATUS.get(status, status)
```

- [ ] **Step 1.4: Pass `wizard_phase` and `human_status` to template**

In the `job_detail` function, find the `return templates.TemplateResponse(...)` call (line ~1017). Add two keys to the dict:

```python
        "wizard_phase": get_wizard_phase({"status": status, "scenes": scenes_raw}),
        "human_status": human_status_label(status),
```

The full return block should look like:

```python
    return templates.TemplateResponse("job_detail.html", {
        "request": request,
        "job": {"id": job_id, **job},
        "steps": steps,
        "narrative_mode": narrative_mode,
        "scene_count": scene_count,
        "video_model_label": video_model_labels.get(video_model, video_model),
        "lipsync": lipsync,
        "node_colors": node_colors,
        "scenes": scenes_list,
        "events": events,
        "quality": quality,
        "artifacts": artifacts,
        "audio_mix": audio_mix,
        "checklist": checklist,
        "applied_preset": applied_preset.to_dict() if applied_preset else None,
        "wizard_phase": get_wizard_phase({"status": status, "scenes": scenes_raw}),
        "human_status": human_status_label(status),
    })
```

- [ ] **Step 1.5: Run tests — verify they pass**

```bash
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_wizard_helpers.py -v
```

Expected output:
```
PASSED tests/test_wizard_helpers.py::test_phase1_queued
PASSED tests/test_wizard_helpers.py::test_phase1_video_generating
PASSED tests/test_wizard_helpers.py::test_phase4_done
PASSED tests/test_wizard_helpers.py::test_phase2_needs_review_unapproved
PASSED tests/test_wizard_helpers.py::test_phase3_all_approved_no_blocked
PASSED tests/test_wizard_helpers.py::test_phase2_has_blocked_scene
PASSED tests/test_wizard_helpers.py::test_phase2_failed_scene
PASSED tests/test_wizard_helpers.py::test_phase2_no_scenes_needs_review
PASSED tests/test_wizard_helpers.py::test_human_status_needs_review
PASSED tests/test_wizard_helpers.py::test_human_status_video_generating
PASSED tests/test_wizard_helpers.py::test_human_status_done
PASSED tests/test_wizard_helpers.py::test_human_status_failed
PASSED tests/test_wizard_helpers.py::test_human_status_queued
PASSED tests/test_wizard_helpers.py::test_human_status_unknown_passthrough
14 passed
```

- [ ] **Step 1.6: Run existing tests to verify nothing broke**

```bash
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/ -q --ignore=tests/test_wizard_helpers.py 2>&1 | tail -5
```

Expected: same pass count as before (389 tests).

- [ ] **Step 1.7: Commit**

```bash
git add webapp/server.py tests/test_wizard_helpers.py
git commit -m "feat(wizard): añade get_wizard_phase + human_status_label + contexto al template"
```

---

## Task 2: CSS — stepper and wizard phase panels

**Files:**
- Modify: `webapp/templates/job_detail.html` (the `<style>` block at the bottom, lines 386–505)

The existing `<style>` block lives inside `job_detail.html`. We append new rules there rather than touching `app.css` — this keeps wizard styles scoped to the detail page and avoids a large diff in the shared stylesheet.

- [ ] **Step 2.1: Append wizard CSS to the `<style>` block in `job_detail.html`**

Find the closing `</style>` tag (line 505) and insert the following before it:

```css
/* ═══════════════════════════════════════════════════════
   WIZARD STEPPER (sticky)
   ═══════════════════════════════════════════════════════ */
.wz-stepper {
  position: sticky;
  top: 0;
  z-index: 100;
  background: var(--surface, #fff);
  border-bottom: 1px solid var(--border);
  padding: 10px 0 8px;
  margin-bottom: 18px;
  display: flex;
  align-items: center;
  gap: 0;
  overflow-x: auto;
}
.wz-step {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 12px;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-3);
}
.wz-step-num {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--surface-2, #f0ede4);
  color: var(--ink-3);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
}
.wz-step.wz-active .wz-step-num {
  background: var(--primary, #235B4E);
  color: #fff;
}
.wz-step.wz-active {
  color: var(--primary, #235B4E);
  border-bottom: 2px solid var(--primary, #235B4E);
  padding-bottom: 6px;
}
.wz-step.wz-done {
  opacity: 0.55;
}
.wz-step.wz-done .wz-step-num {
  background: #d1fae5;
  color: #065f46;
}
.wz-step.wz-done .wz-step-label {
  text-decoration: line-through;
}
.wz-sep {
  color: var(--ink-3);
  font-size: 14px;
  flex-shrink: 0;
  padding: 0 2px;
}

/* ═══════════════════════════════════════════════════════
   WIZARD PHASE PANELS
   ═══════════════════════════════════════════════════════ */
.wz-phase-panel {
  background: var(--surface, #fff);
  border-radius: var(--r-card);
  border: 1px solid var(--border);
  padding: 20px 22px;
  margin-bottom: 16px;
}
.wz-phase-panel h2 {
  font-size: 17px;
  font-weight: 700;
  color: var(--ink-1, #1a1a1a);
  margin: 0 0 6px;
}
.wz-phase-hint {
  font-size: 13px;
  color: var(--ink-3);
  margin: 0 0 16px;
  line-height: 1.5;
}

/* Sub-steps progress bar (Phase 1) */
.wz-substeps {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 14px;
}
.wz-substep {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ink-3);
  padding: 6px 12px;
  border-radius: 20px;
  background: var(--surface-2, #f0ede4);
}
.wz-substep.wz-sub-done {
  background: #d1fae5;
  color: #065f46;
}
.wz-substep.wz-sub-active {
  background: #dbeafe;
  color: #1e40af;
}
.wz-substep-icon { font-size: 14px; }

/* Blocked scene banner (Phase 2) */
.wz-blocked-banner {
  background: #fdf0ed;
  border: 1.5px solid var(--bad, #B7472F);
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 16px;
}
.wz-blocked-banner h3 {
  margin: 0 0 6px;
  font-size: 15px;
  color: var(--bad, #B7472F);
}
.wz-blocked-banner p {
  margin: 0 0 8px;
  font-size: 13px;
  color: var(--ink-2);
}
.wz-recs {
  margin: 0;
  padding-left: 20px;
  font-size: 13px;
  color: var(--ink-2);
}
.wz-recs li { margin-bottom: 3px; }
.wz-recs li:first-child { color: #065f46; font-weight: 600; }

/* Scene cards — Phase 2 wizard variant */
.wz-scene-blocked {
  border: 1.5px solid var(--bad, #B7472F) !important;
  background: #fdf0ed !important;
}
.wz-blocked-badge {
  background: var(--bad, #B7472F);
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  border-radius: 4px;
  padding: 2px 7px;
}
.wz-no-video {
  width: 100%;
  height: 80px;
  background: #f0ede4;
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: var(--ink-3);
  font-weight: 600;
  letter-spacing: 0.05em;
  margin-bottom: 8px;
}

/* Phase 2 footer */
.wz-phase2-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-top: 14px;
  border-top: 1px solid var(--border);
  margin-top: 14px;
  flex-wrap: wrap;
  gap: 10px;
}
.wz-approved-count {
  font-size: 13px;
  color: var(--ink-3);
}
.btn-export {
  background: var(--primary, #235B4E);
  color: #fff;
  padding: 9px 20px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 700;
  border: none;
  cursor: pointer;
  text-decoration: none;
  display: inline-block;
  opacity: 1;
}
.btn-export:disabled,
.btn-export[aria-disabled="true"] {
  opacity: 0.4;
  cursor: not-allowed;
  pointer-events: none;
}

/* Phase 3 — export checkboxes */
.wz-export-opts {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 14px 0;
}
.wz-export-opt {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 14px;
  color: var(--ink-2);
}
.wz-export-opt input[type="checkbox"] {
  width: 16px;
  height: 16px;
}

/* Phase 4 — done card */
.wz-done-card {
  background: #1a3d35;
  color: #e6f4ea;
  border-radius: 12px;
  padding: 22px 24px;
  display: flex;
  gap: 20px;
  align-items: flex-start;
  flex-wrap: wrap;
}
.wz-done-thumb {
  width: 90px;
  border-radius: 8px;
  flex-shrink: 0;
}
.wz-done-meta {
  flex: 1;
  min-width: 180px;
}
.wz-done-meta h3 {
  margin: 0 0 8px;
  font-size: 17px;
  font-weight: 700;
  color: #fff;
}
.wz-done-meta p {
  margin: 0 0 4px;
  font-size: 13px;
  color: #a7c9b4;
}
.wz-done-links {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 12px;
}
.wz-done-links a {
  background: rgba(255,255,255,0.12);
  color: #e6f4ea;
  padding: 6px 14px;
  border-radius: 6px;
  font-size: 13px;
  font-weight: 600;
  text-decoration: none;
}
.wz-done-links a:hover { background: rgba(255,255,255,0.22); }
.wz-done-secondary {
  margin-top: 14px;
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}
```

- [ ] **Step 2.2: Verify the server still starts (import check)**

```bash
cd /Users/jr/projects/NewsViral/.claude/worktrees/inspiring-zhukovsky-241c1d && \
/Users/jr/projects/NewsViral/.venv/bin/python -c "from webapp.server import app; print('OK')"
```

Expected: `OK`

- [ ] **Step 2.3: Commit CSS additions**

```bash
git add webapp/templates/job_detail.html
git commit -m "style(wizard): añade CSS para stepper, phase panels, blocked-scene banner"
```

---

## Task 3: Sticky stepper and Phase 1 (Generating)

**Files:**
- Modify: `webapp/templates/job_detail.html`

We'll restructure the template section by section. In this task: add the stepper at the top and build Phase 1.

- [ ] **Step 3.1: Replace the existing `<div class="job-detail">` header block**

Find these lines (lines 5–20 in current template):

```html
<div class="job-detail">
  <a href="/queue" class="back-link">← Cola</a>
  <h1>{{ job.title }}</h1>
  <p class="meta">
    {{ job.source }}
    · <span class="badge {{ job.status }}">{{ job.status }}</span>
    {% if job.options %}
    · {{ (job.options.narrative_mode or "anchor_camera").replace("_"," ") }}
    · {{ job.options.scene_count or 3 }} escenas
    · {{ job.options.video_model or "seedance-1-pro" }}
    {% endif %}
  </p>
  {% if job.error %}
  <div class="error-box">⚠️ {{ job.error }}</div>
  {% endif %}
</div>
```

Replace with:

```html
<div class="job-detail">
  <a href="/queue" class="back-link">← Cola</a>
  <h1>{{ job.title }}</h1>
  <p class="meta">
    {{ job.source }}
    · <span class="badge {{ job.status }}">{{ human_status }}</span>
    {% if job.options %}
    · {{ (job.options.narrative_mode or "anchor_camera").replace("_"," ") }}
    · {{ job.options.scene_count or 3 }} escenas
    · {{ job.options.video_model or "seedance-1-pro" }}
    {% endif %}
  </p>
  {% if job.error %}
  <div class="error-box">⚠️ {{ job.error }}</div>
  {% endif %}
</div>

<!-- ══════════ Wizard stepper ══════════ -->
<div class="wz-stepper">
  <div class="wz-step {% if wizard_phase == 1 %}wz-active{% elif wizard_phase > 1 %}wz-done{% endif %}">
    <span class="wz-step-num">{% if wizard_phase > 1 %}✓{% else %}1{% endif %}</span>
    <span class="wz-step-label">Generando ⚙️</span>
  </div>
  <span class="wz-sep">›</span>
  <div class="wz-step {% if wizard_phase == 2 %}wz-active{% elif wizard_phase > 2 %}wz-done{% endif %}">
    <span class="wz-step-num">{% if wizard_phase > 2 %}✓{% else %}2{% endif %}</span>
    <span class="wz-step-label">Revisando escenas 🎬</span>
  </div>
  <span class="wz-sep">›</span>
  <div class="wz-step {% if wizard_phase == 3 %}wz-active{% elif wizard_phase > 3 %}wz-done{% endif %}">
    <span class="wz-step-num">{% if wizard_phase > 3 %}✓{% else %}3{% endif %}</span>
    <span class="wz-step-label">Exportando 📤</span>
  </div>
  <span class="wz-sep">›</span>
  <div class="wz-step {% if wizard_phase == 4 %}wz-active{% endif %}">
    <span class="wz-step-num">4</span>
    <span class="wz-step-label">Listo ✅</span>
  </div>
</div>

<!-- ══════════ Phase 1: Generating ══════════ -->
{% if wizard_phase == 1 %}
<div class="wz-phase-panel">
  <h2>⚙️ Generando contenido — no se requiere acción</h2>
  <p class="wz-phase-hint">Esto tarda ~3–5 min. La página se actualiza automáticamente. Puedes navegar a otra parte y volver.</p>

  {# Sub-steps derived from the steps list already computed in server.py #}
  <div class="wz-substeps">
    {% set script_step = steps[1] %}
    {% set flux_step   = steps[2] %}
    {% set video_step  = steps[3] %}
    {% set tts_step    = steps[4] %}

    <div class="wz-substep {% if script_step.status == 'done' %}wz-sub-done{% elif script_step.status == 'running' %}wz-sub-active{% endif %}">
      <span class="wz-substep-icon">{% if script_step.status == 'done' %}✓{% elif script_step.status == 'running' %}↻{% else %}○{% endif %}</span>
      Guion
    </div>
    <div class="wz-substep {% if flux_step.status == 'done' %}wz-sub-done{% elif flux_step.status == 'running' %}wz-sub-active{% endif %}">
      <span class="wz-substep-icon">{% if flux_step.status == 'done' %}✓{% elif flux_step.status == 'running' %}↻{% else %}○{% endif %}</span>
      Imágenes
    </div>
    <div class="wz-substep {% if video_step.status == 'done' %}wz-sub-done{% elif video_step.status == 'running' %}wz-sub-active{% endif %}">
      <span class="wz-substep-icon">{% if video_step.status == 'done' %}✓{% elif video_step.status == 'running' %}↻{% else %}○{% endif %}</span>
      Video
    </div>
    <div class="wz-substep {% if tts_step.status == 'done' %}wz-sub-done{% elif tts_step.status == 'running' %}wz-sub-active{% endif %}">
      <span class="wz-substep-icon">{% if tts_step.status == 'done' %}✓{% elif tts_step.status == 'running' %}↻{% else %}○{% endif %}</span>
      Audio
    </div>
  </div>

  {# Pipeline graph and steps table — collapsed by default during generation #}
  <details style="margin-top: 16px;">
    <summary style="font-size: 13px; color: var(--ink-3); cursor: pointer;">Ver detalles técnicos del pipeline</summary>
```

Then immediately after this opening `<details>`, move (cut-paste) the two existing sections that follow — `<section class="pipeline-section">` for the Mermaid graph and `<section class="pipeline-section">` for the Pasos table — so they live inside the `<details>`. Close with:

```html
  </details>
</div><!-- end phase 1 -->
{% endif %}
```

- [ ] **Step 3.2: Verify template renders (import check + Jinja parse check)**

```bash
cd /Users/jr/projects/NewsViral/.claude/worktrees/inspiring-zhukovsky-241c1d && \
/Users/jr/projects/NewsViral/.venv/bin/python -c "
from jinja2 import Environment, FileSystemLoader
env = Environment(loader=FileSystemLoader('webapp/templates'))
tmpl = env.get_template('job_detail.html')
print('Template parsed OK')
"
```

Expected: `Template parsed OK`

- [ ] **Step 3.3: Commit Phase 1**

```bash
git add webapp/templates/job_detail.html
git commit -m "feat(wizard): stepper sticky + fase 1 Generando con sub-pasos"
```

---

## Task 4: Phase 2 — Reviewing scenes

**Files:**
- Modify: `webapp/templates/job_detail.html`

Replace the existing `{% if scenes %}` section with a Phase-2-gated block that adds human names, blocked banners, and the approve-count footer.

- [ ] **Step 4.1: Define the scene-name and error-message macros at top of the `{% block content %}`**

Insert right after `{% block content %}` (before `<div class="job-detail">`):

```jinja2
{# ─── Wizard helpers ─── #}
{% set SCENE_NAMES = {
  0: "Apertura",
  1: "Apertura",
  2: "Evento",
  3: "Cierre",
  4: "Cierre",
  5: "Cierre",
} %}
{% set TYPE_LABELS = {
  "anchor_camera": "Ancla",
  "event": "B-Roll",
  "voiceover": "Voz en off",
  "hybrid_storytelling": "Híbrido",
} %}
{% macro scene_human_name(s) %}Escena {{ s.scene_index + 1 if s.scene_index is defined else loop.index }} · {{ SCENE_NAMES.get(s.scene_index or 0, "Escena") }}{% endmacro %}
{% macro scene_type_label(s) %}{{ TYPE_LABELS.get(s.scene_type, s.scene_type or "Evento") }}{% endmacro %}
{% macro is_scene_blocked(s) %}{{ s.status == "failed" or (s.status == "done" and not s.video_url and not s.clip_path) }}{% endmacro %}
```

Note: Jinja2 macros return strings. Use `{% if is_scene_blocked(s) | trim == "True" %}` to check. In practice, it's simpler to inline the condition rather than call the macro — see usage below.

- [ ] **Step 4.2: Replace the `{% if scenes %}` block with Phase 2 panel**

Find the block (lines 113–197):

```html
{% if scenes %}
<section class="pipeline-section">
  <h2>Escenas</h2>
  ...
</section>
{% endif %}
```

Replace it entirely with:

```html
<!-- ══════════ Phase 2: Reviewing scenes ══════════ -->
{% if wizard_phase == 2 and scenes %}
<div class="wz-phase-panel">
  <h2>🎬 Revisa cada escena — aprueba las que quieres conservar</h2>
  <p class="wz-phase-hint">Aprueba cada escena antes de exportar. Si hay errores, regenera o cambia el estilo.</p>

  {# Blocked scene banner — shown if any scene is blocked #}
  {% set blocked_scenes = scenes | selectattr("status", "equalto", "failed") | list %}
  {% set no_video_scenes = scenes | selectattr("status", "equalto", "done") | rejectattr("clip_path") | rejectattr("video_url") | list %}
  {% set all_blocked = blocked_scenes + no_video_scenes %}
  {% if all_blocked %}
  <div class="wz-blocked-banner">
    <h3>🛑 Pipeline detenido · {{ all_blocked | length }} escena(s) requieren tu atención</h3>
    {% set bs = all_blocked[0] %}
    {% set err = bs.error or "" %}
    {% if "rejected" in err or "prediction failed" in err.lower() %}
    <p>Seedance rechazó la solicitud de video.</p>
    <ol class="wz-recs">
      <li>Regenerar con imagen diferente (prompt más neutro)</li>
      <li>Cambiar estilo visual e intentar de nuevo</li>
      <li>Editar el prompt manualmente desde "Ver detalle"</li>
    </ol>
    {% elif "expired" in err or "404" in err %}
    <p>La imagen generada expiró antes de que Seedance la descargara.</p>
    <ol class="wz-recs">
      <li>Regenerar — se creará nueva imagen y nuevo video automáticamente</li>
      <li>Editar el prompt y regenerar</li>
    </ol>
    {% elif "FLUX" in err or "flux" in err %}
    <p>No se pudo generar la imagen para esta escena.</p>
    <ol class="wz-recs">
      <li>Cambiar estilo visual o editar el prompt manualmente</li>
      <li>Regenerar con el mismo prompt</li>
    </ol>
    {% elif "MiniMax" in err or "TTS" in err or "tts" in err %}
    <p>No se generó el audio para esta escena.</p>
    <ol class="wz-recs">
      <li>Regenerar solo el audio desde "Ver detalle"</li>
      <li>Regenerar la escena completa</li>
    </ol>
    {% else %}
    <p>Error en la generación{% if err %}: {{ err[:100] }}{% endif %}</p>
    <ol class="wz-recs">
      <li>Regenerar la escena completa</li>
      <li>Ver detalle para más información</li>
    </ol>
    {% endif %}
  </div>
  {% endif %}

  {# Scene cards #}
  <div class="scenes-cards">
    {% for s in scenes %}
    {% set _is_blocked = s.status == "failed" or (s.status == "done" and not s.clip_path and not s.video_url) %}
    <div class="scene-card
      {% if _is_blocked %}wz-scene-blocked sc-failed
      {% elif s.status == 'done' %}sc-done
      {% elif s.status == 'needs_regen' %}sc-needs-regen
      {% elif s.locked %}sc-locked
      {% endif %}">

      <div class="sc-header">
        {# Human name: "Escena 1 · Apertura" instead of "escena_1" #}
        {% set _scene_idx = s.scene_index if s.scene_index is defined else loop.index0 %}
        {% set _scene_human_names = ["Apertura", "Evento", "Cierre", "Cierre", "Cierre", "Cierre", "Cierre", "Cierre"] %}
        <span class="sc-id">Escena {{ _scene_idx + 1 }} · {{ _scene_human_names[_scene_idx] if _scene_idx < _scene_human_names|length else "Escena" }}</span>

        {# Type badge: "Ancla" instead of "anchor_camera" #}
        {% set _type_map = {"anchor_camera": "Ancla", "event": "B-Roll", "voiceover": "Voz en off"} %}
        <span class="sc-type">{{ _type_map.get(s.scene_type, s.scene_type or "Evento") }}</span>

        {% if _is_blocked %}
        <span class="wz-blocked-badge">🛑 Bloqueada · acción requerida</span>
        {% else %}
        <span class="badge {{ s.status }}">
          {% if s.status == "done" %}Listo{% elif s.status == "needs_regen" %}⚡ Cambios sin regenerar{% else %}{{ s.status }}{% endif %}
        </span>
        {% endif %}
        {% if s.locked %}<span class="sc-pill sc-locked-icon" title="Escena bloqueada contra regeneración accidental">🔒</span>{% endif %}
        {% if s.approved %}<span class="sc-pill sc-approved-icon" title="Escena aprobada para export">✓</span>{% endif %}
        {% if s.quality_score is defined and s.quality_score is not none %}
        <span class="sc-score {% if s.quality_score >= 70 %}sc-score-good{% elif s.quality_score >= 40 %}sc-score-mid{% else %}sc-score-bad{% endif %}">
          {{ "%.0f"|format(s.quality_score) }}
        </span>
        {% endif %}
        <span class="sc-version" style="margin-left:auto">v{{ s.version }}</span>
      </div>

      {# No-video placeholder for blocked scenes #}
      {% if _is_blocked %}
      <div class="wz-no-video">SIN VIDEO</div>
      {% endif %}

      {# Script preview — first 100 chars #}
      {% if s.narration_text or s.script_segment %}
      {% set _preview = (s.narration_text or s.script_segment or "")[:100] %}
      <div class="sc-prompt">{{ _preview }}{% if (s.narration_text or s.script_segment or "")|length > 100 %}…{% endif %}</div>
      {% elif s.visual_prompt %}
      <div class="sc-prompt">{{ (s.visual_prompt or "")[:120] }}{% if (s.visual_prompt or "")|length > 120 %}…{% endif %}</div>
      {% endif %}

      <div class="sc-meta">
        {{ s.duration_secs_configured }}s
        {% if s.video_model %} · {{ s.video_model }}{% endif %}
        {% if s.duration_secs_actual %} · real {{ "%.1f"|format(s.duration_secs_actual) }}s{% endif %}
      </div>

      {% if s.error %}
      <div class="sc-error">⚠️ {{ s.error[:120] }}</div>
      {% endif %}

      <div class="sc-actions">
        <a href="/job/{{ job.id }}/scene/{{ s.scene_id }}" class="btn-sm btn-view">▶ Ver detalle</a>

        {% if not s.locked %}
        <form method="post" action="/job/{{ job.id }}/scene/{{ s.scene_id }}/regenerate" style="display:inline">
          <button type="submit" class="btn-sm btn-regen"
                  onclick="return confirm('¿Regenerar esta escena?')">↺ Regenerar</button>
        </form>
        {% endif %}

        {# Approve: only if scene has video/audio and is not blocked #}
        {% if not s.approved and not _is_blocked and (s.clip_path or s.video_url) %}
        <form method="post" action="/job/{{ job.id }}/scene/{{ s.scene_id }}/approve" style="display:inline">
          <button type="submit" class="btn-sm btn-approve"
                  title="Marca esta escena como lista para el export final.">✓ Aprobar</button>
        </form>
        {% endif %}

        {% if s.locked %}
        <form method="post" action="/job/{{ job.id }}/scene/{{ s.scene_id }}/unlock" style="display:inline">
          <button type="submit" class="btn-sm btn-lock">🔓 Unlock</button>
        </form>
        {% else %}
        <form method="post" action="/job/{{ job.id }}/scene/{{ s.scene_id }}/lock" style="display:inline">
          <button type="submit" class="btn-sm btn-lock"
                  title="Evita regeneración accidental. Útil cuando ya aprobaste esta escena.">🔒 Lock</button>
        </form>
        {% endif %}
      </div>

    </div>
    {% endfor %}
  </div>

  {# Footer: approved count + export button (disabled unless all approved) #}
  {% set approved_count = scenes | selectattr("approved") | list | length %}
  {% set total_count = scenes | length %}
  {% set has_blocked_any = scenes | selectattr("status","equalto","failed") | list | length > 0 %}
  <div class="wz-phase2-footer">
    <span class="wz-approved-count">{{ approved_count }} de {{ total_count }} escenas aprobadas</span>
    {% if approved_count == total_count and not has_blocked_any %}
    <form method="post" action="/job/{{ job.id }}/recompose">
      <button type="submit" class="btn-export">🎬 Exportar video →</button>
    </form>
    {% else %}
    <button class="btn-export" aria-disabled="true" disabled
            title="Aprueba todas las escenas sin errores para habilitar el export">
      🎬 Exportar video → ({{ total_count - approved_count }} pendientes)
    </button>
    {% endif %}
  </div>
</div><!-- end phase 2 -->

{# Outside phase 2: still show scenes section for phases 3/4 (collapsed) #}
{% elif scenes and wizard_phase in (3, 4) %}
<details class="pipeline-section">
  <summary style="cursor:pointer; font-size:14px; font-weight:600; color:var(--ink-3)">Ver escenas ({{ scenes|length }})</summary>
  <div class="scenes-cards" style="margin-top:12px">
    {% for s in scenes %}
    <div class="scene-card {% if s.status == 'done' %}sc-done{% elif s.status == 'failed' %}sc-failed{% endif %}">
      <div class="sc-header">
        {% set _scene_idx = s.scene_index if s.scene_index is defined else loop.index0 %}
        {% set _scene_human_names = ["Apertura", "Evento", "Cierre", "Cierre", "Cierre", "Cierre"] %}
        <span class="sc-id">Escena {{ _scene_idx + 1 }} · {{ _scene_human_names[_scene_idx] if _scene_idx < _scene_human_names|length else "Escena" }}</span>
        {% if s.approved %}<span class="sc-pill sc-approved-icon">✓</span>{% endif %}
        <span class="sc-version" style="margin-left:auto">v{{ s.version }}</span>
      </div>
    </div>
    {% endfor %}
  </div>
</details>
{% endif %}
```

- [ ] **Step 4.3: Verify Jinja template parses**

```bash
cd /Users/jr/projects/NewsViral/.claude/worktrees/inspiring-zhukovsky-241c1d && \
/Users/jr/projects/NewsViral/.venv/bin/python -c "
from jinja2 import Environment, FileSystemLoader
env = Environment(loader=FileSystemLoader('webapp/templates'))
tmpl = env.get_template('job_detail.html')
print('Template parsed OK')
"
```

Expected: `Template parsed OK`

- [ ] **Step 4.4: Commit Phase 2**

```bash
git add webapp/templates/job_detail.html
git commit -m "feat(wizard): fase 2 Revisando escenas con banner bloqueadas + footer export"
```

---

## Task 5: Phase 3 — Exporting and Phase 4 — Done

**Files:**
- Modify: `webapp/templates/job_detail.html`

- [ ] **Step 5.1: Replace the `{% if job.status == "done" %}` video preview block with phase-3 and phase-4 panels**

Find this block (lines 64–74):

```html
{% if job.status == "done" %}
<section class="pipeline-section">
  <div class="video-preview-row">
    {% if job.cover_path %}
    <img class="video-cover" src="/cover/{{ job.id }}" alt="Portada TikTok">
    {% endif %}
    <video controls playsinline preload="metadata" src="/video/{{ job.id }}"></video>
  </div>
  <p class="download"><a href="/video/{{ job.id }}" download>Descargar mp4</a></p>
</section>
{% endif %}
```

Replace with:

```html
<!-- ══════════ Phase 3: Exporting ══════════ -->
{% if wizard_phase == 3 %}
<div class="wz-phase-panel">
  <h2>📤 Exportar video final — todas las escenas aprobadas</h2>
  <p class="wz-phase-hint">Elige qué versiones generar y presiona "Generar exports". ~1–2 min · FFmpeg local.</p>

  <form method="post" action="/job/{{ job.id }}/recompose">
    <div class="wz-export-opts">
      <label class="wz-export-opt">
        <input type="checkbox" checked disabled> Video principal (siempre incluido)
      </label>
      {% if job.overlays %}
      <label class="wz-export-opt">
        <input type="checkbox" name="include_overlays" value="1" checked> Overlays / subtítulos
      </label>
      {% endif %}
      <label class="wz-export-opt">
        <input type="checkbox" name="include_music" value="1"> Versión con música
      </label>
      {% if job.cover_path or (job.options and job.options.generate_cover) %}
      <label class="wz-export-opt">
        <input type="checkbox" name="include_cover" value="1" checked> Portada TikTok 9:16
      </label>
      {% endif %}
    </div>
    <button type="submit" class="btn-export"
            onclick="return confirm('¿Generar el video final con las opciones seleccionadas?')">
      🎬 Generar exports
    </button>
  </form>
</div>
{% endif %}

<!-- ══════════ Phase 4: Done ══════════ -->
{% if wizard_phase == 4 %}
<div class="wz-phase-panel">
  <h2>✅ Listo para publicar</h2>
  <p class="wz-phase-hint">Tu video está listo. Descárgalo o previsualízalo antes de publicar.</p>

  <div class="wz-done-card">
    {% if job.cover_path %}
    <img class="wz-done-thumb" src="/cover/{{ job.id }}" alt="Portada TikTok">
    {% endif %}
    <div class="wz-done-meta">
      <h3>{{ job.title }}</h3>
      <p>{{ job.options.narrative_mode.replace("_"," ") if job.options and job.options.narrative_mode else "anchor_camera" }}
         · {{ job.options.scene_count if job.options else 3 }} escenas
         · {{ "9:16" if (job.options and job.options.vertical) else "16:9" }}</p>
      {% if job.options and job.options.visual_style %}
      <p>Estilo: {{ job.options.visual_style }}</p>
      {% endif %}
      <div class="wz-done-links">
        <a href="/video/{{ job.id }}" download>⬇ Descargar MP4</a>
        {% if job.cover_path %}
        <a href="/cover/{{ job.id }}" download>⬇ Portada TikTok</a>
        {% endif %}
        <a href="/video/{{ job.id }}" target="_blank">▶ Previsualizar</a>
        {# Overlay video — only if file confirmed to exist #}
        {% if job.overlays_video_path %}
        <a href="/video/{{ job.id }}?overlay=1" download>🎨 Con subtítulos</a>
        {% endif %}
        {# Music video — only if file path is set #}
        {% if job.music_video_path %}
        <a href="{{ job.music_video_path }}" download>🎵 Con música</a>
        {% endif %}
      </div>
    </div>
  </div>

  <div class="wz-done-secondary">
    <form method="post" action="/job/{{ job.id }}/recompose">
      <button type="submit" class="btn btn-secondary"
              onclick="return confirm('¿Recomponer desde cero?')">↺ Regenerar todo desde cero</button>
    </form>
    <a href="/queue" class="btn btn-secondary">← Volver a la Cola</a>
  </div>
</div>
{% endif %}
```

- [ ] **Step 5.2: Fix the job-actions section to use human status**

Find line ~77:

```html
{% if job.status in ("done", "needs_review", "failed") %}
<section class="pipeline-section job-actions-section">
  <h2>Acciones del job</h2>
```

This section is still useful but now secondary for phases 3/4. Guard it to only show in phases 2+ (not 1, not if done since phase 4 has its own):

```html
{% if wizard_phase in (2, 3) %}
<section class="pipeline-section job-actions-section">
  <h2>Acciones del job</h2>
```

Also update the closing `{% endif %}` to match (it was already there at line 111).

- [ ] **Step 5.3: Fix overlay/music links in existing overlays section to guard against 404**

Find the overlays download link (line ~210):

```html
    {% if job.overlays_video_path %}
    <span class="btn-label">✓ Con overlays: <a href="/video/{{ job.id }}?overlay=1" class="btn-sm btn-view" download>Descargar</a></span>
    {% endif %}
```

This is already guarded. No change needed for overlays.

Find the music video link in the Audio Mix section (line ~281):

```html
    {% if job.music_video_path %}
    <div class="amix-row">
      <span class="amix-label">Video con música</span>
      <span class="amix-val"><a href="{{ job.music_video_path }}" class="btn-sm btn-view" download>Descargar</a></span>
    </div>
    {% endif %}
```

This is also already guarded. No change needed.

- [ ] **Step 5.4: Update Render Overlays button description**

Find (line ~207):

```html
    <form method="post" action="/job/{{ job.id }}/overlays/render" style="display:inline">
      <button type="submit" class="btn-sm btn-approve">🎨 Renderizar en video</button>
    </form>
```

Replace with:

```html
    <form method="post" action="/job/{{ job.id }}/overlays/render" style="display:inline">
      <button type="submit" class="btn-sm btn-approve"
              title="Genera una versión del MP4 con texto visible quemado en el video">
        🎨 Quemar subtítulos en el video
      </button>
    </form>
```

- [ ] **Step 5.5: Verify template parses**

```bash
cd /Users/jr/projects/NewsViral/.claude/worktrees/inspiring-zhukovsky-241c1d && \
/Users/jr/projects/NewsViral/.venv/bin/python -c "
from jinja2 import Environment, FileSystemLoader
env = Environment(loader=FileSystemLoader('webapp/templates'))
tmpl = env.get_template('job_detail.html')
print('Template parsed OK')
"
```

Expected: `Template parsed OK`

- [ ] **Step 5.6: Run all tests**

```bash
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/ -q 2>&1 | tail -8
```

Expected: all tests pass (389 + 14 new = 403 passing).

- [ ] **Step 5.7: Commit Phases 3 and 4**

```bash
git add webapp/templates/job_detail.html
git commit -m "feat(wizard): fases 3 (exportar) y 4 (listo para publicar) + fix links overlay/música"
```

---

## Task 6: Bug-fixes and polish

**Files:**
- Modify: `webapp/templates/job_detail.html`

These are the Approach A surface bug-fixes from the spec.

- [ ] **Step 6.1: Remove raw `needs_review_reason` banner — replace with human text**

Find (lines ~326–330):

```html
{% if job.status == "needs_review" and job.needs_review_reason %}
<div class="needs-review-banner">
  <strong>Requiere revisión manual</strong> — {{ job.needs_review_reason }}
</div>
{% endif %}
```

Replace with (this shows only if phase == 2 where needs_review_reason is relevant):

```html
{% if wizard_phase == 2 and job.needs_review_reason %}
<div class="needs-review-banner">
  <strong>Revisión pendiente</strong> — {{ job.needs_review_reason }}
</div>
{% endif %}
```

- [ ] **Step 6.2: Verify all tests still pass**

```bash
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/ -q 2>&1 | tail -5
```

Expected: same count as Task 5.6.

- [ ] **Step 6.3: Commit polish**

```bash
git add webapp/templates/job_detail.html
git commit -m "fix(wizard): banner needs_review usa texto humano + limpieza de labels técnicos"
```

---

## Task 7: Integration smoke test

This task has no code changes. It verifies the entire flow renders without error using a mock job dict.

- [ ] **Step 7.1: Write integration render test**

Add to `tests/test_wizard_helpers.py`:

```python
# ── Integration: template renders without error ──────────────────────────

def test_template_renders_phase1():
    """Phase 1: queued job — template must render without UndefinedError."""
    from jinja2 import Environment, FileSystemLoader
    import os
    templates_dir = os.path.join(os.path.dirname(__file__), "..", "webapp", "templates")
    env = Environment(loader=FileSystemLoader(templates_dir))
    tmpl = env.get_template("job_detail.html")

    from webapp.server import get_wizard_phase, human_status_label
    job = {"id": "abc123", "title": "Test noticia", "status": "queued",
           "source": "test", "scenes": {}, "options": {}, "error": None,
           "cover_path": None, "overlays": None, "overlays_video_path": None,
           "music_video_path": None, "needs_review_reason": None,
           "audio_mix_report": None, "quality": {}, "run_artifacts": {},
           "final_video_version": 1, "publication_checklist": None}
    ctx = {
        "request": {"url": {"path": "/job/abc123"}},
        "job": job,
        "steps": [{"label": l, "status": "queued", "detail": ""} for l in
                  ["Noticia", "Script", "FLUX", "Video", "TTS", "Lipsync", "Compositor", "Portada", "Audio QA", "Export"]],
        "narrative_mode": "anchor_camera",
        "scene_count": 3,
        "video_model_label": "Seedance 2.0 Pro",
        "lipsync": False,
        "node_colors": [],
        "scenes": [],
        "events": [],
        "quality": {},
        "artifacts": {},
        "audio_mix": {},
        "checklist": None,
        "applied_preset": None,
        "wizard_phase": get_wizard_phase(job),
        "human_status": human_status_label(job["status"]),
    }
    html = tmpl.render(**ctx)
    assert "Generando contenido" in html
    assert "Revisión pendiente" not in html


def test_template_renders_phase4():
    """Phase 4: done job — wz-done-card must be present."""
    from jinja2 import Environment, FileSystemLoader
    import os
    templates_dir = os.path.join(os.path.dirname(__file__), "..", "webapp", "templates")
    env = Environment(loader=FileSystemLoader(templates_dir))
    tmpl = env.get_template("job_detail.html")

    from webapp.server import get_wizard_phase, human_status_label
    job = {"id": "xyz999", "title": "Noticia lista", "status": "done",
           "source": "test", "scenes": {}, "options": {"narrative_mode": "anchor_camera", "scene_count": 3},
           "error": None, "cover_path": None, "overlays": None,
           "overlays_video_path": None, "music_video_path": None,
           "needs_review_reason": None, "audio_mix_report": None, "quality": {},
           "run_artifacts": {}, "final_video_version": 1, "publication_checklist": None}
    ctx = {
        "request": {"url": {"path": "/job/xyz999"}},
        "job": job,
        "steps": [{"label": l, "status": "done", "detail": ""} for l in
                  ["Noticia", "Script", "FLUX", "Video", "TTS", "Lipsync", "Compositor", "Portada", "Audio QA", "Export"]],
        "narrative_mode": "anchor_camera",
        "scene_count": 3,
        "video_model_label": "Seedance 2.0 Pro",
        "lipsync": False,
        "node_colors": [],
        "scenes": [],
        "events": [],
        "quality": {},
        "artifacts": {},
        "audio_mix": {},
        "checklist": None,
        "applied_preset": None,
        "wizard_phase": get_wizard_phase(job),
        "human_status": human_status_label(job["status"]),
    }
    html = tmpl.render(**ctx)
    assert "wz-done-card" in html
    assert "Listo para publicar" in html
```

- [ ] **Step 7.2: Run integration tests**

```bash
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_wizard_helpers.py -v 2>&1 | tail -20
```

Expected: all 16 tests pass.

- [ ] **Step 7.3: Run full test suite**

```bash
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/ -q 2>&1 | tail -5
```

Expected: ≥403 passing, 0 failed.

- [ ] **Step 7.4: Final commit**

```bash
git add tests/test_wizard_helpers.py
git commit -m "test(wizard): integration smoke tests para render de fases 1 y 4"
```

---

## Summary

| Task | File(s) | Steps | Verifiable after? |
|---|---|---|---|
| 1 | `server.py`, `tests/test_wizard_helpers.py` | 7 | Yes — pytest passes |
| 2 | `job_detail.html` (CSS block) | 3 | Yes — import check |
| 3 | `job_detail.html` | 3 | Yes — Jinja parse check |
| 4 | `job_detail.html` | 4 | Yes — Jinja parse check |
| 5 | `job_detail.html` | 7 | Yes — full pytest |
| 6 | `job_detail.html` | 3 | Yes — full pytest |
| 7 | `tests/test_wizard_helpers.py` | 4 | Yes — 16 tests green |

**Total commits:** 7  
**Total new tests:** 16 (14 unit + 2 integration)  
**Existing tests:** unchanged (389 must stay green)

### Spec coverage check

| Spec requirement | Task |
|---|---|
| Stepper sticky 4 fases | Task 3 |
| Phase 1 sub-steps + hint | Task 3 |
| Phase 2 scene cards con nombres humanos | Task 4 |
| Blocked scene banner con mensajes de error específicos | Task 4 |
| Export button disabled hasta all approved | Task 4 |
| Phase 3 export checkboxes | Task 5 |
| Phase 4 done card con links | Task 5 |
| `human_status_label` / no jargon en UI | Task 1 + Task 4 |
| Links overlay/música guarded (no 404) | Task 5 |
| `get_wizard_phase` logic | Task 1 |
| Tooltip en Lock + Approve | Task 4 |
| `needs_regen` → "⚡ Cambios sin regenerar" | Task 4 |
| Render Overlays description | Task 5 |
| `escena_1` → "Escena 1 · Apertura" | Task 4 |
| `anchor_camera` → "Ancla" | Task 4 |
| Pipeline graph/Pasos → colapsados en fase 1 | Task 3 |
| Tests for `get_wizard_phase` (5+ states) | Task 1 |
| Tests for `human_status_label` | Task 1 |
