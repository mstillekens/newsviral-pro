# Preflight Report — V2 Misión Noticiero Profesional

Fecha: 2026-05-20
Branch: `claude/inspiring-zhukovsky-241c1d`
Auditor: Claude Sonnet 4.6

---

## 1. Estado Git

**Branch:** `claude/inspiring-zhukovsky-241c1d` (18 commits ahead de `origin/main`)

**Estado:** Casi limpio. Un único archivo sin trackear:

```
docs/narration-audit.md   ← untracked, no committed
```

No hay cambios staged ni archivos modificados. El worktree está listo para trabajar.

---

## 2. Inventario Real del Estado Actual

### 2.1 TTS — Generación de Narración

**Implementación actual:** `replicate_orchestrator.py` → función `generate_audio_batch()`

- **N llamadas TTS por job** (una por escena), NO una llamada global.
- El `script_writer.py` produce guion **por escenas separadas** (`escena_1`, `escena_2`, ..., `escena_N`), cada una con su propio campo `audio_script` / `narration`.
- La duración de cada escena la decide Claude al generar el script: campo `duration_seconds` (int 4-8, default 6).

**Motor activo:** `TTS_PROVIDER` env var con default `"elevenlabs"`.

- Si `ELEVENLABS_API_KEY` + `ELEVENLABS_VOICE_ID` presentes → ElevenLabs secuencial con `previous_request_ids` chaining (implementado en `_generate_audio_batch_elevenlabs()`).
- Si faltan credenciales → fallback automático a MiniMax paralelo (`asyncio.gather`).
- `.env` real tiene: `TTS_PROVIDER=elevenlabs`, `ELEVENLABS_API_KEY=sk_1992...`, `ELEVENLABS_VOICE_ID=80lPKtzJMPh1vjYMUgwe`.

**Módulos TTS existentes:**
- `narration_tags.py` — aplica audio tags e énfasis antes de enviar a ElevenLabs
- `tests/test_elevenlabs_orchestrator.py` — tests de integración ElevenLabs
- `tests/test_xtts_voice.py` — tests XTTS v2 (voice cloning alternativo)

**Lo que NO existe:**
- `tts/elevenlabs_adapter.py` — no hay adapter standalone; la lógica vive en `replicate_orchestrator.py`
- `narration/scene_mapper.py` — no existe
- `narration/alignment.py` — no existe (directorio `narration/` no existe)
- Forced alignment / WhisperX — no instalado, no implementado

**Modelo ElevenLabs activo:** `eleven_multilingual_v2` (soporta `previous_request_ids`). Nota: `eleven_v3` fue descartado porque devuelve 400 `unsupported_model` para `previous_request_ids`.

### 2.2 Visual Pipeline

**Generación de imágenes:**
- FLUX.2 Pro (`black-forest-labs/flux-2-pro`) vía Replicate → texto a imagen
- FLUX Canny Pro (`black-forest-labs/flux-canny-pro`) cuando hay `reference_image_url`
- La selección imagen/canny ocurre en `_generate_single_image()` del orchestrator

**Visual Selection Stage:**
- **Existe parcialmente.** Los endpoints están especificados en sesiones anteriores y hay código de `scene_model` con campos `image_candidates`, `visual_approval_status`.
- `GET /job/{job_id}/visuals` — definido en spec pero verificar si está en `server.py` activo.
- No hay directorio `enhancement/`.
- No hay módulo de upscaling.
- No hay OpenCV instalado.

### 2.3 Video — Modelos Seedance

**Configuración en `model_router.py`:**

| Key | Slug Replicate | Costo/escena | Notas |
|-----|---------------|-------------|-------|
| `seedance-1-pro` | `bytedance/seedance-1-pro` | $0.25 | Producción principal actual |
| `seedance-2-pro` | `bytedance/seedance-2.0` | $0.40 | Disponible, slug verificado |
| `veo-3-lite` | `google/veo-3.1-lite` | $0.40 | Experimental |
| `disabled` | — | $0.00 | Solo imágenes FLUX |

**Default en `ReplicateConfig`:** `video_model = "seedance-1-pro"` (línea 106 orchestrator).

**Seedance 2.0** está registrado y el orchestrator tiene lógica para él (`is_seedance2 = active_model_key == "seedance-2-pro"`), con fallback a `seedance-1-pro` si el modelo devuelve error de disponibilidad.

**Duración por escena:** determinada por el campo `duration_seconds` en el guion generado por Claude (rango 4-8s, default 6s). No hay cálculo basado en audio real.

**`prompts/seedance_templates.py`:** NO existe. Los motion prompts se generan directamente por Claude en `script_writer.py`.

### 2.4 Compositor FFmpeg

**Archivo:** `video_compositor.py` — `VideoCompositor` class.

**Arquitectura:** Pipeline de **pasos separados**, no un filtergraph único:

1. Por escena: mux clip de video + audio (loudnorm I=-16 LUFS, afade out)
2. Genera lista de concat (`concat_list.txt`)
3. `ffmpeg -f concat -safe 0 -i concat_list.txt -c copy` → join final
4. Post-procesamiento: intro card + outro card + bug (canal ID) overlay + TikTok cover si `voiceover_only`

**Overlays aplicados hoy:**
- `build_bug_filter()` — canal ID / branding en esquina
- `build_intro_card_cmd()` — slate de entrada con título
- `build_outro_card_cmd()` — cierre con CTA
- `build_lower_third_filter()` — texto en pantalla por escena (modo `anchor_camera`)
- `build_tiktok_cover_cmd()` — cover 9:16 con título (modo `voiceover_only`)
- `drawtext` para masthead — requiere `ffmpeg-full` con libfreetype

**`composer/filtergraph_builder.py`:** NO existe. No hay filtergraph unificado.

### 2.5 model_router.py

**Existe:** `/...worktree.../model_router.py`

**Contenido:**
- `VIDEO_MODELS`, `AUDIO_MODELS`, `IMAGE_MODELS`, `MUSIC_MODELS` — diccionarios con specs
- `estimate_cost(scene_count, video_model, audio_model, ...)` — retorna breakdown USD
- `resolve_replicate_video_id(video_model)` — resuelve key → slug Replicate

**Costos por modelo configurados:**

| Modelo | Costo/escena USD |
|--------|----------------|
| FLUX.2 Pro | $0.055 |
| FLUX Canny Pro | $0.080 |
| Seedance 1-Pro | $0.250 |
| Seedance 2.0 | $0.400 |
| Veo 3.1 lite | $0.400 |
| MiniMax TTS | $0.020 |
| Gemini TTS | $0.015 |
| ElevenLabs | $0.030 (STUB) |

### 2.6 Schema de state.json por Job

Jobs actuales en state.json tienen formato **legacy** (jobs viejos, pre-V2):

```
status, news_url, title, source, video_path, error, started, finished, created, anchor
```

**No hay campos de escena** en state.json. Los datos per-scene (audios, imágenes, prompts) viven en memoria durante el pipeline y se descartan al terminar. Solo se persiste `video_path` final.

### 2.7 Script Writer

**Produce:** guion **por escenas separadas** en JSON: `{ "escena_1": {...}, "escena_2": {...} }`.

Cada escena tiene: `imagen_prompt`, `motion_prompt`, `audio_script` / `narration`, `on_screen_text`, `duration_seconds`, `camera_style`, `mood`, `transition`, `emotion`.

**Llamadas Claude por job:** 1 llamada al script writer principal. El enriquecimiento (`NewsEnrichmentSystem`) puede hacer N llamadas adicionales.

---

## 3. Versiones de Dependencias

**`requirements.txt`:**
```
replicate>=0.25.0,<1.0.0
aiohttp>=3.9.0,<4.0.0
anthropic>=0.40.0,<1.0.0
feedparser>=6.0.0,<7.0.0
beautifulsoup4>=4.12.0,<5.0.0
httpx>=0.27.0,<1.0.0
fastapi>=0.110.0,<1.0.0
uvicorn[standard]>=0.27.0,<1.0.0
jinja2>=3.1.0,<4.0.0
python-multipart>=0.0.9,<1.0.0
PyYAML>=6.0,<7.0
```

**FFmpeg:** v8.1.1 (Homebrew, Apple clang 21) — instalado. `ffmpeg-full` disponible en `/opt/homebrew/opt/ffmpeg-full/bin` con drawtext.

**Paquetes críticos NO instalados:**

| Paquete | Estado |
|---------|--------|
| `elevenlabs` SDK | NO instalado (llamadas directas a HTTP API) |
| `whisperx` | NO instalado |
| `whisper` | NO instalado |
| `librosa` | NO instalado |
| `pydub` | NO instalado |
| `faster_whisper` | NO instalado |
| `opencv-python` | NO instalado |

**Nota crítica:** ElevenLabs se llama directamente vía `httpx` o `requests`, no vía SDK oficial. No hay `elevenlabs` en requirements.txt.

---

## 4. Estado ElevenLabs

- `TTS_PROVIDER=elevenlabs` — activo en `.env`
- `ELEVENLABS_API_KEY=sk_1992afc8e61dc7f008ea7cb3fd7ac62c3ac83b9ef2f01cf3` — presente
- `ELEVENLABS_VOICE_ID=80lPKtzJMPh1vjYMUgwe` — presente
- Modelo: `eleven_multilingual_v2` (NO `eleven_v3`)
- Implementación: **N llamadas por job** (una por escena), secuenciales con `previous_request_ids` chaining (hasta 3 IDs previos por llamada)
- Fallback automático a MiniMax si falla la primera llamada ElevenLabs

---

## 5. Tabla de Discrepancias: Misión Asume vs Realidad

| Lo que la misión asume | Lo que realmente existe | Severidad |
|------------------------|------------------------|-----------|
| `model_router.py` centraliza slugs y costos | EXISTE y funciona correctamente | OK |
| Seedance 2.0 como default | Default es `seedance-1-pro`; Seedance 2.0 está registrado pero no es default | MEDIA |
| FLUX.2 Pro (`black-forest-labs/flux-2-pro`) como slug | Slug correcto en `model_router.py`; se usa via key `flux-pro` | OK |
| ElevenLabs con `previous_request_ids` chaining | IMPLEMENTADO en orchestrator; N llamadas/escena (NO una global) | PARCIAL — funciona pero no es 1 llamada |
| Visual Selection Stage existe | Especificado en sesiones previas; verificar si endpoints FastAPI están activos | INCIERTO |
| `narration/scene_mapper.py` existe | NO EXISTE. Directorio `narration/` no existe | AUSENTE |
| Forced alignment (WhisperX/librosa) | NO instalado, NO implementado | AUSENTE |
| Una llamada TTS por job | N llamadas por escena (secuencial ElevenLabs con chaining) | DISCREPANCIA |
| `prompts/seedance_templates.py` | NO existe; motion prompts los genera Claude directo | AUSENTE |
| `composer/filtergraph_builder.py` | NO existe; pipeline de pasos separados | AUSENTE |
| `enhancement/` directorio / upscaling | NO existe | AUSENTE |
| Estado de escenas en `state.json` | Solo `video_path` final; datos per-scene son transientes en memoria | AUSENTE |
| SDK oficial de ElevenLabs instalado | NO en requirements.txt; llamadas HTTP directas | AUSENTE |
| WhisperX / librosa / pydub / OpenCV | NINGUNO instalado | AUSENTE |

---

## 6. Propuesta de Encaje — Cómo Arrancar Fase 1

El repo está en mejor estado de lo que una lectura superficial sugiere. `model_router.py` existe y es funcional, los slugs de FLUX y Seedance son correctos, ElevenLabs está configurado y el chaining de `previous_request_ids` ya está implementado. La infraestructura base (FastAPI, jobs, compositor FFmpeg) es sólida.

Las tres brechas críticas para V2 son: (1) la narración sigue siendo N llamadas TTS por escena en lugar de audio continuo + alignment, (2) no existe `narration/scene_mapper.py` ni forced alignment para sincronizar video con audio real, y (3) el estado de escenas no se persiste en `state.json`, lo que hace imposible la Visual Selection Stage sin refactorizar el schema de jobs. El Visual Selection Stage fue diseñado en sesiones previas pero se debe confirmar si los endpoints FastAPI (`/job/{id}/visuals`, `/scene/{id}/image/approve`) están activos en `server.py`.

Para Fase 1 el orden recomendado es: (a) confirmar qué endpoints del Visual Selection Stage ya existen en `server.py` y cuáles faltan, (b) extender `state.json` job schema con campos de escena persistentes (`scenes[]` con `image_candidates`, `audio_path`, `approval_status`), y (c) solo después atacar la narración continua (requiere instalar herramienta de alignment — `faster-whisper` es la candidata más liviana sin dependencia de CUDA). El default `video_model="seedance-1-pro"` es conservador y correcto dado el historial de fallos de Seedance 2.0; se puede cambiar a `seedance-2-pro` una vez estabilizado el Visual Selection Stage que previene el gasto en clips con imágenes base de mala calidad.
