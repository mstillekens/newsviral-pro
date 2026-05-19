# Visual Selection Stage — Informe Final
**Proyecto:** NewsViral PRO · Voz del Pueblo  
**Entregado:** 2026-05-19  
**Rama base:** `main` (worktree `inspiring-zhukovsky-241c1d`)  
**Tests:** 532 ✅ (462 previos + 70 nuevos — sin regresiones)

---

## Resumen ejecutivo

Se implementó la **Etapa de Selección Visual** completa (Phases 4–7), insertando un paso manual de revisión y aprobación entre la generación de imágenes FLUX y el gasto en Seedance. El operador ahora controla qué imagen entra al video antes de que el pipeline consuma el presupuesto de animación.

---

## Arquitectura implementada

```
/decide  →  run_pipeline_phase_a()
               ├─ ScriptWriter (Claude Haiku)
               ├─ FLUX × N escenas (paralelo)
               │    └─ assess_image() por candidato
               └─ state.json → status = awaiting_visual_approval
                                   ↓
                          /job/{id}/visuals  (operador revisa)
                               ↓ aprobar/rechazar/regen/subir
                          POST /api/job/{id}/video/generate
                               ↓ video_gate.can_generate_video()
                          run_pipeline_phase_b()
                               ├─ Seedance (usa image_path local)
                               ├─ MiniMax TTS
                               └─ VideoCompositor → MP4 final
```

---

## Fases entregadas

### Fase 4 — Validadores de imagen y video gate
| Archivo | Descripción |
|---------|-------------|
| `webapp/validators/image_quality.py` | `assess_image()` — blur (FIND_EDGES), resolución, oscuridad, tamaño, placeholder, artefactos de texto |
| `webapp/validators/video_gate.py` | `can_generate_video()` — 4 capas de validación: job state, escenas, candidatos, calidad + presupuesto |
| `tests/test_image_quality.py` | 22 tests |
| `tests/test_video_gate.py` | 35 tests |
| `docs/validators.md` | Blocker matrix, umbrales, fórmulas de costo |

### Fase 5 — Backend y pipeline split
| Archivo | Cambios principales |
|---------|---------------------|
| `scene_model.py` | `ImageCandidate` dataclass; 4 nuevos campos en `SceneState` con defaults; `VISUAL_APPROVAL_STATUSES` |
| `replicate_orchestrator.py` | `generate_scene_candidates()` — genera N variantes FLUX y las evalúa; `_animate_single()` soporta `Path` local para Seedance |
| `webapp/server.py` | `run_pipeline_phase_a()`, `run_pipeline_phase_b()`; 9 nuevos endpoints REST; Pydantic request models |
| `docs/visuals-runbook.md` | Runbook operativo completo |

**Endpoints nuevos:**
| Método | Ruta | Descripción |
|--------|------|-------------|
| `GET` | `/job/{id}/visuals` | Página HTML de selección visual |
| `GET` | `/api/job/{id}/visuals` | JSON: estado del job + candidatos por escena |
| `GET` | `/job/{id}/image/{filename}` | Servir imagen local (job-scoped, anti-traversal) |
| `POST` | `/api/job/{id}/scene/{sid}/image/generate` | Regen 1–4 variantes FLUX |
| `POST` | `/api/job/{id}/scene/{sid}/image/upload` | Subir imagen propia |
| `POST` | `/api/job/{id}/scene/{sid}/image/approve` | Aprobar candidato |
| `POST` | `/api/job/{id}/scene/{sid}/image/reject` | Rechazar candidato (con motivo) |
| `PATCH` | `/api/job/{id}/scene/{sid}/prompt` | Editar prompt visual (invalida aprobación) |
| `POST` | `/api/job/{id}/video/generate` | Lanzar Fase B (Seedance) tras aprobación |

### Fase 6 — UI de selección visual
| Archivo | Líneas | Descripción |
|---------|--------|-------------|
| `webapp/templates/visual_selection.html` | 1208 | Jinja2 + CSS + vanilla JS |

**Funcionalidades UI:**
- Grid de candidatos `auto-fill minmax(200px,1fr)` con aspect-ratio 9:16
- Badges de calidad (ok / warn / bad) y fuente (flux / og:image / uploaded)
- Modal de confirmación de derechos para imágenes `og:image`
- Modal de rechazo con textarea de motivo
- Editor inline de prompt por escena (collapsible `<details>`)
- Panel de regeneración: slider 1–4 variantes + prompt override
- Upload drag-and-drop via `<input type=file>`
- Botón "Generar Video" deshabilitado hasta N/N escenas aprobadas
- Progreso en tiempo real: polling 4s sobre `/api/job/{id}/visuals`
- Manejo de errores 422 con lista de blockers + botón `budget_override`
- Toast notifications auto-dismiss 4s

### Fase 7 — Tests E2E e informe
| Archivo | Tests | Descripción |
|---------|-------|-------------|
| `tests/test_visual_selection_endpoints.py` | 70 | Cobertura completa de los 9 endpoints |

---

## Cobertura de tests por endpoint

| Endpoint | Tests | Casos cubiertos |
|----------|-------|-----------------|
| `GET /visuals` (HTML) | 5 | 200, title en body, 404, auth sin creds, auth con creds |
| `GET /api/visuals` | 5 | schema, pending count, all_approved flag, skipped no cuenta, 404 |
| `GET /image/{filename}` | 5 | bytes, 404 missing, path traversal `..`, backslash, PNG content-type |
| `POST image/generate` | 5 | 202 accepted, 404 job, 404 scene, override_prompt, variants default |
| `POST image/upload` | 6 | JPEG válido, persistido en state, MIME inválido, oversized, 404 job, 404 scene |
| `POST image/approve` | 8 | aprobación, persistida, deselect anterior, 404 candidato, 422 rechazado, 422 sin archivo, 422 quality fail, all_approved actualizado |
| `POST image/reject` | 7 | 200, motivo persistido, candidato no borrado, deselect+status, motivo default, 404 job, 404 scene |
| `PATCH prompt` | 6 | actualiza prompt, actualiza negative, invalida approved→needs_regen, pending queda pending, 404 job, 404 scene |
| `POST video/generate` | 8 | 422 no aprobado, blockers schema, 202 aprobado, phase_b lanzado, status video_generating, budget_override, 404, 422 ya procesando |
| Workflow E2E | 3 | aprobar todo → generar video, rechazar+aprobar otro, editar prompt invalida |
| Auth enforcement | 12 | 6 endpoints × (sin creds + creds incorrectas) |

---

## Invariantes de diseño

| Invariante | Implementación |
|------------|----------------|
| **Candidatos nunca se borran** | Rechazo marca `rejected=True`, no elimina de la lista |
| **og:image nunca auto-aprobada** | `source="news_og"` + rights_warning; require click explícito en UI |
| **Zero-migration** | 4 campos nuevos en `SceneState` tienen `field(default_factory=...)` |
| **Job-scoped storage** | `replicate_outputs/{job_id}/` — sin colisiones entre jobs |
| **Seedance usa path local** | `_animate_single()` detecta `Path.is_file()` → Replicate SDK auto-sube |
| **Anti-path-traversal** | `/job/{id}/image/{filename}` rechaza `/`, `\`, `..` en filename |
| **Budget warnings no bloquean** | `budget_cap_exceeded` es `severity="warning"`, bypassable con `budget_override=True` |

---

## Fixes detectados durante implementación

| Bug | Fix |
|-----|-----|
| Template `job.title` pero state tiene `news_title` | `server.py`: normaliza `title` en contexto Jinja2 |
| Template `scene.visual_prompt[:100]` falla si campo ausente | Template: `{% set vp = scene.visual_prompt or "" %}` |

---

## Estado final del repo

```
git log --oneline -7
[VISUALS-FASE-7] tests E2E + VISUALS-REPORT.md  ← este commit
[VISUALS-FASE-6] página de selección visual
[VISUALS-FASE-5] backend, pipeline split, 9 endpoints
[VISUALS-FASE-4] validadores imagen y video gate
...
```

**Tests totales:** 532 ✅ (sin failures, sin regresiones)

---

## Cómo usar en producción

```bash
# 1. Generar (solo Phase A — script + FLUX)
curl -X POST http://localhost:8000/decide \
  -u voz:${WEBAPP_PASSWORD} \
  -d '{"url": "https://news.example.com/...", "action": "accept"}'

# 2. Revisar imágenes
open http://localhost:8000/job/{JOB_ID}/visuals

# 3. Aprobar desde CLI (alternativa)
curl -X POST http://localhost:8000/api/job/{JOB_ID}/scene/escena_1/image/approve \
  -H "Content-Type: application/json" \
  -u voz:${WEBAPP_PASSWORD} \
  -d '{"candidate_id": "escena_1_img_0_1747612345678"}'

# 4. Lanzar video cuando todo aprobado (Phase B — Seedance)
curl -X POST http://localhost:8000/api/job/{JOB_ID}/video/generate \
  -H "Content-Type: application/json" \
  -u voz:${WEBAPP_PASSWORD} \
  -d '{}'
```

Ver `docs/visuals-runbook.md` para el manual operativo completo.
