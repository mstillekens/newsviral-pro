# Auditoría del flujo de imágenes y video — NewsViral PRO
**Fecha:** 2026-05-19 | **Fase:** 1 de 7 | **Autor:** Claude (auditoría automática)

---

## 1. Diagrama del flujo actual

```mermaid
flowchart TD
    A[Google News RSS] -->|feedparser| B[NewsItem]
    B -->|MIN_SCORE=60| C{Dashboard\nusuario decide}
    C -->|clic Generar| D[run_video_pipeline\nserver.py:249]

    D --> E[ScriptWriter.write\nClaude Haiku 4.5]
    E -->|JSON: imagen_prompt\nmotion_prompt\naudio_script| F[script.scenes dict]

    F --> G{3 rutas de imagen\npor escena}

    G -->|escena 1 y N\nanchor_camera| H["_inject_anchor_portrait\nmanifest.json URL\nReplicate CDN expirable"]
    G -->|escena 2 SOLAMENTE\nsi og:image encontrada| I["news_image_finder\nog:image scrapeada\nSIN validación de calidad"]
    G -->|resto de escenas\no si og:image falla| J["FLUX.2 Pro\ntext-to-image\nURL efímera CDN"]

    H -->|anchor_portrait_url\npasa validación HEAD hoy| K{generate_image_url_batch}
    I -->|reference_image_url\ncontrol_image de canny| L["FLUX Canny Pro\npreserva composición\nde foto real"]
    J --> K
    L -->|URL CDN sin download| K

    K -->|lista de URLs en memoria\nNO SE DESCARGA NADA\nNO HAY GATE| M["Seedance 2.0\nimage-to-video\n$0.64–$0.80/escena"]

    M -->|mp4 local| N[generate_video_batch]
    N --> O[VideoCompositor\nFFmpeg concat]
    O --> P[video_viral.mp4]

    style H fill:#ff9,stroke:#c90
    style I fill:#f88,stroke:#c00
    style K fill:#f88,stroke:#c00
    style M fill:#f44,stroke:#900
```

**Leyenda:**
- 🟥 Rojo: punto de fallo crítico / sin gate
- 🟡 Amarillo: riesgo latente (URL expirable)
- Sin color: flujo normal

---

## 2. Tabla de origen de imágenes por escena

| Scene | Modo | Ruta de imagen | Validación hoy | Calidad observada |
|-------|------|---------------|----------------|-------------------|
| escena_1 | anchor_camera | `anchor_portraits/manifest.json` → URL CDN Replicate | HEAD request (añadido ayer) | Buena si el portrait es fresco. Falla silenciosa si expiró antes del fix. |
| escena_2 | anchor_camera | og:image → FLUX Canny Pro como `control_image` | **NINGUNA** en la og:image. Canny falla → fallback a texto. | Variable: puede propagar logos, texto, blur de la og:image al output de Canny. |
| escena_2 | anchor_camera | DuckDuckGo fallback si og:image falla | **NINGUNA** | Primera imagen que devuelve DDG, sin verificar resolución, derechos, contenido. |
| escena_3 | anchor_camera | `anchor_portraits/manifest.json` → URL CDN | HEAD request | Igual que escena_1. |
| escenas medias (>3 escenas) | cualquier modo | FLUX.2 Pro text-to-image | **NINGUNA** | Depende enteramente de la calidad del `imagen_prompt` generado por Claude Haiku. |
| todas | voiceover_only | FLUX.2 Pro text-to-image | **NINGUNA** | Ídem. |
| cover | cualquier modo | FLUX.2 Pro separado en `cover_generator.py` | **NINGUNA** | Parámetros distintos, mismo problema. |

**Ruta crítica en `enable_video=True`:** las imágenes NUNCA se descargan a disco en esta ruta.
`generate_image_url_batch()` devuelve URLs en memoria → se pasan directamente a `generate_video_batch()`.
`SceneState.image_output_path` queda como `null` en state.json para todos los jobs procesados con video.

La única excepción es la ruta `enable_video=False` (`generate_image_batch()`) que sí descarga a `replicate_outputs/img_N.jpg` — pero esa ruta no usa Seedance, es el modo "solo imágenes".

---

## 3. Análisis de 5 prompts FLUX actuales

Los prompts de FLUX son generados por Claude Haiku a partir del `_ANCHOR_CAMERA_SYSTEM` template. Los `imagen_prompt` se concatenan con `style_flux_suffix` de `brand_style.STYLE_VARIANTS`.

### FLUX-1: Escena ancla (escena_1, job 85b44f1a5e, style=documentary)
```
Mexican man in his early 40s, dark hair with grey on the sides, light beard, square wireframe
glasses, a black baseball cap pushed back, wearing a dark green polo shirt with thin red trim
and a small embroidered VOZ DEL PUEBLO logo on the chest, casual professional, mid-shot, urban
Mexican neighborhood background, leaning slightly forward with serious expression, documentary
photojournalism, broadcast news aesthetic, natural Mexican light, slightly desaturated grade,
no text or logos in frame
```
**Crítica:**
- ✅ SUBJECT detallado (ropa, rasgos físicos, postura)
- ✅ Estilo y luz especificados
- ❌ Sin SHOT TYPE explícito ("mid-shot" está enterrado, no es el primer token)
- ❌ Sin CAMERA/LENS información ("35mm", "handheld", etc.)
- ❌ Pide "no text or logos in frame" pero no hay `negative_prompt` separado en FLUX.2 Pro
- ❌ "VOZ DEL PUEBLO logo on the chest" puede interpretarse como texto que FLUX intenta renderizar
- ❌ Sin indicación de aspect ratio en el prompt (solo se pasa como parámetro)

### FLUX-2: Escena evento (escena_2, job 85b44f1a5e, style=documentary)
```
Aerial view of Chiquilá port, small wooden fishing boats lined up at dock, turquoise Caribbean
water, mangrove trees in background, several federal agents in dark tactical vests examining
boats and cargo, documents and inspection equipment visible on dock, overcast tropical light,
medium wide shot, documentary photojournalism, broadcast news aesthetic, natural Mexican light,
slightly desaturated grade, no text or logos in frame
```
**Crítica:**
- ✅ Ubicación específica (Chiquilá, Quintana Roo)
- ✅ Elementos visuales concretos (agentes, barcos, equipo)
- ✅ Iluminación descrita
- ❌ "documents and inspection equipment visible" → FLUX puede renderizar texto ilegible en documentos
- ❌ Sin `negative_prompt` en FLUX.2 Pro (no soporta el campo en la implementación actual)
- ❌ Esta escena llega a FLUX Canny Pro con la og:image como control_image — el prompt ignora que la og:image puede ser de calidad diferente
- ❌ "Aerial view" + "medium wide shot" es contradictorio

### FLUX-3: Escena ancla cierre (escena_3, job 85b44f1a5e, style=documentary)
```
[misma descripción visual del ancla que escena_1]
```
**Crítica:**
- ❌ Prompt idéntico a escena_1. FLUX producirá una imagen diferente (no determinista) del mismo ancla → inconsistencia visual entre apertura y cierre
- ❌ Si el anchor portrait del manifest expiró, FLUX genera el ancla desde cero → cara diferente cada vez
- ❌ No hay seed para reproducibilidad

### FLUX-4: Prompt caricatura típico (style=caricature)
```
[SUBJECT], political cartoon caricature, mexican editorial illustration style, bold ink lines,
flat saturated colors, exaggerated facial features, satirical newspaper aesthetic, no text or
speech bubbles in frame, 2D illustration only
```
**Crítica:**
- ❌ "2D illustration only" en FLUX.2 Pro produce resultados inconsistentes — el modelo prefiere fotorrealismo entrenado
- ❌ Para estilo cartoon, Seedance no sabe "mantener" el estilo cartoon entre frames → drift visual garantizado
- ❌ Sin referencia a la ubicación o evento de la noticia en el suffix del estilo → el suffix sobreescribe el contexto del prompt

### FLUX-5: Prompt cover (cover_generator.py)
```
vertical portrait 9:16, [anchor.visual_description], looking directly at camera with intense
expression, clean background suggesting [news_item.title[:60]], [style.flux_suffix], no text
no watermarks, TikTok thumbnail composition, scroll-stopping
```
**Crítica:**
- ❌ `news_item.title[:60]` en el prompt como "background suggesting" produce texto literal dentro del prompt que FLUX puede intentar renderizar
- ❌ "scroll-stopping" es exactamente el tipo de buzzword vacío que no mejora el output
- ❌ "TikTok thumbnail composition" no es una instrucción visual procesable
- ❌ Concatenar `style.flux_suffix` (que ya tiene instrucciones de estilo) con instrucciones contradictorias de cover produce tensión semántica

---

## 4. Análisis de 5 prompts Seedance actuales

### Seedance-1: Escena ancla apertura (escena_1, style=documentary)
```
anchor talking to camera, subtle natural gestures with right hand raised slightly, slight
forward lean, direct eye contact, measured deliberate pace, subtle handheld feel, grounded
news-documentary style
```
**Crítica:**
- ✅ Movimiento de sujeto concreto
- ✅ Camera style especificado ("handheld")
- ❌ Sin separación explícita de CAMERA MOVEMENT vs SUBJECT MOTION — Seedance puede interpretar "anchor talking to camera" como instrucción de cámara
- ❌ "measured deliberate pace" es abstracto — Seedance necesita verbos físicos
- ❌ No describe qué hace el ENTORNO (fondo estático vs dinámico)
- ❌ "subtle handheld feel" puede producir shake excesivo en Seedance 2.0 (más sensible al motion del 1-Pro)

### Seedance-2: Escena evento (escena_2, style=documentary)
```
slow pan across the port from left to right, agents moving between boats conducting
inspections, handheld camera following officers, subtle zoom on cargo areas, natural
documentary pace, subtle handheld feel, grounded news-documentary style
```
**Crítica:**
- ✅ Camera movement explícito ("slow pan left to right")
- ✅ Sujeto con acción concreta
- ❌ Pide DOS movimientos de cámara simultáneos: "pan across" + "handheld following" + "subtle zoom" → Seedance interpreta todos al mismo tiempo, produce morfing
- ❌ "handheld following officers" implica movimiento brusco que Seedance 2.0 exagera
- ❌ Ninguna indicación de duración objetivo vs duración solicitada (8s para una sola inspección)

### Seedance-3: Escena ancla cierre (escena_3, style=documentary)
```
anchor talking to camera, subtle head tilt to the left, both hands in conversational gesture,
eye contact with slight squint, leans back thoughtfully, subtle handheld feel, grounded
news-documentary style
```
**Crítica:**
- ❌ Múltiples acciones corporales simultáneas: tilt + hands + squint + lean back → Seedance intenta interpolar todo, produce warping facial
- ❌ "leans back thoughtfully" puede alejar el ancla del frame si la imagen base lo muestra en primer plano

### Seedance-4: Sufijo caricatura (style=caricature, todas las escenas)
```
subtle 2D animation: light parallax on background, paper cut-out feel, minimal motion,
maintain bold ink line style throughout
```
**Crítica:**
- ❌ "maintain bold ink line style throughout" es una instrucción de coherencia estilística que Seedance no puede cumplir — el modelo anima pixels, no preserva estilos de ilustración
- ❌ "paper cut-out feel" + "light parallax" pueden contradecirse con el motion de la escena principal
- ❌ Esta instrucción SE AÑADE a los prompts de escena específicos, creando prompts Seedance con >200 tokens que exceden el contexto óptimo del modelo

### Seedance-5: Fallback de emergencia (línea 389, orchestrator)
```
subtle camera push-in, natural light
```
**Crítica:**
- ❌ Este fallback se activa cuando `motion_prompt` está vacío — puede ocurrir en modo `voiceover_only` con scenes generadas por la versión antigua del ScriptWriter
- ❌ "natural light" no es una instrucción de movimiento, contamina el espacio semántico
- ❌ Sin especificación de duración ni pacing → Seedance elige duración agressiva

---

## 5. Hardcodes detectados (path:línea)

| Valor hardcodeado | Archivo | Línea | Impacto |
|-------------------|---------|-------|---------|
| `prompt[:500]` — truncación FLUX | `replicate_orchestrator.py` | 228, 240 | Prompts largos se cortan silenciosamente |
| `neg[:500]` — truncación negative | `replicate_orchestrator.py` | 235, 402 | El negative prompt se trunca sin aviso |
| `motion_prompt[:500]` — truncación Seedance | `replicate_orchestrator.py` | 389 | Igual |
| `"guidance": 30` — FLUX Canny | `replicate_orchestrator.py` | 230 | No configurable, no documentado por qué 30 |
| `"steps": 50` — FLUX Canny | `replicate_orchestrator.py` | 231 | Idem |
| `"output_format": "jpg"` | `replicate_orchestrator.py` | 232, 242 | WEBP sería 30% más pequeño/rápido |
| `"output_quality": 90` | `replicate_orchestrator.py` | 243 | Implica 90% JPEG — artefactos en texto |
| `"safety_tolerance": 3` | `replicate_orchestrator.py` | 244 | Por qué 3 y no 2 (default) |
| `video_duration: int = 8` | `replicate_orchestrator.py` | 99 | Default en ReplicateConfig |
| `video_resolution: str = "1080p"` | `replicate_orchestrator.py` | 100 | No ajustable desde UI |
| `"escena_2"` — única escena con referencia | `webapp/server.py` | 352 | Solo se enriquece escena 2, aunque haya 5-8 escenas |
| `ref.url` directo sin validar | `webapp/server.py` | 357 | og:image va a Canny sin HEAD check, sin quality check |
| `item.title[:60]` en cover prompt | `cover_generator.py` | (ver archivo) | Texto del titular puede causar render de texto en imagen |
| `words_per_scene = 30/20` | `script_writer.py` | 371-375 | Solo dos valores según duración, no interpolado |
| `max_results=5` DDG | `image_search.py` | 44 | Toma el primer resultado de 5, sin ranking de calidad |
| `img_{index+1}.jpg` — nombre plano | `replicate_orchestrator.py` | 288 | Sin job_id en el nombre → colisiones entre jobs concurrentes |

---

## 6. Los 5 fallos más graves del sistema actual

### Fallo-1 — CERO GATE entre FLUX y Seedance (CRÍTICO, $$$)
**Evidencia:** `replicate_orchestrator.py:917-922`
```python
image_urls = await self.generate_image_url_batch(...)   # devuelve URLs en memoria
videos = await self.generate_video_batch(image_urls, motion_prompts)  # ← llama Seedance inmediatamente
```
La imagen generada por FLUX nunca toca disco en el path `enable_video=True`. El usuario no puede verla, aprobarla ni rechazarla. Una og:image con logo de Google va directo a Seedance a $0.64–$0.80 el clip.

### Fallo-2 — og:image scrappeada sin validación va a FLUX Canny como control_image (CRÍTICO)
**Evidencia:** `webapp/server.py:353-357`
```python
ref = await asyncio.to_thread(find_reference_image_with_fallback, item.url, item.title)
if ref:
    prompts["escena_2"]["reference_image_url"] = ref.url  # ← sin HEAD, sin quality check
```
La primera imagen que encuentra el scraper (og:image o primer resultado DDG) se inyecta directamente. No se verifica: resolución, blur, presencia de texto, logos, derechos, ni siquiera si la URL responde. Si FLUX Canny falla (línea 273), hay fallback a texto-only pero la imagen original está ya "contaminando" el slot.

### Fallo-3 — FLUX.2 Pro no recibe `negative_prompt` nunca (IMPORTANTE)
**Evidencia:** `replicate_orchestrator.py:237-244`
```python
# flux-2-pro: no guidance/steps params — aspect_ratio + output_format only
inputs = {
    "prompt": prompt[:500],
    "aspect_ratio": flux_aspect,
    "output_format": "jpg",
    "output_quality": 90,
    "safety_tolerance": 3,
    # ← negative_prompt AUSENTE
}
```
FLUX.2 Pro SÍ acepta `negative_prompt` (verificado en API de Replicate). El `DEFAULT_NEGATIVE_VISUAL_PROMPT` definido en línea 43 nunca se pasa a FLUX text-to-image, solo a FLUX Canny. Resultado: FLUX produce imágenes con texto, logos, artefactos que podrían bloquearse con el negative ya definido.

### Fallo-4 — `SceneState.image_output_path` siempre `null` en producción (IMPORTANTE)
**Evidencia:** state.json job `85b44f1a5e` — todos los campos `image_output_path: null`. Confirmado en código: `orchestrate_parallel()` en path `enable_video=True` asigna `images: Dict[str, str] = {}` vacío (línea 923). La función `_save_regen` (server.py:1252) sí escribe `image_output_path` cuando se regenera una escena individual, pero el pipeline completo no lo hace.
Consecuencia: no hay manera de mostrar en el dashboard la imagen que usó Seedance para ningún video generado.

### Fallo-5 — Prompts Seedance piden múltiples movimientos simultáneos (IMPORTANTE)
**Evidencia:** prompts extraídos de state.json (ver sección 4). Seedance 2.0 es significativamente más sensible al motion que la v1 — prompts con 3+ acciones físicas simultáneas ("head tilt + hands gesture + leans back") producen warping facial en 8s de clip. El template en `_ANCHOR_CAMERA_SYSTEM` (línea 65) no pone límite a cuántas acciones puede pedir Claude en un `motion_prompt`.

---

## 7. Resumen ejecutivo para gate

**Flujo en 5 líneas:**
1. Usuario hace clic → Claude Haiku genera guion con `imagen_prompt` y `motion_prompt` por escena.
2. Para escenas ancla: se usa URL cacheada del portrait (Replicate CDN). Para escena 2: se scrappea og:image sin validar. Para resto: FLUX.2 Pro text-to-image.
3. FLUX genera una URL CDN efímera — **nunca se descarga, nunca se valida, nunca se muestra al usuario**.
4. Esa URL se pasa directamente a Seedance 2.0 que genera video a ~$0.64–$0.80/escena.
5. El video se compone y aparece en dashboard. Si la imagen base era basura, el video es basura.

**Costo de un video de 3 escenas con Seedance 2.0:** ~$1.92–$2.40 solo en video, más ~$0.11 en FLUX, más ~$0.06 en TTS = ~**$2.09–$2.57 por video sin ningún gate de calidad**.

**Archivos a NO modificar en Fase 1:** ninguno (fase de solo lectura). ✅
