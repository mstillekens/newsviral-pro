# Validators — Matriz de Blockers
**Fase 4 | 2026-05-19**

Documentación de los módulos de validación que protegen el gasto en Seedance 2.0.

---

## Módulos

| Módulo | Ubicación | Propósito |
|--------|-----------|-----------|
| `image_quality` | `webapp/validators/image_quality.py` | Evalúa calidad de una imagen individual |
| `video_gate` | `webapp/validators/video_gate.py` | Verifica que un job entero esté listo para Seedance |

---

## `image_quality.assess_image()` — Blockers y Warnings

### Constantes de umbral

| Constante | Valor | Descripción |
|-----------|-------|-------------|
| `IMAGE_MIN_RESOLUTION_PX` | 1024 | Lado corto mínimo en píxeles |
| `IMAGE_MIN_SIZE_KB` | 50.0 | Tamaño mínimo de archivo en KB |
| `BLUR_SCORE_BLOCK` | 100.0 | Variance de FIND_EDGES — por debajo = imagen sólida/en blanco |
| `BLUR_SCORE_WARN` | 300.0 | Por debajo = posiblemente borrosa pero no bloqueada |
| `DARKNESS_SCORE_BLOCK` | 30.0 | Luminancia media en escala de grises — por debajo = muy oscura |
| `ASPECT_RATIO_MAX_DEVIATION_PCT` | 20.0 | Desviación máxima del aspect ratio preferido antes de advertir |

### Matriz de checkers (en orden de evaluación)

| Check | Tipo | Condición de bloqueo | Código en `blockers` |
|-------|------|---------------------|----------------------|
| Archivo existe | Error | `os.path.isfile(path)` es False | `"Image file not found: ..."` |
| Resolución mínima | Error | `min(w, h) < IMAGE_MIN_RESOLUTION_PX` | `"Resolution too low: ..."` |
| Tamaño de archivo | Error | `file_size_kb < IMAGE_MIN_SIZE_KB` | `"File too small: ..."` |
| Imagen en blanco/sólida | Error | `blur_score < BLUR_SCORE_BLOCK` | `"Image appears blank or nearly solid ..."` |
| Oscuridad | Error | `darkness_score < DARKNESS_SCORE_BLOCK` | `"Image too dark: ..."` |
| Placeholder | Error | Nombre de archivo contiene centinela o hash conocido | `"Identified as placeholder ..."` |
| Magic bytes (solo `validate_upload`) | Error | Bytes iniciales no coinciden con JPEG/PNG/WEBP | `"Magic bytes mismatch ..."` |
| Blur posible (warning) | Warning | `BLUR_SCORE_BLOCK ≤ blur_score < BLUR_SCORE_WARN` | en `warnings` |
| Aspect ratio (warning) | Warning | Desviación del aspect ratio preferido > `ASPECT_RATIO_MAX_DEVIATION_PCT` | en `warnings` |
| Logo parásito (warning) | Warning | Archivo pequeño + regiones de color uniforme | en `warnings` |
| Texto incrustado | Info | `pytesseract` detecta texto (opcional) | `has_text_artifacts=True` |

### Lógica de blur score (Pillow-only)

```
imagen
  → recorte central (50% de cada lado)
  → escala de grises
  → filtro FIND_EDGES de Pillow
  → varianza de píxeles resultantes  →  blur_score
```

Valores de referencia calibrados:

| Tipo de imagen | blur_score típico |
|---------------|------------------|
| Color sólido puro | ~0–30 |
| Imagen casi negra | ~0–5 |
| Foto real borrosa | ~30–150 |
| Foto real nítida (FLUX) | ~300–2000+ |

### Lógica de centinelas de placeholder

Rutas bloqueadas automáticamente si el nombre de archivo contiene (case-insensitive):
`test_`, `sample_`, `fixture_`, `_mock`, `_placeholder`

Adicionalmente, se compara el hash SHA-256 de los primeros 4 KB contra
`assets/placeholders/known_hashes.txt` (si existe).

### Campo `quality_score` (0.0–1.0)

Suma ponderada de 6 checks:

| Check | Peso |
|-------|------|
| Resolución | 0.30 |
| Blur | 0.25 |
| Oscuridad | 0.15 |
| Tamaño de archivo | 0.15 |
| Aspect ratio | 0.10 |
| No placeholder | 0.05 |

---

## `video_gate.can_generate_video()` — Blockers

### Constantes

| Constante | Valor | Descripción |
|-----------|-------|-------------|
| `JOB_BUDGET_CAP_USD` | 20.0 | Límite de gasto por job (sobreescribible en `options.budget_cap_usd`) |
| `SEEDANCE_COST_PER_SECOND` | 0.08 | Costo conservador de Seedance por segundo de video |
| `DEFAULT_SCENE_DURATION_SECS` | 8 | Duración de escena por defecto si no se especifica |
| `HIGH_COST_WARNING_USD` | 10.0 | Advertencia (no bloqueo) si costo estimado supera este valor |

### Orden de verificación y códigos de blocker

| Paso | Código | Severidad | Condición de bloqueo |
|------|--------|-----------|---------------------|
| 1. Estado del job | `job_already_processing` | error | `status` ∈ {`done`, `video_generating`, `composing`} |
| 2. Escenas existen | `no_scenes` | error | `job["scenes"]` está vacío o es None |
| 3a. Estado visual por escena | `scene_not_approved` | error | `visual_approval_status != "approved"` |
| 3b. Candidato seleccionado | `no_selected_candidate` | error | `selected_image_candidate_id` es None o vacío |
| 3c. Candidato en lista | `candidate_not_found` | error | ID seleccionado no existe en `image_candidates` |
| 3d. Archivo en disco | `image_file_missing` | error | `os.path.isfile(image_path)` es False |
| 3e. Resolución | `low_resolution` | error | `min(res_w, res_h) < IMAGE_MIN_RESOLUTION_PX` |
| 3e. Tamaño de archivo | `file_too_small` | error | `file_size_kb < IMAGE_MIN_SIZE_KB` |
| 3e. Placeholder | `placeholder_image` | error | `quality_checks["is_placeholder"] == True` |
| 3e. Texto incrustado | `text_artifacts` | error | `quality_checks["has_text_artifacts"] == True` |
| 3e. Oscuridad | `image_too_dark` | error | `darkness_score < DARKNESS_SCORE_BLOCK` |
| 3e. Imagen sólida | `image_blank_or_solid` | error | `blur_score < BLUR_SCORE_BLOCK` |
| 3e. Logo parásito | `parasite_logo_warning` | **warning** | `quality_checks["has_parasite_logos"] == True` |
| 4. Presupuesto | `budget_cap_exceeded` | error | `total_estimado > budget_cap_usd` y `budget_override=False` |
| 5. Costo alto | `high_cost_warning` | **warning** | `video_cost > HIGH_COST_WARNING_USD` (no bloquea) |

### Escenas ignoradas (no evaluadas)

Las escenas con `status ∈ {"skipped", "locked"}` se omiten completamente.  
Las escenas con `quality_checks == {}` se aprueban sin chequeo de calidad
(compatibilidad hacia atrás con candidatos pre-Visual-Selection).

### Fórmula de costo estimado

```
costo_video  = total_duracion_secs × SEEDANCE_COST_PER_SECOND
costo_flux   = n_escenas × IMAGE_MODELS["flux-pro"].cost_per_scene_usd
costo_audio  = n_escenas × AUDIO_MODELS[voice_model].cost_per_scene_usd
total        = costo_video + costo_flux + costo_audio
```

El `budget_cap_usd` se toma de `job["options"]["budget_cap_usd"]` si existe,
o `JOB_BUDGET_CAP_USD` como fallback.

### `budget_override`

Pasar `budget_override=True` suprime el blocker `budget_cap_exceeded` pero
**no** suprime `high_cost_warning` — la advertencia sigue apareciendo para
que el operador sea consciente del costo.

---

## Uso típico

```python
from webapp.validators.image_quality import assess_image, validate_upload
from webapp.validators.video_gate import can_generate_video

# Validar imagen individual (ya en disco)
quality = assess_image("/path/to/image.jpg", preferred_aspect="9:16")
if not quality.approved_for_video:
    print("Blockers:", quality.blockers)

# Validar upload del usuario (incluye magic bytes)
quality = validate_upload("/tmp/upload.jpg")

# Verificar job antes de llamar a Seedance
ok, blockers = can_generate_video(job_dict, budget_override=False)
if not ok:
    errors = [b for b in blockers if b.severity == "error"]
    raise ValueError(f"{len(errors)} errores bloquean la generación")
```

---

## Tests

| Archivo | Casos | Cubre |
|---------|-------|-------|
| `tests/test_image_quality.py` | 22 | assess_image, validate_upload, umbrales, placeholders, magic bytes, to_dict |
| `tests/test_video_gate.py` | 35 | job blockers, scene blockers, quality checks, budget gate, happy path, Blocker dataclass |
