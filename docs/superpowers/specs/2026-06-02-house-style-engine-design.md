# Spec — Motor de Estilo (Sub-proyecto 1 de 3)

- **Fecha:** 2026-06-02
- **Estado:** aprobado para plan
- **Parte de:** sistema de viralidad Higgsfield (1. Motor de Estilo → 2. Gate de Viralidad → 3. Generación Higgsfield)
- **Referencias:** [docs/higgsfield/02-virality-playbook.md](../../higgsfield/02-virality-playbook.md) (reglas) · [docs/higgsfield/01-higgsfield-reference.md](../../higgsfield/01-higgsfield-reference.md)

## 1. Objetivo

Codificar el playbook de viralidad en el pipeline existente para que **cada short
salga con gancho fuerte, captions legibles, ritmo sin aire muerto, safe-zones
respetadas, cover coherente y loudness consistente** — sin romper los modos
narrativos ni la calidad de noticia (credibilidad).

**Reframe (hallazgo del mapeo de código):** la mayor parte de la infraestructura ya
existe (sistema M12: `overlay_renderer`, `safe_zones`, `subtitle_generator`,
`_render_ken_burns`, `cover_generator`) pero está **desconectada o sin alimentar**.
Este sub-proyecto es **conectar + alimentar + mejorar**, no construir de cero. Se
apoya en el régimen M12 (no en el legacy hardcodeado de `brand_style.py`).

### Criterios de éxito
1. Cada escena produce un `hook` y un `on_screen_text` reales que **fluyen** hasta los captions quemados.
2. El primer 1s queda triple-cargado (visual + texto + VO con stake/número/lugar/pregunta).
3. Los stills llevan push lento (Ken Burns), no frames estáticos.
4. Cover, lower-third y captions respetan safe-zones (nada en top 140 / bottom 320 / right 160 px).
5. Loudness unificado a **−14 LUFS / −1.5 dBTP / LRA ~7** en una sola fuente configurable.
6. Duración objetivo por defecto **22–28s** (override por canal), derivando `scene_duration` del target.
7. Lenguaje absoluto del gancho condicionado al `fact_check` del enrichment; números/quotes solo del enrichment.
8. Tests verdes siguiendo `tests/test_overlays.py` y `tests/test_script_writer_modes.py`.

## 2. Decisiones aprobadas
- **Ganchos:** extender los prompts Python (no activar el sistema j2 latente todavía).
- **Duración:** default **22–28s**, override por canal vía `pipeline.duration_target_s`.
- **Loudness:** **−14 LUFS / −1.5 dBTP** como fuente única; alinear `video_config`/`audio_mixer`/`quality_scorer`/canales.

## 3. Cambios al contrato de datos (la espina dorsal)

Hoy el texto de pantalla **nunca llega** a los captions. Tres conexiones lo arreglan:

1. **`Script.scenes[i]` gana campos** `hook` (str, solo escena 1) y `on_screen_text` (str, todas). El builder vivo `_build_scene_template` (`script_writer.py:171-214`) hoy emite solo `imagen_prompt/motion_prompt/audio_script/emotion` → añadir `on_screen_text` (y `hook` en escena 1).
2. **`build_scenes_from_script`** (`scene_model.py:271-275`) hoy **no** mapea `on_screen_text` a `SceneState` → añadir el mapeo (`SceneState.on_screen_text`, `scene_model.py:124`).
3. **`ScriptWriter.write()`** (`script_writer.py:333`) hoy solo recibe `NewsItem`; el `EnrichedNews`/confidence existe en `news_enrichment.py` (`VerifiedFact.confidence` `:90`, `NewsCluster.credibility` `:125`) pero `server.py:371` no lo pasa → añadir param `enrichment`/`confidence` e inyectarlo al `.format()` del system prompt (`:379-392`).

Bug latente a corregir de paso: `_normalize_scenes` (`script_writer.py:242-274`) está definido pero **no se llama** en `write()` → llamarlo para garantizar defaults/coerción de los nuevos campos.

## 4. Workstreams

### WS1 — Script-side: ganchos + beats + credibilidad
- **Ganchos:** añadir `HOOK_TEMPLATES` (12 plantillas ES del playbook §1) en `script_writer.py`; el writer elige por tipo de noticia (breaking/explainer/económica/human-interest, derivable de `region_hits`/keywords). Inyectar la plantilla elegida en los 3 system prompts (`:38-72`, `:76-104`, `:108-139`) y emitir el `hook` resultante en escena 1.
- **Beats:** extender el bloque `ESTRUCTURA OBLIGATORIA` de cada template al beat-map del playbook §2 (gancho→contexto→escalada→payoff→kicker+CTA). Mapear a `SceneState.scene_type` (`scene_model.py:240-261`).
- **Credibilidad:** en el prompt, condicionar lenguaje absoluto ("CONFIRMADO") a `confidence ≥ tier_verificado`; si no, degradar wording ("Reportan que…"). Regla dura ya presente ("PROHIBIDO inventar hechos" `:55,92,124`) reforzada: números/quotes solo del enrichment. **Check promesa-payoff** (post-gen): el sustantivo/número del `hook` debe reaparecer en algún `audio_script`; si no, marcar para regenerar (la *aplicación* dura del check vive en Sub-proyecto 2; aquí se expone la señal).
- **Tests:** extender `tests/test_script_writer_modes.py` — assert que `script.scenes["escena_1"]` tiene `hook` y `on_screen_text`; que el lenguaje absoluto se degrada con confidence baja (mock).

### WS2 — Conectar el flujo de texto (fixes)
- `build_scenes_from_script` mapea `on_screen_text` (`scene_model.py:271-275`).
- `write()` llama `_normalize_scenes`.
- `server.py:371` pasa enrichment/confidence a `write()`.
- **Tests:** `tests/test_scene_model.py` — `SceneState.on_screen_text` se puebla desde el script.

### WS3 — Captions kinéticos (mejora)
- Base existe: `subtitle_generator.generate_subtitles` (`:127-160`, `WORDS_PER_SECOND=2.5`, `MAX_WORDS=7`) + `overlay_renderer.render_overlays` (`:175-255`), cableado en `server.py:511-537`.
- Mejora: word-by-word ("karaoke") para el `hook` y remates; frase (2–4 palabras) para cuerpo. Extender `build_drawtext_filter` (`overlay_renderer.py:110-170`, hoy `enable=between(t,…)` estático) para reveal por palabra + "pop" (escala/color) de la palabra activa. Añadir estilo(s) a `OVERLAY_STYLES` (`:29-85`) ligados a `BrandStyle.accent_hex`.
- Alimentar el texto real: usar `SceneState.on_screen_text`/`narration` (ya conectado en WS2) en vez de texto vacío.
- **Tests:** `tests/test_overlays.py` — segmentación word-by-word, timings, estilo nuevo (funciones puras, sin ffmpeg).

### WS4 — Ritmo: Ken Burns en stills
- `_render_ken_burns` (`video_compositor.py:366-399`, zoompan push lento ya correcto) hoy solo es fallback de Seedance (`:184-187`). Aplicarlo en el path normal de stills `_compose_from_images` (`:277`, hoy `-loop 1` estático en `:293-294`).
- Garantiza la regla "ningún frame estático >2.5s".
- **Tests:** smoke en `test_e2e_mock.py` (path de imágenes) + assert de que el filtro zoompan se inserta.

### WS5 — Safe-zones (unificación dirigida)
- `safe_zones.py` (`SafeZone`, `get_safe_zone` `:84-108`, `y_for_position` `:38-60`, tiktok top12/bottom20/right17) hoy solo lo usa `overlay_renderer`.
- Rutear por `SafeZone`: cover (`cover_generator.add_cover_text_overlay` `:60-114`), lower-third (`brand_style.build_lower_third_filter` `:414`) y captions (ya). **Validación pre-export:** asegurar que ningún texto/box quemado pise top 140 / bottom 320 / right 160; si pisa → reposicionar (no abortar el pipeline en WS; el *gate* duro es Sub-proyecto 2).
- **Tests:** `tests/test_overlays.py` ya cubre `safe_zones`; añadir caso cover/lower-third dentro de banda.

### WS6 — Cover: reglas + coherencia
- Cover existe (FLUX `cover_generator.py` + drawtext `brand_style.build_tiktok_cover_cmd:707`), ya ≤6 palabras (`cover_generator.py:81-82`).
- Reforzar: **texto del cover = `hook`** (coherencia cover↔gancho); cara+emoción cuando hay sujeto humano (usar `AnchorCharacter`/estilo `caricature`); banda de contraste detrás del texto; dentro de safe-zone (WS5).
- **Tests:** `tests/test_video_config.py` (`truncate_cover_text`) + assert coherencia hook↔cover.

### WS7 — Loudness unificado (−14 / −1.5)
- Hoy inconsistente: compositor `I=-14:TP=-1.0` ×3 (`video_compositor.py:219,530,608`), config `-16/-1.5` (`video_config.py:76-77`), canal `-14/-1.0` (`channel_engine/config.py:76-77`), mixer parametrizado (`audio_mixer.py:139,181`).
- Unificar a **−14 LUFS / −1.5 dBTP / LRA 7** vía `VideoConfig.target_loudness_lufs`/`true_peak_db`; threadear a `VideoCompositor` y reemplazar los 3 strings hardcoded. Alinear canal/QA/mixer.
- **Tests:** `tests/test_video_gate.py`/`quality_scorer` — el target esperado pasa a −14/−1.5 coherente.

### WS8 — Duración 22–28s
- Hoy `duration_target_s` del canal se **descarta** en `server.py:329-338`; largo = `scene_count × scene_duration_secs`.
- Cablear: en `server.py:329-338` consumir `duration_target_s` (default 22–28, override canal) → `scene_duration_secs = round(target / scene_count)`; ajustar default de `VideoConfig.scene_duration_secs` (`video_config.py:44`) y clamps (`:278-285`) a la banda. Hard-cap 60s.
- **Tests:** `tests/test_channel_engine.py` / `test_video_config.py` — target→scene_duration deriva correcto; clamps en banda.

## 5. Estrategia de tests
- Unitarios puros donde sea posible (patrón `test_overlays.py`): segmentación, timings, safe-zone math, derivación de duración.
- Script: mockear `client.messages.create` (patrón `test_script_writer_modes.py`); assert sobre `Script.scenes`.
- Compositor: smoke vía `test_e2e_mock.py`; los filtros ffmpeg se afirman por construcción de string, no por ejecución (excepto fallback que ya patchea `subprocess.run`).
- No tocar `webapp/state.json`.

## 6. Fuera de alcance (otros sub-proyectos)
- **Scoring de viralidad + gate `brain_activity`** y el *enforcement* duro de los go/no-go (promesa-payoff, safe-zone reject, dead-air reject) → **Sub-proyecto 2** (`virality_scorer.py`). WS1/WS5 solo **exponen señales**; no bloquean publicación todavía.
- **Generación con Higgsfield** (Seedance 2.0, GPT Image 2 covers, ancla Soul) → **Sub-proyecto 3**.
- **Refactor profundo** para fusionar el régimen legacy `brand_style.py` con M12 → opcional/después; aquí solo se unifican los elementos que violan reglas (cover, lower-third, captions, loudness).

## 7. Riesgos / preguntas abiertas
- **Doble régimen de estilo:** rutear solo lo necesario por `SafeZone` evita un refactor grande pero deja deuda; aceptable para este sub-proyecto.
- **Timing de captions sin Whisper:** se mantiene la estimación por conteo de palabras; el word-by-word reveal usa esa estimación (suficiente para v1; alineación por audio = mejora futura).
- **Tipo de noticia para elegir gancho:** derivación heurística inicial (keywords/region_hits); si resulta pobre, se puede pedir al LLM que clasifique en la misma llamada.
- **`scene_count` fijo vs target:** con `scene_duration = target/scene_count`, escenas muy cortas (<3s) pueden degradar Seedance; clamp inferior de `scene_duration` y/o reducir `scene_count` cuando el target es bajo.

## 8. Rollout
- Cambios detrás de los defaults existentes (no romper runs en curso). El nuevo comportamiento de captions/Ken-Burns/duración aplica a runs nuevos.
- Sin flags nuevos obligatorios; los knobs viven en `VideoConfig`/canal (duración, loudness) para A/B por canal.
