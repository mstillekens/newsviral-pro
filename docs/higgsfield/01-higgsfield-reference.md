# Higgsfield AI — Referencia para pipeline de video vertical

Alcance: vertical 9:16, español, ancla de noticias + b-roll + narración
(TikTok/Reels/Shorts). IDs/enums/costos verificados contra el **CLI autenticado**
(`higgsfield model list/get/cost`, 2026-06-02, cuenta `hola@walabi.ai`, plan ultra).
El CLI es la **fuente autoritativa**; `docs.higgsfield.ai` describe una API REST/SDK
separada con slugs distintos — no mezclar. `[?]` = no verificado.

## Hechos transversales

- **Facturación solo en éxito**: jobs fallidos y NSFW se **auto-reembolsan**. Esto
  des-arma el bug conocido de Seedance fail-fast: un fast-fail cuesta 0 créditos.
- **Retención de outputs ≥7 días** — descargar artefactos de inmediato; las URLs de
  Higgsfield no son almacenamiento durable.
- **`higgsfield generate cost <jst> [params]`** devuelve estimación de créditos
  **sin gastar** → pre-flight budget gate. Imagen = costo plano por llamada; video
  escala con duración × resolución.
- Ratio crédito→USD **no** expuesto por CLI/docs `[?]` — derivar del billing del plan.

## A. Catálogo de modelos para video de noticias

`job_set_type` = el `--model` exacto. Costos = salida real de `generate cost` a 9:16.

| Modelo | job_set_type | Tipo | Mejor para | Params clave (9:16) | Ref img? | Audio? | Costo (medido) |
|---|---|---|---|---|---|---|---|
| **Seedance 2.0** | `seedance_2_0` | video | **b-roll cinemático, image-to-video** (motor principal) | `duration` int (def 5), `aspect_ratio`{auto,16:9,**9:16**,4:3,3:4,1:1,21:9}, `resolution`{480p,720p,1080p}, `mode`{std,fast}, `genre`{auto,action,horror,comedy,noir,drama,epic} | opcional (`--image`/`--start-image`/`--end-image`) | solo `--audio` ref (lipsync), **sin TTS nativo** | **22.5** @720p/5s; **90** @1080p/10s |
| **Marketing Studio Video** | `marketing_studio_video` | video | **ancla que habla** (avatar reusable + audio) | `mode`{ugc,ugc_how_to,ugc_unboxing,product_showcase,product_review,tv_spot,wild_card,ugc_virtual_try_on,virtual_try_on}, `duration` int≥4 (def 15), `aspect_ratio`{…,**9:16**}, `resolution`{480p,720p,1080p}, **`generate_audio` bool**, `avatars[]`, `hook_id`, `setting_id` | avatar opcional | **sí (`--generate-audio true`)** | **75** @720p/15s |
| **Kling 3.0** | `kling3_0` | video | b-roll barato / single-plane / img2video | `duration` int (def 5), `aspect_ratio`{16:9,**9:16**,1:1}, `mode`{pro,std,4k}, **`sound`{on,off}** | opcional (start/end) | **sí (`sound on`)** | **10** @5s |
| **Veo 3.1 Lite** | `veo3_1_lite` | video | volumen rápido/barato | `duration`{4,6,8}, `aspect_ratio`{16:9,**9:16**,auto}, `generate_audio` bool | opcional (single) | sí | **8** @8s |
| Veo 3.1 | `veo3_1` | video | Veo mayor fidelidad | `duration`{4,6,8}, `aspect_ratio`{16:9,**9:16**}, `model`{veo-3-1-preview,veo-3-1-fast}, `quality`{basic,high,ultra}, `input_image` | opcional (single) | `[?]` sin flag audio | n/m |
| Cinematic Studio 3.0 | `cinematic_studio_3_0` | video | film-look premium | consultar schema | — | — | n/m |
| Minimax Hailuo | `minimax_hailuo` | video | barato, física fuerte, **sin audio** | — | — | no | n/m |
| **GPT Image 2** | `gpt_image_2` | imagen | **covers/thumbnails, texto en imagen, lower-thirds** | `aspect_ratio`{1:1,4:3,3:4,16:9,**9:16**,3:2,2:3}, `resolution`{1k,2k,4k}, `quality`{low,medium,high}, `batch_size` | opcional | n/a | **7** @2k |
| **Nano Banana Pro** | `nano_banana_2` | imagen | **stills de ancla / character / reference-driven** | `aspect_ratio`{auto,…,**9:16**,…}, `resolution`{1k,2k,4k}, **`input_images[]`** (multi-ref) | opcional, multi | n/a | **2** @2k |
| Nano Banana 2 (flash) | `nano_banana_flash` | imagen | Nano más rápido/barato | ratios sin `auto`, `resolution`{1k,2k,4k} def 1k, `medias[]` | opcional | n/a | n/m |
| **Soul V2** | `text2image_soul_v2` | imagen | **stills de ancla con Soul** (`--soul-id`) | `aspect_ratio`{1:1,16:9,**9:16**,4:3,3:4,3:2,2:3}, `quality`{1.5k,2k}, `custom_reference_id` | Soul id o `--image` | n/a | **0.12** @2k |
| **Soul Cinematic** | `soul_cinematic` | imagen | stills cinemáticos con Soul | + `21:9`; `quality`{1.5k,2k} | Soul id o `--image` | n/a | **0.12** @2k |
| Soul Location | `soul_location` | imagen | **entornos/establishing plates** (best-in-class) | prompt-only, sin media ni quality | no | n/a | n/m |
| **Virality Predictor** | `brain_activity` | texto | **gate pre-publicación** (§F) | `medias[]` = exactamente 1 video (req); **sin `--prompt`** | video in | texto out | no medible vía `cost` |

**Recomendación por rol:**
- **b-roll cinemático 9:16** → Seedance 2.0 `--aspect_ratio 9:16 --mode std`. Volumen barato → Kling 3.0 / Veo 3.1 Lite.
- **animar un still** (og:image/foto scrapeada) → Seedance 2.0 `--start-image` (más movimiento) o Kling 3.0 (más barato).
- **ancla que habla** → Marketing Studio `tv_spot` + avatar custom + `--generate-audio true`, **o** Seedance `--start-image headshot --audio narracion.mp3` (lipsync a tu propio TTS — conserva tu stack).
- **cover/thumbnail** → GPT Image 2 (mejor texto en español) a `9:16 2k`.
- **rápido/barato** → Veo 3.1 Lite (8 cr/8s) o Kling 3.0 (10 cr/5s).

## B. Seedance 2.0 a fondo (modelo de video principal)

- `prompt` **requerido**; `aspect_ratio` def `16:9`, **`9:16` soportado**; `duration` int **def 5, sin enum** (banda validada 4–15s, "12s válido"; máximo duro no enumerado `[?]` — sondear con `generate cost`); `resolution`{480p,720p,1080p} def 720p; `mode`{std,fast}; `genre`{auto,action,horror,comedy,noir,drama,epic}.
- **Image-to-video:** `--image` (ref), **`--start-image`** (primer frame), **`--end-image`** (último frame) → soporte completo start/end. También `--video` y `--audio`.
- **Audio:** **sin TTS nativo / sin `--generate-audio`** (pasarlo → error `Unknown params`). Es el **único** modelo que acepta **`--audio` reference** (mp3/wav/m4a/ogg) para **lipsync / sync de soundtrack**. Ruta ancla-que-habla: generar/animar el frame del ancla + pasar tu narración por `--audio` → Seedance hace lipsync.
- **Multi-shot:** sí — SOTA para multi-shot, identidad consistente, motion-heavy. Bueno para un segmento de noticia multi-beat en una llamada.
- Costo escala fuerte con res×duración: **22.5 cr** (720p/5s) → **90 cr** (1080p/10s). Para volumen, **720p**; reservar 1080p para historias hero.
- Reemplaza tu ruta actual Seedance/Replicate. Mismo riesgo de moderación fail-fast, pero **fast-fails auto-reembolsan** + `--mode fast` + slate fallback (ya en repo) lo mitigan.

## C. Marketing Studio — ancla recurrente

CLI: `higgsfield marketing-studio` (alias `ms`). Modelos `marketing_studio_video`, `marketing_studio_image`.

- **avatars** — cara presentadora. `preset` (curados: `avatars list`) o **`custom`** (`avatars create --name "Ancla" --image <upload_id> --image-url <cloudfront_url>`; `--image-url` requerido, sale de `upload create --json | jq -r .url`). **Para un ancla de marca recurrente: crear UN avatar custom una vez y reusar su id.** Pasar como JSON: `--avatars @avatars.json` con `[{"id":"<id>","type":"custom"}]`.
- **hooks** (`--hook_id`) — **ángulos de apertura reusables** (mapea a "gancho de noticia"). El prompt del hook se **antepone** a `--prompt`. `hooks list [--search] --json`.
- **settings** (`--setting_id`) — escena/entorno reusable (p. ej. "news desk").
- products/webproducts/ad-references/brand-kits/dtc-ads = comercio, **no para noticias**.

**Modos y dónde aplican hook/setting:**

| modo | hook/setting | uso noticias |
|---|---|---|
| `ugc` (def) | ✅ | reportero callejero / casual |
| `ugc_how_to` | ✅ | explainer |
| `product_review` | ✅ | segmento de opinión/análisis |
| **`tv_spot`** | ❌ | **ancla estilo broadcast (lo más "noticiero")** |
| `wild_card` | ❌ | experimental |

Params para una noticia: `--mode tv_spot` (o `ugc` si quieres hooks), `--aspect_ratio 9:16`, `--resolution 720p`, **`--generate-audio true`** (esto da el ancla con voz), `--duration 15`, `--avatars @file.json`. **No** pasar `--hook_id`/`--setting_id` con `tv_spot`/`wild_card`/`product_showcase`/`virtual_try_on`. `--wait-timeout 30m` para runs largos.

⚠️ **Control de idioma del audio generado no es param expuesto** `[?]` — para garantizar español + tu guion/voz exactos, preferir la ruta **Seedance `--audio` lipsync** con tu TTS; usar Marketing Studio cuando quieras que Higgsfield sintetice presentador+voz y toleres su TTS.

## D. Soul ID — ancla consistente

CLI: `higgsfield soul-id`. Flujo:
1. **Inputs:** **5–20 fotos** de cara (`--image` repetible). Ángulos/luz variados; 1 cara por foto; bien iluminadas; sin grupos ni filtros pesados.
2. **Entrenar:** `--soul-2` (imagen, default) o `--soul-cinematic` (cinemático).
   ```bash
   higgsfield soul-id create --name Ancla --soul-2 --image p1.jpg --image p2.jpg --image p3.jpg --image p4.jpg --image p5.jpg
   ```
3. **Esperar:** `higgsfield soul-id wait <id>` (silencioso, def 30m). `soul-id list/get`.
4. **Usar:** devuelve **reference id** → `--soul-id <id>` en:
   - `text2image_soul_v2` (stills, **0.12 cr** c/u) — ideal para volumen de frames de ancla.
   - `soul_cinematic` (stills cinemáticos, **0.12 cr**).
   Luego animar esos stills con Seedance 2.0 `--start-image`.

Costo/tiempo de entrenamiento no expuestos por CLI `[?]`. Requiere plan Basic+ (ultra califica). **`--soul-id` NO lo aceptan Seedance/Kling/Veo** directo; puente vía `--start-image`.

## E. Prompt engineering (de los docs)

- **Estructura:** Sujeto + entorno + estilo. Añadir **cámara** (lente 35/85mm, ángulo, motion dolly-in/tracking), **luz** (rim, neon, backlight), **medio/estilo** (photograph, cinematic, 3D).
- **Longitud:** **bajo ~200 tokens.** Prompts largos distorsionan. Concreto/sensorial > verboso.
- **Image-to-video:** `--start-image` ancla el frame; **el prompt describe SOLO MOVIMIENTO — no re-describir el frame estático.** Verbos (zooms in, dollies left, slow push, whip pan) + movimiento del sujeto. Marcar ritmo ("slowly/quickly"), nombrar movimientos de cámara, atmósfera (viento, luces parpadeando).
- **Aspect** vía `--aspect_ratio`, no en prosa.
- **Safety (fallos terminales, 0 cargo):** sin figuras públicas reales, sin contenido sexual, sin marcas/personajes → `nsfw`/`ip_detected`. **Para noticias:** nombrar/mostrar políticos reales o logos puede disparar moderación. Usar tu `political_filter` + descriptores genéricos ("un funcionario", no el nombre).

## F. Virality Predictor (`brain_activity`) — el gate

Video-in / texto-out (aparece bajo `text`; rutear por intención, no por output).

- **Invocar:** `higgsfield generate create brain_activity --video ./clip.mp4 --wait` (`--json` para máquina). `medias[]` = **un** video, **requerido**; **sin `--prompt`**.
- **Límites de input:** caps de formato/duración **no documentados** `[?]` — alimentar el MP4 final (15–90s vertical debería ir bien; validar empíricamente).
- **Campos de salida y significado:**
  - **Overall** /100 — proxy global de atención/viralidad.
  - **Peak hook** — momento más fuerte como **% en segundo N** (p. ej. "49% at 1s") → dice si el gancho cae en el primer segundo crítico.
  - **Sustain** /100 — qué tan bien se sostiene la atención tras el gancho (proxy de retención).
  - **Regiones** (proxies neuro-corticales): **Visual, Auditory, Language, Attention** (más alto = mejor) y **Default-Mode** (más alto = más mind-wandering → **más bajo es mejor**).
  - **Strongest/weakest region** + **Open report URL**.
- **Interpretación go/no-go:**
  - Gate en **Peak hook en seg 0–1** (debe ser alto) — primer segundo débil = re-cortar apertura.
  - Gate en **Sustain** (retención) y **Overall**.
  - **Default-Mode alto** = riesgo distracción → apretar ritmo.
  - Preferir Visual+Auditory+Language+Attention altos.
- **Costo:** no medible vía `generate cost` (requiere media), no en docs `[?]` — medir una vez en run real; fallos reembolsan.
- **Colocación:** correr sobre el **MP4 compuesto final** (post-FFmpeg/masthead/loudnorm), antes de publicar. Auto-rechazar bajo umbrales; exponer report URL en la vista Videos.

## G. Media inputs & params

- **Uploads:** cada flag de media acepta **path local (auto-upload)** o **UUID** (de `higgsfield upload create`, o un **job id previo** — encadenable). Tipo por extensión: imagen png/jpg/jpeg/webp/gif; video mp4/mov/webm; audio mp3/wav/m4a/ogg.
- **Flags → modelos:** `--image` (mayoría img, `seedance_2_0`, `veo3`, `marketing_studio_video`); `--start-image` (`kling3_0`,`kling2_6`,`veo3_1`,`seedance_2_0`,`marketing_studio_video`); `--end-image` (`kling3_0`,`seedance_2_0`,`marketing_studio_video`); `--video` (`seedance_2_0`,`brain_activity`); `--audio` (`seedance_2_0` solo).
- **Multi-imagen:** repetir `--image` (Nano Banana). Modelos de un-solo-ref (`veo3_1`,`kling2_6`,`veo3`) rechazan imágenes extra.
- **9:16 confirmado** en todos los que necesitas.
- **Resolución:** imágenes {1k,2k,4k}; video Seedance/MS {480p,720p,1080p}; Soul usa `quality`{1.5k,2k} (mapea a 720p/1080p).
- **Arrays** (`--avatars`,`--product_ids`) van como **`@/path/file.json`**, no UUID pelado.
- Inspeccionar: `higgsfield model get <jst> --json`.

## H. Costos / límites

- **Medidos (9:16):** Seedance 2.0 22.5(720p/5s)/90(1080p/10s); MS Video 75(720p/15s); Kling 3.0 10(5s); Veo 3.1 Lite 8(8s); GPT Image 2 7(2k); Nano Banana Pro 2(2k); Soul V2/Cinematic 0.12(2k).
- **Pre-flight:** `higgsfield generate cost <jst> [params]` antes de cada run pagado; cablear al spend tracker del webapp.
- **Seguridad de billing:** fallos y NSFW **auto-reembolsan**.
- **Rate limits:** por plan, **no publicados** `[?]`. Serializar llamadas (reusar la cola del worker).
- **Timeouts:** `--wait` bloquea; `--wait-timeout 30m` para video/ad/Soul largos.
- **Retención:** outputs purgados a **≥7 días** — descargar a `logs/runs/<ts>/`.

## I. Gotchas

- **Seedance fail-fast / moderación** (bug conocido): persiste, pero **fast-fails cuestan 0 (auto-refund)**. Mitigar con `--mode fast`, prompts neutrales sin IP (no políticos nombrados, no logos), slate fallback por escena. Status fallido es terminal — detectar y caer a fallback, no reintentar a ciegas.
- **No pasar `--generate-audio` a Seedance** (`Unknown params`). Usar `--audio` ref, o Marketing Studio / Kling (`sound on`) / Veo Lite (`generate_audio`) para audio sintético.
- **Aliases engañosos:** "GPT Image 2" = `gpt_image_2` **y** `imagegen_2_0`; **display "Nano Banana 2" = `nano_banana_flash`** mientras **`nano_banana_2` = "Nano Banana Pro"**. Siempre llavear por **`job_set_type`**. Veo: `veo3_1_lite` (tiene `generate_audio`) ≠ `veo3_1` (tiene `quality` + `input_image`, sin audio).
- **Arrays** `--avatars`/`--product_ids` = `@file.json`; UUID pelado falla.
- **Avatar custom:** `--image-url` (cloudfront) requerido junto al `--image` id.
- **`--soul-id`** solo en modelos Soul imagen; puente a video vía `--start-image`.
- **Errores explícitos:** `Invalid values: aspect_ratio=… (allowed: …)`, `Unknown params: …`, `Missing required params: …`, `Session expired` → `higgsfield auth login`.
- **Web API ≠ CLI:** `docs.higgsfield.ai` = REST/SDK separado con slugs distintos (`bytedance/seedance/v1/pro/image-to-video`, key-auth). Si algún día integras la REST API en vez de shellear el CLI, **re-derivar todo**.

## No verificado (medir/confirmar)

Máximo de duración de Seedance; ratio crédito→USD; costo/tiempo de entrenamiento Soul; caps de input y costo del Virality Predictor; control de idioma del audio en Marketing Studio; rate limits publicados; si `veo3_1` (no-Lite) emite audio.
