# Spec — Rediseño de generación: noticiero híbrido profesional

- **Fecha:** 2026-06-03
- **Estado:** diseño (BLOQUEADO en validación de calidad — requiere keys/billing)
- **Reemplaza:** la capa de generación de SP3 (Seedance-para-todo) + MiniMax TTS
- **Conserva:** SP1 (Motor de Estilo) + SP2 (Gate de Viralidad)
- **Fundamento:** [docs/higgsfield/03-arquitectura-noticiero-pro.md](../../higgsfield/03-arquitectura-noticiero-pro.md)

## 1. Objetivo

Noticiero vertical 9:16, español, 4-6 escenas, con **rostro de ancla consistente**,
**voz consistente** y **congruencia escena↔narración**, a calidad profesional.
Stack aprobado (híbrido): **HeyGen** (ancla talking-head) + **ElevenLabs** (voz) +
**Higgsfield Seedance** (b-roll) + **DeepFace** (gate de consistencia facial).

### Por qué (del research, verificado)
- "character drift": generar escenas independientes NO garantiza el mismo rostro → fijar identidad (HeyGen `avatar_id`).
- Seedance/MiniMax NO sincronizan audio → para el ancla, usar talking-head con audio nativo (HeyGen).
- Voz: ElevenLabs Multilingual v2 lee bien cifras/montos (MiniMax era el punto débil).

## 2. GATE DE CALIDAD (antes de construir nada) — obligatorio

El equipo se decepcionó del resultado previo. **No se construye el pipeline hasta validar calidad** con pruebas baratas reales:
1. **ElevenLabs:** 1 muestra de voz en español-MX con cifras/monto ("37", "$1,200,000") → el usuario aprueba naturalidad + lectura de números. *(BLOQUEADO: cuenta con `payment_issue` — resolver factura.)*
2. **HeyGen:** 1 clip de ancla 9:16 diciendo una línea de noticia en español → el usuario aprueba rostro/labios/voz. *(BLOQUEADO: falta HeyGen API key + plan con acceso API.)*
Solo si **ambos** pasan → se procede a §3+. Si no, reconsiderar (Soul ID / D-ID / otra voz).

## 3. Arquitectura (qué se añade / modifica)

### 3a. Voz — proveedor ElevenLabs
- **Nuevo** `elevenlabs_tts.py`: `synthesize(text, voice_id, model="eleven_multilingual_v2", stability=0.6, similarity=0.85) -> mp3_local`. Lee `ELEVENLABS_API_KEY`/`ELEVENLABS_VOICE_ID` del env. Degradación con gracia → fallback a MiniMax si falla (no romper).
- **Routing:** `TTS_PROVIDER` env (`elevenlabs`|`minimax`) + campo `provider` en `AUDIO_MODELS` (`model_router.py`, espejo del patrón de video de SP3). El orquestador enruta la síntesis por provider.
- **Cifras:** pre-normalizar números/montos con el LLM del guion (o confiar en v2) — evitar "mil mil".
- **Consistencia:** voz fija (`ELEVENLABS_VOICE_ID`) + estabilidad Natural/Robust en todas las escenas.

### 3b. Ancla — HeyGen talking-head
- **Nuevo** `heygen_anchor.py`: `generate_anchor_clip(avatar_id, audio_path|text, voice_id, aspect="9:16") -> mp4_local`. HeyGen `/v2/video/generate` (avatar_id fijo + audio de ElevenLabs como input, o texto+voz HeyGen), polling hasta listo, descarga. 9:16 explícito (HeyGen default 16:9). Degradación: si falla → slate o Soul ID fallback.
- **Lee** `HEYGEN_API_KEY`, y `heygen_avatar_id` (por canal).

### 3c. Routing de escenas por tipo (la pieza central)
En el orquestador (`_animate_single` / la fase de video), enrutar por `scene_type`:
- **anchor_open / anchor_close** (ancla en cámara) → **HeyGen** (rostro+voz consistentes, lip-sync).
- **event / broll** → **Higgsfield Seedance** (keyframe FLUX → image-to-video) — ya existe (SP3).
- La voz de TODAS las escenas → ElevenLabs (la del ancla va dentro del clip HeyGen; la de b-roll es voz en off sobre el video Seedance).

### 3d. Keyframes-first + storyboard
- B-roll: FLUX keyframe → Seedance image-to-video (flujo actual). Reforzar storyboard explícito en el guion (SP1) para congruencia.
- Ancla: HeyGen maneja el frame; el avatar_id fija el rostro.

### 3e. Gate de consistencia facial (DeepFace) — extiende SP2
- **Nuevo** `face_consistency.py`: extrae embeddings faciales (DeepFace: ArcFace/VGG-Face) de frames de las escenas de ancla, calcula **distancia coseno** vs un frame de referencia del avatar. Devuelve `{mean_distance, max_distance, pass}`.
- **Umbral:** calibrar contra clips reales del avatar HeyGen (el research da la métrica, no el threshold). Empezar con un valor conservador + ajustar.
- **Integración:** añadir al `virality_scorer`/gate de SP2 como un check más (face_consistency) → si falla, `needs_review`.
- **Dep nueva:** `deepface` (+ tf/onnx). Aislar para no inflar el worker si no se usa.

## 4. Config (por canal)
Añadir a `channel_engine`/`VideoConfig`: `anchor_provider` (`heygen`|`soul_id`|`none`), `heygen_avatar_id`, `tts_provider` (`elevenlabs`|`minimax`), `elevenlabs_voice_id`, `elevenlabs_model`, `face_consistency_threshold`. Exponer en la UI (settings) — recordar el gap de SP3: los modelos/providers nuevos deben ir al allowlist de settings + `VideoConfig` validation (validar contra registros, no hardcode).

## 5. Tests
- `elevenlabs_tts`: mock HTTP (éxito → mp3; 401/payment → fallback MiniMax; sin romper).
- `heygen_anchor`: mock HTTP (genera+polling+download; fallo → slate/Soul fallback).
- Routing: scene_type anchor → HeyGen, event → Seedance (mock).
- `face_consistency`: con embeddings sintéticos (misma cara → distancia baja → pass; distinta → fail).
- Suite completa verde.

## 6. Fases (orden de construcción, tras el gate de calidad §2)
1. ElevenLabs TTS provider (voz) — la mejora de mayor impacto inmediato.
2. HeyGen anchor + routing por scene_type.
3. DeepFace gate (extiende SP2).
4. Config + UI exposure.
5. Run E2E real + ajuste de umbrales.

## 7. Fuera de alcance / riesgos
- **Costo/tiempo reales** de HeyGen+ElevenLabs por video: medir en el gate de calidad.
- **Español-MX** (topónimos QRoo, tono): validar en §2.
- HeyGen default 16:9 → forzar 9:16 (gap conocido).
- `deepface` es pesado (TensorFlow) — evaluar costo de arranque; alternativa: servicio aparte / lazy import.
- Si HeyGen API requiere plan caro y no convence → fallback a Soul ID (Higgsfield-nativo).

## 8. Bloqueadores actuales (acción del usuario)
1. **ElevenLabs:** resolver `payment_issue` (factura) en elevenlabs.io.
2. **HeyGen:** crear cuenta con acceso API + obtener `HEYGEN_API_KEY` (plan de pago) + elegir/crear un `avatar_id`.
