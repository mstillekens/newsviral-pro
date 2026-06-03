# Spec — Generación Higgsfield (Sub-proyecto 3 de 3)

- **Fecha:** 2026-06-02
- **Estado:** aprobado para plan (pendiente OK del usuario)
- **Parte de:** sistema de viralidad Higgsfield (1. Motor de Estilo ✅ → 2. Gate de Viralidad ✅ → **3. Generación Higgsfield**)
- **Referencias:** [referencia Higgsfield §A/B/I](../../higgsfield/01-higgsfield-reference.md)

## 1. Objetivo

Permitir que un canal genere el **video** con **Seedance 2.0 de Higgsfield**
(image-to-video sobre el still de FLUX) en vez de Replicate, seleccionándolo por
canal. Conserva FLUX (imágenes) + MiniMax/Gemini (TTS) + composición.

Decisiones aprobadas: **v1 = solo el modelo de video**; **transporte = CLI subprocess**.

**Hallazgo clave:** el prototipo `experiments/higgsfield_exp1_seedance2_audio.py` usa
una API `higgsfield_client.subscribe_async` **sin verificar** — NO usarla. La vía
verificada es el **CLI** (`higgsfield generate create seedance_2_0 --image <path>
--prompt <motion> --duration N --aspect_ratio 9:16 --resolution 720p --wait --json`).
Seedance 2.0 **no tiene TTS nativo** → seguimos con MiniMax; el `--audio` (lip-sync)
queda fuera de v1.

### Criterios de éxito
1. Un canal con `video_model: "higgsfield-seedance-2"` anima los stills con el CLI de Higgsfield; los demás canales siguen en Replicate sin cambios.
2. Falla con gracia: si el CLI no está, no hay auth, o el job falla → cae al sentinel `"FAILED"` (el compositor renderiza slate) o al fallback Replicate `seedance-1-pro` — nunca rompe el pipeline.
3. Pre-flight de costo opcional vía `higgsfield generate cost` (no bloquea; se loguea).
4. Tests verdes (provider routing + parse del CLI con subprocess mockeado). La verificación con un **run real** (cuesta créditos) se documenta como paso manual.

## 2. Punto de integración

`replicate_orchestrator.py` `_animate_single(image_url, motion_prompt, index)` (:482)
— resuelve `self.config.video_model` y llama a Replicate (:559-571). Aquí se inserta
la rama de provider: tras el intento de Pexels (:489-497) y antes de la resolución
Replicate (:501-503):
```python
if resolve_video_provider(self.config.video_model) == "higgsfield":
    return await animate_still_higgsfield(
        image_url, motion_prompt, index,
        duration=self.config.video_duration,
        aspect_ratio=self.config.video_aspect_ratio,
        resolution=self.config.video_resolution,
        output_dir=self.output_dir,
    )
```
`animate_still_higgsfield` devuelve un path mp4 local (mismo contrato que el resto de
`_animate_single`) o lanza/`"FAILED"` para que el manejo existente produzca el slate.

## 3. `model_router.py` — provider

- `VideoModelSpec` gana `provider: str = "replicate"` y `higgsfield_jst: str = ""`.
- Nueva entrada en `VIDEO_MODELS`:
  ```python
  "higgsfield-seedance-2": VideoModelSpec(
      replicate_id="", provider="higgsfield", higgsfield_jst="seedance_2_0",
      supports_image_input=True, ...
  ),
  ```
- `resolve_video_provider(video_model: str) -> str` → `"higgsfield"` si la spec lo dice, si no `"replicate"`.
- `resolve_higgsfield_jst(video_model: str) -> str` → el `job_set_type` del CLI (`seedance_2_0`).
- `resolve_replicate_video_id` sin cambios (los modelos Replicate siguen igual).

## 4. `higgsfield_video.py` — nuevo módulo (CLI)

```python
async def animate_still_higgsfield(
    image_path: str, motion_prompt: str, index: int,
    duration: int, aspect_ratio: str, resolution: str, output_dir,
) -> str:
    """Anima un still con Seedance 2.0 de Higgsfield vía el CLI. Devuelve mp4 local.

    Shell async a `higgsfield generate create seedance_2_0 --image <path>
    --prompt <motion> --duration N --aspect_ratio <ar> --resolution <res> --wait --json`.
    Parsea la URL del resultado (results.raw.url / results.min.url / output) y descarga.
    Si el CLI no está / falla / NSFW → lanza (manejo existente → slate)."""
```
- Usa `asyncio.create_subprocess_exec` (no bloquear el loop).
- Parser defensivo `_extract_video_url(job)` — prueba `results.raw.url`, `results.min.url`, `video_url`, `url`, `output` (el shape exacto del `--json` se confirma en el run real; defensivo entre tanto).
- `resolution`: el CLI acepta `480p/720p/1080p`; `aspect_ratio` `9:16`. `duration` int.
- Descarga con httpx (patrón del prototipo). Registra gasto vía `record_spend("higgsfield/seedance_2_0", scene=...)`.
- Pre-flight opcional: `higgsfield generate cost seedance_2_0 --resolution <res> --duration N` (log, no bloquea).

## 5. Fallback / seguridad
- Si `animate_still_higgsfield` lanza (CLI ausente, auth, NSFW, timeout) → el manejo de `_animate_single` ya cae a `seedance-1-pro` de Replicate (`:587-596`) **solo si** lo dejamos propagar como "model unavailable"; alternativamente, capturar dentro y devolver el sentinel `"FAILED"` para el slate. v1: capturar y devolver `"FAILED"` (más simple y predecible) + log claro.
- Jobs fallidos de Higgsfield se auto-reembolsan (no hay costo en fail-fast).

## 6. Config
- Ningún campo nuevo: un canal ya puede poner `pipeline.video_model: "higgsfield-seedance-2"` (fluye por `to_pipeline_kwargs` → `cfg.video_model` → `ReplicateConfig.video_model`). Solo hay que registrar el modelo en `model_router`.
- (El nombre del orquestador sigue siendo `ReplicateOrchestrator`; en v1 alberga la rama Higgsfield. Un Protocol/`HiggsfieldOrchestrator` aparte queda para v2 si se amplía a covers/Soul.)

## 7. Tests
- `tests/test_model_router.py`: `resolve_video_provider("higgsfield-seedance-2")=="higgsfield"`, `("seedance-2-pro")=="replicate"`; `resolve_higgsfield_jst` correcto.
- `tests/test_higgsfield_video.py`: `_extract_video_url` con varios shapes; `animate_still_higgsfield` con `asyncio.create_subprocess_exec` + httpx mockeados (éxito → mp4; CLI ausente → "FAILED"; rc≠0 → "FAILED"); no llama al CLI real.
- Orquestador: test de que con `video_model="higgsfield-seedance-2"` `_animate_single` rutea a la rama Higgsfield (mockear `animate_still_higgsfield`).

## 8. Fuera de alcance (v2)
- Lip-sync del ancla (Seedance `--audio`).
- Covers con GPT Image 2 vía Higgsfield.
- Ancla Soul (entrenar rostro, `--soul-id`).
- REST API (en vez del CLI) para producción sin CLI.
- Protocol/`HiggsfieldOrchestrator` formal.

## 9. Riesgos
- **Shape del `--json`** del CLI sin verificar contra un run real (cuesta créditos) — mitigado por el parser defensivo + el fallback "FAILED"/slate. **Verificar con un run real** antes de confiar en producción.
- **CLI en el server:** requiere `higgsfield` instalado + autenticado (token device-login). Si falta → "FAILED"/slate (seguro). REST API es la ruta de hardening (v2).
- **Latencia/serialización:** las llamadas se serializan en el worker (igual que Replicate); Seedance 2.0 puede tardar — usar `--wait` con timeout generoso.
