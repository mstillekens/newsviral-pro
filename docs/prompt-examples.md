# Prompt Engineering — Ejemplos ANTES / DESPUÉS
**Fase 3 | 2026-05-19**

Cada sección muestra: prompt original que produce el sistema actual, problema detectado, y el output mejorado del nuevo builder para FLUX.2 Pro y Seedance 2.0.

---

## Preset: `aerial_drone`

### Escena: Puerto de Chiquilá, operativo federal

**FLUX — ANTES** *(generado por ScriptWriter / Claude Haiku):*
```
Aerial view of Chiquilá port, small wooden fishing boats lined up at dock, turquoise
Caribbean water, mangrove trees in background, several federal agents in dark tactical
vests examining boats and cargo, documents and inspection equipment visible on dock,
overcast tropical light, medium wide shot, documentary photojournalism, broadcast news
aesthetic, natural Mexican light, slightly desaturated grade, no text or logos in frame
```
**Problemas:**
- Sin shot type como primer token (FLUX prioriza el primer sustantivo/frase)
- "documents and inspection equipment visible on dock" → FLUX puede renderizar texto ilegible en documentos
- Sin especificación de cámara/lente
- Sin `negative_prompt` (FLUX.2 Pro lo acepta pero el sistema nunca lo pasa)
- "medium wide shot" y "Aerial view" son contradictorios

**FLUX — DESPUÉS** *(build_flux_prompt con preset aerial_drone):*
```
wide shot of Aerial view of Chiquilá port, small wooden fishing boats lined up at dock,
turquoise Caribbean water, mangrove trees in background, several federal agents in dark
tactical vests examining boats and cargo, overcast tropical light, wide angle 24mm equivalent,
low-altitude drone, harsh midday tropical sun or overcast flat light, aerial photojournalism,
satellite-like editorial clarity, deep depth of field, bird's eye view, no lens distortion
```
**Negative prompt** *(ahora siempre se pasa a la API):*
```
text, watermark, logo, signature, brand name, copyright notice, subtitle, caption,
speech bubble, blurry, out of focus, deformed hands, extra fingers, disfigured face,
unnatural skin texture, waxy skin, plastic look, duplicate body parts, warped background,
overexposed highlights, underexposed shadows, stock photo watermark, illustration, cartoon
```
**Mejoras:**
- Shot type explícito ("wide shot of") como primer token
- Eliminado "documents visible" → sin riesgo de texto renderizado
- Cámara especificada: "wide angle 24mm equivalent, low-altitude drone"
- Eliminada contradicción aerial/medium-wide
- `negative_prompt` siempre presente

---

**Seedance — ANTES:**
```
slow pan across the port from left to right, agents moving between boats conducting
inspections, handheld camera following officers, subtle zoom on cargo areas, natural
documentary pace, subtle handheld feel, grounded news-documentary style
```
**Problemas:**
- 3 movimientos de cámara simultáneos: "slow pan" + "handheld following" + "subtle zoom" → Seedance intenta ejecutarlos a la vez → warping
- "handheld camera following officers" implica tilt brusco que Seedance 2.0 exagera
- No distingue CAMERA MOVEMENT de SUBJECT MOTION

**Seedance — DESPUÉS** *(build_seedance_prompt con preset aerial_drone):*
```
low-altitude drone slow forward glide, agents moving between boats conducting inspections,
distant vehicles moving, ocean surface ripple, slow gliding aerial pace, aerial documentary realism
```
**Mejoras:**
- UN solo movimiento de cámara ("low-altitude drone slow forward glide")
- Sujeto con UNA acción ("agents moving between boats")
- Ambiente apropiado para la escena ("ocean surface ripple")
- Pacing explícito ("slow gliding aerial pace")
- Eliminados los 2 movimientos extra que causaban warping

---

## Preset: `newsroom` (anchor_open)

### Escena: Ancla Don Polibruh, apertura

**FLUX — ANTES:**
```
Mexican man in his early 40s, dark hair with grey on the sides, light beard, square
wireframe glasses, a black baseball cap pushed back, wearing a dark green polo shirt with
thin red trim and a small embroidered VOZ DEL PUEBLO logo on the chest, casual professional,
mid-shot, urban Mexican neighborhood background, leaning slightly forward with serious
expression, documentary photojournalism, broadcast news aesthetic, natural Mexican light,
slightly desaturated grade, no text or logos in frame
```
**Problemas:**
- "embroidered VOZ DEL PUEBLO logo on the chest" → FLUX.2 Pro intenta renderizar texto literal → artefactos de letras distorsionadas
- Shot type ("mid-shot") enterrado en el medio del prompt
- Sin especificación de lente (85mm para ancla vs 35mm para calle)
- `negative_prompt` ausente

**FLUX — DESPUÉS** *(build_flux_prompt preset newsroom, anchor_description inyectado):*
```
medium shot of Mexican man in his early 40s, dark hair with grey, light beard, square
wireframe glasses, black baseball cap, dark green polo shirt, 85mm telephoto lens,
tripod, slight telephoto compression, fluorescent studio lighting, controlled even
exposure, broadcast news photography, clean studio aesthetic, neutral color grade,
controlled depth of field
```
**Mejoras:**
- Shot type como primer token: "medium shot of"
- "VOZ DEL PUEBLO logo" eliminado → sin texto que FLUX intente renderizar
- 85mm telephoto especificado (correcto para talking head)
- Tripod explícito (coherente con newsroom)
- Negative prompt presente (bloquea logos, texto, deformaciones)

---

**Seedance — ANTES:**
```
anchor talking to camera, subtle head tilt to the left, both hands in conversational
gesture, eye contact with slight squint, leans back thoughtfully, subtle handheld feel,
grounded news-documentary style
```
**Problemas:**
- 4 acciones corporales simultáneas: tilt + hands gesture + squint + leans back
- Seedance 2.0 interpola todas → warping facial garantizado en segundos 4-8
- "leans back" puede alejar al ancla del frame si el encuadre es mid-shot

**Seedance — DESPUÉS** *(build_seedance_prompt preset newsroom):*
```
static lock-off with gentle drift, subtle natural gestures with right hand raised slightly,
background screens with subtle content change, formal composed pace,
broadcast studio realism, news production
```
**Mejoras:**
- Cámara estática: "static lock-off with gentle drift" → mínimo riesgo de warping
- UNA acción del sujeto: "right hand raised slightly"
- Ambiente coherente: "background screens with subtle content change"
- Pacing apropiado para newsroom: "formal composed pace"

---

## Preset: `street_reportage` (b-roll)

### Escena: Mercado 23 de Cancún

**FLUX — ANTES:**
```
Street vendor at Mercado 23 in Cancún selling fresh fruit, colorful awnings, morning
shoppers browsing, typical Mexican urban market scene, documentary photojournalism,
broadcast news aesthetic, natural Mexican light, slightly desaturated grade,
no text or logos in frame
```
**Problemas:**
- Sin shot type
- Sin lente ni mount de cámara
- Style suffix genérico (no específico de calle/mercado)
- Sin negative_prompt

**FLUX — DESPUÉS:**
```
medium wide shot of Street vendor at Mercado 23 in Cancún selling fresh fruit, colorful
awnings, morning shoppers browsing, typical Mexican urban market scene, 35mm lens,
handheld shoulder camera, slight tilt, mixed natural and urban ambient light,
harsh midday shadows, photorealistic street reportage, documentary photography,
selective focus on foreground subject, natural color palette
```
**Mejoras:**
- "medium wide shot" como primer token
- 35mm handheld: correcto para calle (vs 85mm en newsroom)
- Iluminación específica: "harsh midday shadows" (verosímil en mercado exterior)
- "selective focus on foreground subject" da profundidad narrativa

---

**Seedance — ANTES:**
```
handheld documentary sway following vendor as she arranges fruit on table, customers
passing in background, fast movement of vendor showing produce to customers, sudden
pan to show the busy market, natural documentary pace
```
**Problemas:**
- "fast movement" → prohibido, Seedance lo exagera
- "sudden pan" → movimiento brusco, causa corte visual
- Dos movimientos de cámara implícitos

**Seedance — DESPUÉS:**
```
handheld documentary sway following vendor as she arranges fruit on table, customers
passing in background, pedestrians passing at rear, natural walking documentary pace,
street reportage realism, handheld documentary
```
**Mejoras:**
- "fast movement" y "sudden pan" eliminados
- Un movimiento de cámara: "handheld documentary sway"
- Una acción de sujeto: "vendor as she arranges fruit"
- Ambiente de calle: "pedestrians passing at rear"

---

## Resumen de mejoras sistemáticas

| Dimensión | ANTES | DESPUÉS |
|-----------|-------|---------|
| Estructura FLUX | Flujo libre de cláusulas | `[SHOT TYPE] + content + camera + lighting + style + technical` |
| `negative_prompt` FLUX | Nunca enviado | Siempre enviado (400 chars) |
| Texto en prompts FLUX | "logo on chest", "documents visible" | Eliminados sistemáticamente |
| Cámara/lente FLUX | Ausente | Específico por preset (35mm calle, 85mm newsroom, 24mm drone) |
| Movimientos Seedance | 3-4 simultáneos | 1 movimiento de cámara + 1 acción de sujeto |
| Phrasing Seedance | Abstracto ("deliberate pace") | Verbos físicos + preset pacing literal |
| Buzzwords | "stunning", "award winning", etc. | Eliminados por `_strip_buzzwords()` |
| Longitud FLUX | Variable, puede truncarse | Cappada a 1800 chars con buffer |
| Longitud Seedance | Variable | Cappada a 350 chars (ventana efectiva del modelo) |
