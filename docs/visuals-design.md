# Visual Selection Stage — Diseño Técnico
**Fecha:** 2026-05-19 | **Fase:** 2 de 7 | **Autor:** Claude (especificación técnica)

---

## 1. Nuevo flujo completo

```mermaid
flowchart TD
    A[Usuario clic Generar] --> B[Fase A: Script + FLUX]

    subgraph FaseA["Fase A — run_pipeline_phase_a()"]
        B --> C[ScriptWriter.write\nClaude Haiku 4.5]
        C --> D[build_scenes_from_script\nvisual_requirements poblados]
        D --> E[generate_image_candidates_batch\nFLUX.2 Pro, descarga local]
        E --> F[assess_image por candidate\ncalidad checks]
        F --> G[state.json actualizado\nescenas con candidates]
        G --> H[status = awaiting_visual_approval]
    end

    H --> I[Redirect → /job/ID/visuals]

    subgraph UI["Visual Selection Page"]
        I --> J[Usuario revisa candidates\npor escena]
        J --> K{Por candidate}
        K -->|Aprobar| L[approved=true\nselected_candidate_id]
        K -->|Rechazar + razón| M[rejected=true]
        K -->|Regenerar| N[POST /image/generate\nnuevos candidates FLUX]
        K -->|Subir imagen| O[POST /image/upload\nvalidación local]
        N --> J
        O --> J
    end

    L --> P{Gate: todas las escenas\ncon approval?}
    P -->|No| J
    P -->|Sí| Q[Botón Generar Video\ndesbloqueado]

    Q --> R[POST /api/job/ID/video/generate]
    R --> S{video_gate:\nvalidadores de costo y calidad}
    S -->|Blocked| T[422 + lista de blockers\nmostrado en UI]
    S -->|Pass| U[Fase B: Seedance + Audio + Compose]

    subgraph FaseB["Fase B — run_pipeline_phase_b()"]
        U --> V[Seedance 2.0\nusa selected_candidate como image]
        V --> W[MiniMax TTS]
        W --> X[VideoCompositor FFmpeg]
        X --> Y[video_viral.mp4 → done]
    end

    style H fill:#4a9eff,color:#fff
    style T fill:#f88,stroke:#c00
    style Q fill:#4c4,color:#fff
```

---

## 2. Schema extendido de SceneState

### 2a. Nuevo dataclass `ImageCandidate` (en `scene_model.py`)

```python
@dataclass
class ImageCandidate:
    # Identidad
    candidate_id: str           # "{scene_id}_img_{n}_{timestamp_ms}"
    scene_id: str               # referencia al padre

    # Archivo
    image_path: str             # path relativo a ROOT: "replicate_outputs/{job_id}/{candidate_id}.jpg"
    image_url: str              # CDN URL original (puede expirar — solo para trazabilidad)

    # Origen
    source: str                 # "flux_generated" | "flux_canny" | "uploaded" | "news_og" | "fallback"
    why_suggested: str          # razón legible: "FLUX text-to-image con visual_prompt de escena" etc.
    rights_warning: Optional[str]  # None si es generado; texto si es scrapeado

    # Prompts usados
    prompt: str                 # prompt enviado al modelo
    negative_prompt: str        # negative enviado (puede ser vacío)
    model_used: str             # "flux-pro" | "flux-canny-pro" | "uploaded"
    model_params: Dict[str, Any]  # snapshot exacto de los params enviados a Replicate

    # Calidad (rellenados por assess_image)
    quality_score: float = 0.0          # 0.0–1.0 derivado de checks
    quality_checks: Dict[str, Any] = field(default_factory=dict)
    # {
    #   "resolution_w": int, "resolution_h": int,
    #   "file_size_kb": float,
    #   "aspect_ratio": "9:16" | "16:9" | "other",
    #   "aspect_ratio_deviation_pct": float,
    #   "is_placeholder": bool,
    #   "blur_score": float,        # varianza del Laplaciano; >200 = nítida
    #   "darkness_score": float,    # mediana de luminancia 0-255
    #   "has_text_artifacts": bool, # OCR rápido: >40 chars detectados
    #   "has_parasite_logos": bool, # hash match vs assets/placeholders/
    # }
    visual_risks: List[str] = field(default_factory=list)
    # e.g. ["blur_score below 200 (borderline)", "og:image — verify rights"]

    # Estado de aprobación
    approved: bool = False
    rejected: bool = False
    rejection_reason: Optional[str] = None

    # Timestamps
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ImageCandidate":
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def approved_for_video(self) -> bool:
        """True si la imagen puede usarse como input de Seedance."""
        if not self.approved:
            return False
        checks = self.quality_checks
        resolution_ok = (
            checks.get("resolution_w", 0) >= IMAGE_MIN_RESOLUTION_PX and
            checks.get("resolution_h", 0) >= IMAGE_MIN_RESOLUTION_PX
        )
        return (
            resolution_ok and
            not checks.get("is_placeholder", False) and
            checks.get("blur_score", 0.0) >= BLUR_SCORE_BLOCK_THRESHOLD and
            checks.get("darkness_score", 255.0) >= DARKNESS_SCORE_BLOCK_THRESHOLD and
            not checks.get("has_parasite_logos", False) and
            checks.get("file_size_kb", 0.0) >= IMAGE_MIN_SIZE_KB
        )
```

### 2b. Constantes de calidad (en `scene_model.py`, no hardcodeadas en lógica)

```python
# Thresholds de calidad — todos configurables aquí, no en la lógica de validación
IMAGE_MIN_RESOLUTION_PX: int = 1024       # lado corto mínimo en píxeles
IMAGE_MIN_SIZE_KB: float = 50.0           # archivo mínimo (thumbnails/placeholders suelen ser <50KB)
IMAGE_MAX_UPLOAD_MB: float = 15.0         # límite upload del usuario
BLUR_SCORE_BLOCK_THRESHOLD: float = 100.0  # Laplacian variance; bloquea si <100
BLUR_SCORE_WARN_THRESHOLD: float = 200.0   # advierte si <200 pero >100
DARKNESS_SCORE_BLOCK_THRESHOLD: float = 30.0  # mediana luminancia 0-255; bloquea si <30
ASPECT_RATIO_MAX_DEVIATION_PCT: float = 20.0  # % de desviación tolerable vs preferred_aspect
OCR_TEXT_BLOCK_CHARS: int = 40            # caracteres detectados para considerar "texto incrustado"
JOB_BUDGET_CAP_USD: float = 20.0         # costo máximo por job antes de pedir confirmación
```

### 2c. Extensión de `SceneState` (campos nuevos, todos con defaults)

```python
# Añadir a SceneState — safe porque from_dict() filtra a campos conocidos
image_candidates: List[Dict[str, Any]] = field(default_factory=list)
selected_image_candidate_id: Optional[str] = None
visual_approval_status: str = "pending"
# "pending"       — no hay candidates aún
# "approved"      — candidate seleccionado y aprobado por usuario
# "rejected"      — todos los candidates rechazados, necesita regen
# "needs_regen"   — prompt editado, hay que regenerar
# "needs_upload"  — usuario prefiere subir imagen propia
visual_requirements: Dict[str, Any] = field(default_factory=dict)
# {
#   "must_show": [],            # keywords que la imagen debe representar
#   "must_not_show": [],        # restricciones editoriales
#   "min_resolution": [1024, 1024],
#   "preferred_aspect": "9:16" | "16:9",
#   "realism_level": "documentary" | "cinematic" | "aerial" | "street" | "newsroom"
# }
```

### 2d. `visual_requirements` por scene_type

| `scene_type` | `realism_level` | `must_not_show` |
|---|---|---|
| `anchor_open` / `anchor_close` | `documentary` | `["text overlay", "second person", "studio backdrop"]` |
| `event` | `documentary` | `["anchor presenter", "studio set"]` |
| `broll` | derivado del tema | `["anchor presenter"]` |

Populated en `build_scenes_from_script()` al crear el `SceneState`.

---

## 3. Extensión del estado de job

### Nuevo status

```python
# Añadir a JOB_STATUSES en server.py
"awaiting_visual_approval"  # Fase A completa, esperando aprobación de imágenes
```

### Campo nuevo en job dict

```python
# Añadir a job entry en state.json al crear el job
"visual_approval_required": True,        # siempre True cuando enable_video=True
"visual_approval_deadline": None,        # ISO8601, None = sin límite (futuro)
"visual_approved_at": None,             # ISO8601, cuando todas las escenas tienen approval
```

### Nuevo campo en `JOB_STATUSES`

```python
JOB_STATUSES = {
    ...,                        # existentes
    "awaiting_visual_approval", # nuevo
}
```

---

## 4. Split del pipeline

### Antes (monolítico)
```
run_video_pipeline(job_id, item_dict)
  └── script → FLUX URLs (en memoria) → Seedance → compose
```

### Después (dos fases)
```
run_pipeline_phase_a(job_id, item_dict)
  └── script → FLUX images (descargadas a disco, assessed) → candidates en state.json
      → status = awaiting_visual_approval

run_pipeline_phase_b(job_id)                 ← trigger manual desde UI
  └── lee selected_candidate por escena → Seedance → TTS → compose → done
```

**Contratos:**
- `run_pipeline_phase_a` termina siempre con `status = awaiting_visual_approval` (o `failed`). Nunca llama a Seedance.
- `run_pipeline_phase_b` solo puede iniciarse si el video_gate pasa. Si no pasa, el endpoint devuelve 422.
- `run_pipeline_phase_b` lee `selected_image_candidate_id` por escena → `image_path` en disco → pasa path local a Seedance (no URL efímera de CDN).

---

## 5. Almacenamiento de imágenes

```
replicate_outputs/
└── {job_id}/
    ├── escena_1_img_0_{timestamp_ms}.jpg    ← candidate generado por FLUX
    ├── escena_1_img_1_{timestamp_ms}.jpg    ← segunda variante si se pidió
    ├── escena_2_img_0_{timestamp_ms}.jpg
    ├── escena_2_uploaded_{timestamp_ms}.jpg ← imagen subida por usuario
    └── ...
```

**Por qué job-scoped:**
- Elimina colisiones entre jobs concurrentes (bug actual: `img_N.jpg` plano)
- Permite borrar todo el job limpiamente
- Permite servir imágenes vía endpoint `/job/{job_id}/image/{filename}` sin exponer el filesystem completo

---

## 6. Endpoints FastAPI

### 6a. Visuales y candidatos

| Method | Path | Auth | Body / Response |
|--------|------|------|-----------------|
| `GET` | `/job/{job_id}/visuals` | Basic | HTML — Visual Selection page |
| `GET` | `/api/job/{job_id}/visuals` | Basic | JSON: job status + scenes con candidates |
| `GET` | `/job/{job_id}/image/{filename}` | Basic | `FileResponse` — sirve imagen del job |

### 6b. Generación de candidates

| Method | Path | Auth | Body | Response |
|--------|------|------|------|----------|
| `POST` | `/api/job/{job_id}/scene/{scene_id}/image/generate` | Basic | `GenerateImageRequest` | `GenerateImageResponse` |

**`GenerateImageRequest`:**
```python
class GenerateImageRequest(BaseModel):
    variants: int = Field(default=1, ge=1, le=4)
    style_preset: Optional[str] = None   # si None, usa visual_prompt de la escena
    override_prompt: Optional[str] = None  # reemplaza visual_prompt para esta generación
    override_negative: Optional[str] = None
```

**`GenerateImageResponse`:**
```python
class GenerateImageResponse(BaseModel):
    job_id: str
    scene_id: str
    candidates_created: List[str]   # lista de candidate_ids generados
    total_candidates: int           # total en la escena después de esta operación
    estimated_cost_usd: float       # costo real gastado (post-operación)
```

**Comportamiento:**
1. Verifica que el job existe y pertenece al usuario autenticado.
2. Lanza `variants` generaciones en paralelo (asyncio). Cada una: FLUX → download → assess.
3. Acumula en `scene.image_candidates` SIN borrar candidatos anteriores.
4. Devuelve lista de `candidate_id` creados. El frontend puede mostrar los nuevos inmediatamente.
5. Si FLUX falla, se registra el error en el candidate con `source="failed"` y `quality_score=0.0`. No interrumpe otros variants.

### 6c. Upload de imagen propia

| Method | Path | Auth | Body | Response |
|--------|------|------|------|----------|
| `POST` | `/api/job/{job_id}/scene/{scene_id}/image/upload` | Basic | `multipart/form-data: file` | `UploadImageResponse` |

**`UploadImageResponse`:**
```python
class UploadImageResponse(BaseModel):
    candidate_id: str
    quality_score: float
    quality_checks: Dict[str, Any]
    visual_risks: List[str]
    blocked: bool           # True si la calidad bloquea el uso en video
    block_reasons: List[str]
```

**Validaciones en upload:**
- Formato: JPG, PNG, WEBP únicamente (verificar magic bytes, no solo extensión)
- Tamaño: ≤ `IMAGE_MAX_UPLOAD_MB` (15MB)
- Dimensiones: ≥ `IMAGE_MIN_RESOLUTION_PX` × `IMAGE_MIN_RESOLUTION_PX`
- `assess_image()` se corre sobre el archivo guardado

### 6d. Aprobación y rechazo

| Method | Path | Auth | Body | Response |
|--------|------|------|------|----------|
| `POST` | `/api/job/{job_id}/scene/{scene_id}/image/approve` | Basic | `{candidate_id: str}` | `{scene_id, visual_approval_status, job_gate_status}` |
| `POST` | `/api/job/{job_id}/scene/{scene_id}/image/reject` | Basic | `{candidate_id: str, reason: str}` | `{scene_id, visual_approval_status}` |
| `PATCH` | `/api/job/{job_id}/scene/{scene_id}/prompt` | Basic | `{visual_prompt: str, negative_prompt?: str}` | `{scene_id, visual_approval_status: "needs_regen"}` |

**Comportamiento de `/approve`:**
1. Verifica que `candidate_id` existe en la escena y no está `rejected`.
2. Verifica que `candidate.approved_for_video == True` (calidad mínima). Si no, devuelve 422 con lista de blockers específicos.
3. Marca `candidate.approved = True`, `scene.selected_image_candidate_id = candidate_id`, `scene.visual_approval_status = "approved"`.
4. Desmarca `approved=True` de cualquier otro candidate en la misma escena (solo uno puede estar seleccionado).
5. Responde con `job_gate_status`: cuántas escenas quedan pendientes.

**Comportamiento de `/reject`:**
1. Marca `candidate.rejected = True`, `candidate.rejection_reason = reason`.
2. Si era el `selected_image_candidate_id`, limpia la selección y pone `visual_approval_status = "rejected"`.
3. El candidate permanece en el array (acumulación, nunca se borra).

**Comportamiento de `/prompt` PATCH:**
1. Actualiza `scene.visual_prompt` y/o `scene.negative_prompt`.
2. Pone `scene.visual_approval_status = "needs_regen"` (la aprobación anterior ya no es válida con el prompt nuevo).
3. No borra candidates — el usuario puede reutilizarlos o regenerar.

### 6e. Trigger de video (Phase B)

| Method | Path | Auth | Body | Response |
|--------|------|------|------|----------|
| `POST` | `/api/job/{job_id}/video/generate` | Basic | `{budget_override?: bool}` | `{started: bool, blockers?: list}` |

**Comportamiento:**
1. Ejecuta `video_gate.can_generate_video(job)` → devuelve `(bool, List[Blocker])`.
2. Si hay blockers: devuelve 422 con la lista completa. NO lanza background task.
3. Si la única objeción es presupuestal (`total_cost > budget_cap`) y `budget_override=True` en el body: procede.
4. Si pasa: lanza `run_pipeline_phase_b(job_id)` como background task.
5. Cambia status a `video_generating`.

---

## 7. Flujo de la og:image bajo el nuevo sistema

Hoy: `ref.url` va directo a FLUX Canny como `control_image` sin aprobación.

Nuevo comportamiento:
1. `find_reference_image_with_fallback()` se llama igual.
2. Si encuentra imagen → **NO** se inyecta automáticamente. Se crea un `ImageCandidate` con:
   - `source = "news_og"` o `"ddg-image-search"`
   - `rights_warning = "Imagen externa. Verifica derechos antes de publicar. Fuente: {source_domain}"`
   - `approved = False`
   - `why_suggested = "og:image scrappeada del artículo original"`
3. Se ofrece al usuario en la Visual Selection page con badge especial "Imagen externa ⚠️".
4. Para aprobarla, el usuario debe hacer clic en un botón específico "Aceptar imagen + asumo responsabilidad de derechos".
5. Solo si el usuario aprueba explícitamente, esa URL se usa como `control_image` en FLUX Canny en Phase B.

---

## 8. Migración segura de state.json

### Estrategia: zero-migration (compatible por diseño)

`SceneState.from_dict()` ya tiene:
```python
known = {f.name for f in cls.__dataclass_fields__.values()}
filtered = {k: v for k, v in d.items() if k in known}
return cls(**filtered)
```

Al agregar los campos nuevos con `field(default_factory=...)`, los jobs viejos:
- Cargan sin error: `from_dict()` ignora keys desconocidas Y usa defaults para las no presentes.
- `image_candidates` → `[]`
- `selected_image_candidate_id` → `None`
- `visual_approval_status` → `"pending"`
- `visual_requirements` → `{}`

### Idempotencia verificada

```python
# Test de regresión que confirma esto:
def test_old_scene_loads_with_new_defaults():
    old_dict = {"scene_id": "escena_1", "scene_index": 0, "status": "done", ...}
    scene = SceneState.from_dict(old_dict)
    assert scene.image_candidates == []
    assert scene.visual_approval_status == "pending"
    assert scene.selected_image_candidate_id is None
```

Los jobs legacy en `state.json` (sin campo `scenes`) simplemente no tendrán ninguno de estos campos y seguirán funcionando como antes — el dashboard los mostrará sin Visual Selection UI.

### Dry-run antes del deploy

```bash
python3 -c "
from scene_model import SceneState
import json
data = json.load(open('webapp/state.json'))
for jid, j in data.get('jobs', {}).items():
    for sid, sd in (j.get('scenes') or {}).items():
        scene = SceneState.from_dict(sd)
        assert hasattr(scene, 'image_candidates'), f'{jid}/{sid} failed'
print('Migration dry-run: OK')
"
```

---

## 9. Diagrama de estados de `visual_approval_status`

```mermaid
stateDiagram-v2
    [*] --> pending : build_scenes_from_script
    pending --> pending : generate (acumula candidates)
    pending --> approved : approve(candidate_id) pasa quality gate
    pending --> needs_upload : usuario elige subir imagen
    approved --> needs_regen : PATCH /prompt (prompt editado)
    approved --> approved : approve(otro candidate_id)
    approved --> rejected : reject(único candidate)
    rejected --> pending : generate (nuevos candidates)
    rejected --> approved : approve(candidate nuevo)
    needs_regen --> pending : generate con nuevo prompt
    needs_regen --> approved : approve(candidate existente válido)
    needs_upload --> approved : upload + approve
```

---

## 10. Resumen de archivos a crear/modificar

### Archivos nuevos
| Archivo | Propósito |
|---------|-----------|
| `webapp/validators/__init__.py` | Package init |
| `webapp/validators/image_quality.py` | `assess_image()`, `ImageQuality` |
| `webapp/validators/video_gate.py` | `can_generate_video()`, `Blocker` |
| `webapp/templates/visual_selection.html` | UI de aprobación de imágenes |
| `prompts/__init__.py` | Package init |
| `prompts/flux_templates.py` | `build_flux_prompt()` |
| `prompts/seedance_templates.py` | `build_seedance_prompt()` |
| `prompts/style_presets.py` | 8 presets visuales |
| `tests/test_prompt_builders.py` | Tests de prompts |
| `tests/test_image_quality.py` | Tests de validadores |
| `tests/test_video_gate.py` | Tests del gate |
| `tests/test_visual_selection_endpoints.py` | Tests E2E de endpoints |
| `docs/visuals-runbook.md` | Runbook operativo |
| `docs/VISUALS-REPORT.md` | Reporte final |

### Archivos a modificar
| Archivo | Cambio |
|---------|--------|
| `scene_model.py` | + `ImageCandidate`, constantes, 4 campos en `SceneState` |
| `webapp/server.py` | + 8 endpoints, split pipeline en fases A y B, nuevo job status |
| `replicate_orchestrator.py` | Fase A usa `generate_image_url_batch` → descarga + assess; Fase B acepta `image_path` local |
| `model_router.py` | *(sin cambios — solo lectura por los nuevos módulos)* |
