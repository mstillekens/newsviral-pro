# Spec — Gate de Viralidad (Sub-proyecto 2 de 3)

- **Fecha:** 2026-06-02
- **Estado:** aprobado para plan (pendiente OK del usuario)
- **Parte de:** sistema de viralidad Higgsfield (1. Motor de Estilo ✅ → **2. Gate de Viralidad** → 3. Generación Higgsfield)
- **Referencias:** [playbook §9](../../higgsfield/02-virality-playbook.md) (scorecard) · [referencia §F brain_activity](../../higgsfield/01-higgsfield-reference.md)

## 1. Objetivo

Antes de publicar, **puntuar la viralidad del video y bloquear los flojos** para
revisión humana, sin tirar nada en silencio. Dos capas:

- **A — Scorecard local** (`virality_scorer.py`): gratis, determinista, de la metadata del job. Gates duros go/no-go + score ponderado 0-100.
- **B — Higgsfield `brain_activity`** (Virality Predictor): 2ª opinión neuronal sobre el mp4 final. **Solo se corre en banda borderline** (decisión aprobada) para minimizar gasto.

Decisiones aprobadas: **brain_activity solo en borderline (65-79)**; **scorecard v1 metadata-only** (sin CV).

### Criterios de éxito
1. Cada job genera un `virality_report` con `score` (0-100), `band`, `gate_failures[]`, `subscores{}`.
2. Si falla un gate duro **o** `score < umbral` → el job va a `needs_review` (no `done`), con razón legible.
3. brain_activity se invoca **solo** si `band == borderline`, y degrada con gracia (si el CLI/auth falta → usa solo el score local, no rompe el pipeline).
4. Umbral configurable por canal (default 65).
5. El reporte se expone en el job (`job_entry["virality"]`) y en la vista Videos.
6. Tests verdes (unitarios del scorer con metadata sintética; brain_activity mockeado).

## 2. Punto de integración (path VIVO)

El flujo vivo es Phase B (`run_pipeline_phase_b`) + recompose (`_run_recompose`).
**`run_video_pipeline` está muerto** — NO tocarlo.

En `webapp/server.py`, `run_pipeline_phase_b`:
- Tras `score_video(...)` → `quality_report` (`:1039-1045`), añadir el cómputo de viralidad (análogo).
- Dentro de `mark_done_b` (`:1103`): guardar `job_entry["virality"]` junto a `job_entry["quality"]` (`:1108`), y **factorizar la viralidad en la decisión `needs_review` vs `done`** (`:1135-1142`): si gate duro falla o `score < umbral` → `needs_review` con `needs_review_reason`.
- Replicar en `_run_recompose` (tiene su propio cierre análogo).

## 3. `virality_scorer.py` — interfaz

```python
@dataclass
class ViralityReport:
    score: int                      # 0-100 (local; o combinado si hubo brain_activity)
    band: str                       # "publish" (>=80) | "borderline" (65-79) | "regenerate" (<65)
    gate_failures: list             # razones de gates duros fallidos (vacío = pasó)
    subscores: dict                 # {criterio: puntos}
    brain_activity: dict | None     # {overall, peak_hook_pct, peak_hook_s, sustain, report_url} o None
    def to_dict(self) -> dict: ...

def score_virality(
    scenes: dict,                   # job_entry["scenes"] (SceneState dicts: on_screen_text, voiceover_text, scene_type, ...)
    duration_secs: float,           # de quality_report
    has_audio: bool,                # de quality_report
    news_source: str,
    min_score: int = 65,
) -> ViralityReport: ...
```

### Gates duros go/no-go (metadata, cualquier fallo → `gate_failures`)
1. **Gancho presente:** `scenes["escena_1"].on_screen_text` no vacío **y** su `voiceover_text` contiene marcador de stake (cifra `\d`, signo `¿/?`, o un lugar de una lista QRoo).
2. **Captions presentes:** ≥1 escena con `voiceover_text` no vacío (→ subtítulos) .
3. **Duración en banda:** `12 ≤ duration_secs ≤ 60`.
4. **Audio presente:** `has_audio`.
5. **Promesa-payoff:** el primer número/sustantivo clave del `on_screen_text` de la escena 1 reaparece en algún `voiceover_text` del cuerpo.
(Loudness queda garantizado por construcción: el compositor ya aplica loudnorm −14/−1.5 en SP1, así que no es un gate aquí.)

### Score ponderado (0-100, subconjunto metadata del playbook §9)
| Criterio (proxy computable) | Pts |
|---|---|
| Fuerza del gancho (on_screen_text esc.1 + opener con stake) | 25 |
| Cobertura de captions (% escenas con voiceover_text) | 15 |
| Fuerza del final (última escena con cierre/CTA: signature o pregunta/“sigue”) | 15 |
| Credibilidad (fuente presente + números provienen del guion) | 15 |
| Ajuste de duración (22–28 ideal=full; 15–45 parcial) | 15 |
| Inteligibilidad sin sonido (on_screen_text presente + captions) | 15 |

`band`: **≥80 = publish** · **65–79 = borderline** (dispara brain_activity) · **<65 = regenerate**. Un gate duro fallido fuerza `needs_review` sin importar el score. Banda `regenerate` o `needs_review` (post-brain) → status `needs_review`, no `done`.

## 4. brain_activity (capa B, solo borderline)

Módulo `virality_brain.py` (o función en el scorer):
```python
def run_brain_activity(video_path: str, timeout_s: int = 600) -> dict | None:
    """Corre `higgsfield generate create brain_activity --video <mp4> --wait --json`,
    parsea overall/peak_hook/sustain/report_url. Devuelve None si el CLI no está,
    no hay auth, o falla (degradación con gracia — nunca rompe el pipeline)."""
```
- Se llama **solo** cuando `band == "borderline"`, sobre el mp4 final (`music_video_path or overlays_video_path or archived`).
- Combinación: si `brain_activity.overall` o `peak_hook` son altos → empuja a `publish`; si bajos → `needs_review`. (Regla simple: borderline + brain overall ≥ 50 y peak_hook en seg 0–1 ≥ 40% → publish; si no → needs_review.)
- Costo/seguridad: jobs fallidos de Higgsfield se auto-reembolsan; descargar nada (es texto). Detectar ausencia de CLI/auth → skip silencioso + log.

## 5. Config
- Añadir `virality_min_score: int = 65` a `channel_engine/config.py` `ExportConfig` (o `PipelineConfig`); pasarlo al gate. Default 65.
- (Sin toggle de brain_activity — la decisión fue borderline-only, no per-canal.)

## 6. Tests
- `tests/test_virality_scorer.py`: gates duros (cada uno falla con metadata construida), bandas (publish/borderline/regenerate), subscores, promesa-payoff. Patrón: funciones puras con dicts de escenas sintéticos (como `tests/test_overlays.py`).
- brain_activity: mockear `subprocess.run` (como `tests/test_overlays.py::test_render_overlays_fallback`); test de degradación (CLI ausente → None → score local).
- Integración: smoke de que `mark_done_b` setea `needs_review` cuando el gate falla (mock del scorer).

## 7. Fuera de alcance
- CV (cadencia de cortes, caras, bbox real de safe-zone) → v2.
- Aprendizaje/ajuste de pesos del scorecard → futuro.
- Generación con Higgsfield → SP3.

## 8. Riesgos
- **brain_activity vía CLI** acopla a tener `higgsfield` instalado+autenticado en el server. Mitigado por la degradación con gracia (borderline es minoría; si falta, score local manda).
- **Detección de "stake/lugar"** es heurística; empezar con regex de cifras/`¿?` + lista corta de lugares QRoo; afinable.
- **Combinación local↔brain** simple en v1; si resulta tosca, iterar la regla.
