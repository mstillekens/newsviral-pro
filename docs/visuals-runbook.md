# Visual Selection Stage — Runbook Operativo
**Fase 5 | 2026-05-19**

---

## Flujo de trabajo normal

### 1. El operador hace clic en "Generar" (dashboard)

El sistema lanza **Phase A**:

```
Script (Claude Haiku) → FLUX imágenes → assess_image() → state.json
                                                           ↓
                                               status = awaiting_visual_approval
```

El job queda en espera. El operador recibe una notificación visual en `/queue`.

---

### 2. Revisar imágenes: `/job/{job_id}/visuals`

Abre la página de selección visual. Por cada escena hay una o más tarjetas de candidatos.

**Acciones disponibles por candidato:**

| Acción | Efecto |
|--------|--------|
| ✅ Aprobar | `visual_approval_status = "approved"`, candidato marcado como seleccionado |
| ❌ Rechazar + motivo | `rejected = true`, candidato queda en el array (no se borra) |
| 🔄 Regenerar (1-4 variantes) | `POST /api/job/{job_id}/scene/{scene_id}/image/generate` |
| 📤 Subir imagen propia | `POST /api/job/{job_id}/scene/{scene_id}/image/upload` |
| ✏️ Editar prompt | `PATCH /api/job/{job_id}/scene/{scene_id}/prompt` (invalida aprobación anterior) |

**Imágenes og:image** (`source="news_og"`): se muestran con badge "Imagen externa ⚠️".
Para aprobarlas, el operador debe hacer clic en "Aceptar + asumo derechos". No se aprueban automáticamente.

---

### 3. Generar video: botón se desbloquea cuando todas las escenas están aprobadas

Hace `POST /api/job/{job_id}/video/generate` que ejecuta el **video gate**:

```
video_gate.can_generate_video(job) → (ok, blockers)
  ├─ ok=True  → lanza run_pipeline_phase_b() → Seedance + TTS + Compositor
  └─ ok=False → 422 con lista de blockers
```

**Phase B** usa los `image_path` locales (ya descargados en Phase A), no URLs CDN efímeras.

---

## Estados del job relacionados con Visual Selection

| Status | Descripción |
|--------|-------------|
| `image_generating` | Phase A generando imágenes con FLUX |
| `awaiting_visual_approval` | Imágenes listas — esperando acción del operador |
| `video_generating` | Phase B en progreso (Seedance + TTS) |
| `done` | Video final listo |
| `failed` | Error en cualquier fase — ver `job.error` |

---

## Almacenamiento de imágenes

```
replicate_outputs/
└── {job_id}/
    ├── escena_1_img_0_{ts}.jpg       ← generado por FLUX (text-to-image)
    ├── escena_1_img_1_{ts}.jpg       ← variante de regen
    ├── escena_2_img_0_{ts}.jpg
    ├── escena_2_og_{ts}.jpg          ← og:image del artículo (requiere aprobación)
    └── escena_3_uploaded_{ts}.jpg    ← subido por el operador
```

Servidos vía: `GET /job/{job_id}/image/{filename}`

---

## Video Gate — cuándo falla

El gate evalúa en orden:

1. **Job ya procesando** (`done`, `video_generating`, `composing`) → blocker `job_already_processing`
2. **Sin escenas** → blocker `no_scenes`
3. **Por escena:**
   - `visual_approval_status != "approved"` → `scene_not_approved`
   - No hay `selected_image_candidate_id` → `no_selected_candidate`
   - Candidato no encontrado en lista → `candidate_not_found`
   - Archivo no existe en disco → `image_file_missing`
   - Baja resolución, demasiado oscura, etc. → checkers de calidad
4. **Presupuesto** excedido → `budget_cap_exceeded` (sobreescribible con `budget_override=true`)

---

## Regenerar imagen de una escena (CLI)

```bash
curl -X POST http://localhost:8000/api/job/{JOB_ID}/scene/escena_2/image/generate \
  -H "Content-Type: application/json" \
  -u voz:${WEBAPP_PASSWORD} \
  -d '{"variants": 2, "override_prompt": "aerial view of Cancún port..."}'
```

---

## Aprobar manualmente (CLI)

```bash
# 1. Ver candidatos
curl http://localhost:8000/api/job/{JOB_ID}/visuals -u voz:${WEBAPP_PASSWORD}

# 2. Aprobar candidato
curl -X POST http://localhost:8000/api/job/{JOB_ID}/scene/escena_1/image/approve \
  -H "Content-Type: application/json" \
  -u voz:${WEBAPP_PASSWORD} \
  -d '{"candidate_id": "escena_1_img_0_1747612345678"}'

# 3. Lanzar video (cuando todo está aprobado)
curl -X POST http://localhost:8000/api/job/{JOB_ID}/video/generate \
  -H "Content-Type: application/json" \
  -u voz:${WEBAPP_PASSWORD} \
  -d '{}'
```

---

## Forzar presupuesto

```bash
curl -X POST http://localhost:8000/api/job/{JOB_ID}/video/generate \
  -H "Content-Type: application/json" \
  -u voz:${WEBAPP_PASSWORD} \
  -d '{"budget_override": true}'
```

---

## Fallback: job legacy (sin Visual Selection)

Los jobs creados antes de Phase 5 no tienen `image_candidates` ni `visual_approval_status`.
El video gate los detecta automáticamente: `quality_checks == {}` → pasa sin evaluación.
El pipeline monolítico original (`run_video_pipeline`) sigue disponible pero ya no se usa
desde `/decide` (reemplazado por `run_pipeline_phase_a`).
