# Playbook de viralidad — Shorts de noticias AI (QRoo/MX, español)

Reglas codificables para `script_writer.py`, `video_compositor.py`, `brand_style.py`
y el nuevo `virality_scorer.py`. Flags de confianza: **[E]** evidencia (estudio/dato/
doc primario), **[I]** consenso de la industria, **[F]** folklore/evidencia débil.

## 0. Reconciliación crítica (leer primero)

- **El manual de MrBeast es LONG-FORM** (prom. 13m37s), no shorts [E]. Su arquitectura
  minuto-a-minuto NO aplica a 25s. Lo que **transfiere** es la *filosofía*: front-load
  lo mejor, matar momentos muertos, escalar ("stair-stepping"), **final abrupto con payoff**.
- **MrBeast renegó del estilo "overstim" en 2024** [E, Washington Post]: pidió *frenar*
  el "retention editing" (SFX fuertes, flashes, cero pausas). "Max cortes/flash" **no** es
  meta segura. Sesgar a **denso-en-claridad**, no denso-en-estímulo.
- **La "regla de 3 segundos" está parcialmente desmentida** [E, Billion Dollar Boy, n=5,000]:
  forzar todo en los primeros 3s → **−17% engagement**. Los **últimos 3 segundos** dan más
  lift: **+31%** engagement orgánico si retienen, **+34%** brand awareness si cierra en pico
  emocional. **Para noticias:** gancho duro con UNA idea, e **ingeniería del final** (payoff/
  kicker/CTA), que casi nadie cuida.
- **Mapeo de regiones de Higgsfield** (labels del app vivo): maximizar
  **Visual+Auditory+Language+Attention**, minimizar **Default-Mode** = "nunca dejar el frame
  estático/silencioso/incoherente". Ese es el hilo conductor de todo.

| Región (app) | Qué premia | Palanca del pipeline |
|---|---|---|
| **Visual** ↑ | movimiento, contraste, caras, objetos salientes, cambio de escena | variedad de b-roll, cambios de plano, masthead con motion, cover de alto contraste |
| **Auditory** ↑ | VO clara, música presente, SFX en cortes, loudness | energía de VO, cama musical, SFX de acento en cortes |
| **Language** ↑ | narración + captions comprensibles y coherentes | guion apretado, captions quemados, nivel de lectura bajo |
| **Attention** ↑ | saliencia sostenida, open loops, pattern interrupts | escalada, curiosity gap, cadencia de cortes |
| **Default-Mode** ↓ (más bajo mejor) | mind-wandering/aburrimiento (aire muerto, frames estáticos, arranque lento) | matar estático >2.5s, sin silencios, sin intro lento |

⚠️ **Stats "X%→Y" son direccionales [F/I]**, no de precisión (provienen de blogs de
marketing, no de papers). El predictor de Higgsfield es **"no sustituye un A/B test…
filtro de pre-screening, no oráculo"** [E, docs]. Úsalo para rechazar variantes débiles y
rankear empates, nada más fuerte.

## 1. Ganchos (0–3s, peak en 1s)

**Por qué domina 1s [E/I]:** el Hook Score de Higgsfield puntúa **solo el primer segundo**
(señales visuales: motion, contraste, presencia humana, objeto saliente) + **coherencia entre
frame de apertura y título/caption**. TikTok testea cada video en 100–500 usuarios en ~3h; la
retención de esa cohorte decide distribución. Target intro-retención: **>70% pasando 3s** [I].

**Reglas codificables:**
1. **Triple-carga el primer segundo** [I]: visual + textual + verbal simultáneos.
   - *Visual:* motion / cambio de escena / cara u objeto saliente en frame 1 (NO un logo card, NO fade-in lento → suben Default-Mode).
   - *Textual:* headline quemado ≤7 palabras, grande, en pantalla en t=0.
   - *Verbal:* primeras palabras de VO = el stake/curiosidad (no "Hola, bienvenidos…").
2. **Una sola idea de gancho**, no un data-dump.
3. **Coherencia frame↔caption** (Higgsfield penaliza mismatch): si el headline dice "playa cerrada en Tulum", frame 1 muestra una playa, no un newsroom genérico.
4. **Abre un loop, no lo cierres.** Curiosity gap = el *qué* + retener el *por qué/cómo*.
5. **Sin saludos, sin intro de canal, sin build lento** en 0–3s.

**12 plantillas ES de gancho para noticia regional** (`[GANCHO ≤7 palabras on-screen]` + VO):

1. **Urgencia/en vivo:** "Esto está pasando AHORA en {Cancún}." → "Mientras lees esto, {hecho}…"
2. **Cifra impactante:** "{37} {negocios} cerraron hoy en {Playa}." → "Y la razón te va a sorprender."
3. **Brecha de curiosidad:** "Nadie te cuenta esto de {la Quinta}." → "Lo confirmaron {fuente} hace {2} horas."
4. **Te afecta:** "Si vives en {Chetumal}, esto te afecta." → "A partir de mañana…"
5. **Mito roto:** "Te dijeron {X}. La verdad es otra." → "Los datos dicen…"
6. **Pregunta abierta:** "¿Por qué {cerraron la avenida} en {Cancún}?" → "La respuesta no es la que crees."
7. **Cuenta regresiva:** "Tienes {48 horas} antes de que {suba el predial}." → "Esto es lo que tienes que hacer."
8. **Antes/ahora:** "{Esta playa} hace un año. {Esta playa} hoy." → contraste visual.
9. **Confirmado:** "CONFIRMADO: {Profepa} {clausura} {hotel}." → "Aquí los detalles." *(solo si verificado, §3).*
10. **Lista:** "3 cosas que cambian hoy en {Q. Roo}." → "La número 2 nadie la vio venir."
11. **Hiperlocal:** "Vecinos de {la Región 230} están molestos. Esto pasó." → factual.
12. **Costo/dinero:** "Esto te va a costar {$1,200} más al mes." → "Y aquí está el porqué."

Codificar como `HOOK_TEMPLATES` con slots `{ciudad}`,`{cifra}`,`{fuente}`,`{plazo}`; el writer
elige por tipo de noticia (breaking/explainer/económica/human-interest). **Regla dura:**
rechazar todo guion cuya primera oración de VO no contenga stake, número, lugar o pregunta.

## 2. Retención (MrBeast → short de 15–45s)

**Transfiere [E]:** matar momentos muertos; front-load + match título/cover; stair-stepping
(escalar consecuencia: local → regional → "qué significa para ti" → qué sigue); **final
abrupto con payoff**; simplicidad (una historia, un hilo, lectura baja). **NO transfiere:** la
arquitectura minuto-a-minuto de 13 min; el overstim de max-cortes (renegado en 2024).

**Números de ritmo (codificables):**

| Palanca | Target | Conf |
|---|---|---|
| Cadencia de cambio visual (plano/b-roll/zoom-punch/text-card) | **cada 1.5–2.5s**; ningún frame estático >**2.5s** | [I] |
| Cambios por 30s | **~12–20** cambios visuales | [I/F] |
| Pattern interrupt | **≥1 cada 5–7s** (cambio de ángulo, SFX, número on-screen, swap de b-roll) | [I] |
| Ritmo de texto | nuevo beat de texto **cada 2–4s**, sync con frase de VO | [I] |
| Cobertura de b-roll | **≥60–70%** del runtime con b-roll/visual de apoyo | [I] |
| Zoom/punch en still | push lento 3–6% en stills (los "estáticos" se mueven) | [I] |
| Aire muerto | **0** gaps de VO >0.4s | [I] |

**Estructura de beats con open-loop:**
`[0–3s GANCHO + open loop]` → `[3–8s contexto / ancla visual #1]` → `[8–15s escalada: suben stakes]`
→ `[15–22s payoff / "por qué te importa"]` → `[22–28s kicker + CTA, corte duro]`. Alternar
ancla-visual ↔ contexto (método Johnny Harris) para re-abrir curiosidad antes de cada drop-off.

## 3. Tensión de credibilidad ("punchy pero creíble")

**Evidencia:** el clickbait (headline que sobre-promete vs. payoff) **erosiona credibilidad y
confianza de forma medible** [E, MDPI 2024; IEEE]. Para una marca de *noticias*, retención
comprada con engaño es EV-negativo.

**Regla:** usa el curiosity gap pero **nunca rompas la promesa.** El gancho puede retener la
respuesta; el cuerpo DEBE entregar exactamente lo que el gancho implicó.

**Reglas codificables (patrones Vox/Johnny Harris/AJ+):**
1. **Ancla visual antes que contexto** — liderar con imagen-evidencia real, explicar después.
2. **Atribuir on-screen.** Al afirmar, quemar la fuente ("Fuente: Profepa", "vía {medio}") como texto ~1s tras la afirmación. Da confianza + alimenta Language.
3. **Confirmado vs. en desarrollo.** Flag: lenguaje absoluto ("CONFIRMADO/CLAUSURA") solo si `enrichment.fact_check ≥` tier verificado; si no, degradar a "Reportan que…", "Versiones apuntan a…". Usa tu `NewsEnrichmentSystem` (ya tiene fact-check + tiers) para **condicionar la fuerza del gancho**.
4. **Sin números/quotes inventados.** Guardarraíl duro: números y citas vienen del payload de enrichment, nunca del LLM.
5. **Pico emocional ≠ outrage-bait.** Cerrar en pico (stakes/alivio/resolución), no en enojo fabricado.
6. **Check promesa-payoff (automatizable):** verificar que el sustantivo/número clave del gancho reaparezca en el cuerpo. Si el gancho dice "37 negocios" y el cuerpo no lo sustenta → **rechazar**.
7. **Final correction-friendly:** "Seguimos esta historia" preserva confianza en historias en desarrollo.

## 4. Captions / texto kinético (español)

**Por qué [E/I]:** ~85% del video social se ve **sin sonido**; ~92% en móvil mutea. Captions
suben la finalización; alimentan la región Language. Reglas:
1. **Siempre quemar captions** (open captions, no depender del auto del platform).
2. **Word-by-word ("karaoke")** para el GANCHO y remates; **frase (2–4 palabras)** para narración estable.
3. **≤4 palabras visibles** en modo kinético; ≤1 línea ~24–28 chars en modo frase (el español corre ~15–20% más largo que inglés → líneas más cortas).
4. **Ubicación:** banda vertical-centro, dentro de safe zone — **y = 55–70% de la altura** (arriba del cluster UI inferior, abajo del masthead). Nunca en los ~320px inferiores ni los ~130px superiores.
5. **Legibilidad:** sans bold pesada (Montserrat/Inter Black), relleno blanco + **stroke oscuro 4–6px** o pill semi-opaca; fuente mín ≈ **48–60px** @1080px de ancho.
6. **Español:** conservar tildes/ñ/¿¡; evitar ALL-CAPS en oraciones completas (caps solo 1–3 palabras de énfasis); números como dígitos ("37", "$1,200").
7. **Sync a VO** en límites de frase; la palabra/frase actual hace pop (escala 1.0→1.1 o cambio de color).

## 5. Cover / thumbnail (Reels & TikTok)

**Qué impulsa el click in-feed [I]:** texto-en-cover sube engagement; cara/character con
emoción clara en el tercio central frena el scroll; legible a **200×350px** (grid de perfil);
texto bold central, contraste fuerte, un solo foco. Reglas (ya construyes un cover 9:16):
1. Canvas **1080×1920**, pero diseñar lo crítico para sobrevivir un crop central **4:5 (~1080×1440)** y ser legible a **200×350**.
2. **Headline de cover ≤5–6 palabras**, banda central, fuente enorme (≈90–130px), blanco + stroke/pill oscuro, color de acento de marca. Dentro de safe zone.
3. **Cara/character con emoción legible** cuando hay sujeto humano. Caras > faceless para feel de noticia y confianza. Faceless OK para data/economía → ícono/número bold como foco.
4. **Alto contraste, un foco.** Evitar fondos AI ocupados tras el headline (gradiente oscuro detrás del texto).
5. **Coherencia cover ↔ gancho:** claim del cover = claim del frame de apertura = opener de VO.
6. Estilo **caricature/comic** deliberado (tu default): caras estilizadas con emoción exagerada leen más rápido a tamaño thumbnail.

## 6. Specs de formato (2026) + safe zones

- **Canvas:** **1080×1920, 9:16** para los tres.
- **FPS:** **30fps** default seguro; 60fps opcional (reservar para motion rápido/YT).
- **Códec:** H.264 high, yuv420p, ~10–16 Mbps a 1080p vertical.

**Sweet spots de duración [I]:**

| Plataforma | Sweet spot | Notas |
|---|---|---|
| **YouTube Shorts** | **15–30s** (retención a menudo >80%); explainer tolera 35–45s con payoff claro; caída fuerte >45s | un 20s visto completo > 60s visto a medias |
| **TikTok** | **21–34s** banda viral común | completion 60%+ bueno, 80%+ → empuje viral |
| **Reels** | **~15–30s**; IG premia tight + rewatchable | rewatch + shares pesan |

> **Codificar:** target default **22–28s**; ventana 15–45s; hard-cap 60s. Tu rango actual 15–90s es **demasiado ancho** para la banda viral.

**Safe zones (1080×1920), conservadoras cross-platform [E/I]:**

| Región | Reservar (sin texto/caras) |
|---|---|
| **Top** | ~**130–140px** (back, handle) |
| **Bottom** | ~**320px** (caption box, progress bar; Reels más pesado → 400 para estar seguro) |
| **Right** | ~**130–164px** (rail de acciones; TikTok el más pesado) |
| **Lados** | ~**60px** padding |
| **"Stage" universal** | todo texto/cara crítico dentro de **center 4:5 (1080×1440)** |

Constantes para `video_compositor.py`:
```
SAFE_TOP=140  SAFE_BOTTOM=320  SAFE_RIGHT=160  SAFE_SIDE=60
TEXT_BAND_Y = [0.55*H, 0.70*H]   # captions
COVER_TITLE_Y = ~0.40*H          # banda central
HEADLINE_MASTHEAD_Y < (H-140)    # top, abajo del back-button
```
**Gate antes de export:** asegurar que ningún texto/box quemado pise top 140 / bottom 320 / right 160.

## 7. Audio

**Loudness [I]:** plataformas normalizan a **~−14 LUFS**; práctica empuja −12 a −10 para móvil
pero no más (o el platform te baja). **True-peak −1 dBTP** (dejar 1–2 dB de headroom pre-export).
VO short-term **−12 a −14 LUFS**. **Duck música a 30–50%** bajo VO; +2–4 dB en 1–4 kHz para
inteligibilidad. Export 44.1 kHz/16-bit.

> Tu pipeline ya hace loudnorm broadcast → fijar **−14 LUFS, TP −1.5 dBTP, LRA ~7**, con duck de música bajo VO.

**VO:** enérgica, ligeramente más rápida que conversacional; **sin intros lentos**; ~**2.5–3.5
palabras/seg** español; variar entonación (VO plana → Default-Mode). TTS: voz **expresiva**,
marcar énfasis en palabras-gancho.

**Cama musical:** siempre una cama baja (silencio = aburrimiento). **Trending-sound para
noticias:** sube reach pero puede minar credibilidad y datar el clip → preferir camas
neutrales/editoriales; reservar trending solo para human-interest/farándula, nunca breaking. SFX
de acento (whoosh/impact) en cortes suben Auditory — con moderación (post-2024, restraint).

## 8. Métricas que predicen viralidad (+ mapeo al Predictor)

| Métrica | Peso | Mapea a señal Higgsfield |
|---|---|---|
| **Completion rate / avg watch %** | **#1 en todas** (TikTok 60%+ bueno, 80%+ viral; Shorts >80% en 15–30s) | **Sustain** / inverso Default-Mode |
| **Watch time** | #1 ranking | Sustain |
| **Intro retención (>3s, >70%)** | gateway | **Hook** (1s) |
| **Rewatches/replays** | fuerte; loop-ability | Hook+Sustain |
| **Shares** | señal más fuerte de relevancia 2025 (saves & shares > likes) | pico emocional / payoff |
| **Saves** | fuerte (utilidad) — alto para noticia *útil* | Language/utilidad |
| **Likes** | **down-weighted 2025** | — (no optimizar) |

**Targets a codificar (direccionales [I]):** intro-retención **≥70%**; completion **≥60%**
aceptable, **≥80%** viral; optimizar **shares + saves + rewatch**, no likes. La cohorte de prueba
(TikTok ~3h, 100–500 users) decide → el clip debe ser fuerte en frío.

## 9. Scorecard pre-publicación (ponderado) + go/no-go

Corre sobre el **MP4 final**, *antes* y *complementario* a `brain_activity`. Casi todo es
computable de tu metadata (script, scenes, duraciones, caption track, log de loudnorm) + CV
ligera (detección de cortes, caras, bbox de texto). Score **0–100**.

### 9a. Gates duros go/no-go (cualquier fallo → RECHAZAR)
1. **Gancho no triple-cargado:** primer 1s sin (motion/cara/objeto) Y (headline on-screen) Y (VO con stake/número/lugar/pregunta) → **RECHAZAR**.
2. **Promesa-payoff rota:** claim clave del gancho (número/sustantivo) no sustentado en el cuerpo → **RECHAZAR**.
3. **Claim absoluto sin verificar:** lenguaje absoluto con `fact_check < tier` → **RECHAZAR** o auto-degradar wording.
4. **Violación de safe-zone:** texto/cara quemado en top 140 / bottom 320 / right 160 → **RECHAZAR** (auto-fix + re-check).
5. **Aire muerto:** gap de VO >0.4s, o frame estático >2.5s sin motion/push → **RECHAZAR**.
6. **Sin captions:** sin caption track quemado → **RECHAZAR**.
7. **Duración fuera de banda:** <12s o >60s → **RECHAZAR** (target 22–28s).
8. **Loudness fuera de spec:** integrated > −9 o < −18 LUFS, o TP > −1 dBTP → **RECHAZAR/renormalizar**.

### 9b. Score ponderado (0–100)

| # | Criterio (proxy computable) | Pts | Mapea a |
|---|---|---|---|
| 1 | **Fuerza del gancho** — triple-carga + frame de apertura coincide con headline | **18** | Hook / Visual+Language |
| 2 | **Ritmo / variedad visual** — cambio cada 1.5–2.5s; ≥12/30s; sin estático >2.5s | **14** | Sustain / Visual+Attention, ↓DMN |
| 3 | **Open-loop / escalada** — curiosidad abierta, beats escalan, ancla↔contexto alternan | **10** | Attention / Sustain |
| 4 | **Calidad de captions** — presentes, en safe band, ≤4-palabras/frase, contraste, sync | **10** | Language / Visual |
| 5 | **Fuerza del final** — payoff/kicker + un CTA, corte duro, pico emocional en últimos 3s | **10** | (+31% lift) Sustain |
| 6 | **Calidad de cover** — ≤6 palabras bold central, cara con emoción o ícono, contraste, legible @200×350, coherente con gancho | **8** | Hook (CTR in-feed) |
| 7 | **Marcadores de credibilidad** — atribución de fuente ~1s tras cada claim; números/quotes solo de enrichment | **8** | Language / confianza |
| 8 | **Audio** — VO −12/−14 LUFS, cama presente y ducked 30–50%, integrated −14/TP −1, sin clipping | **8** | Auditory |
| 9 | **Duración** — 22–28s ideal (full), 15–45 parcial | **6** | Sustain |
| 10 | **Inteligibilidad sin sonido** — historia comprensible de captions+visual con audio muteado | **8** | Language / ↓DMN |
| | **Total** | **100** | |

**Umbrales:** **≥80 = publicar**, **65–79 = revisar y re-puntuar**, **<65 = regenerar**. Luego
correr `brain_activity`; si su Hook o Sustain es bajo pese a score local alto, **confiar en
Higgsfield** (está entrenado en outcomes) e iterar apertura/ritmo. Usar Higgsfield para rankear
empates y cazar clips "pulidos pero neuronalmente planos" — nunca como gate único (sus propios
docs lo dicen).

**Implementación:** `virality_scorer.py` → `{score, gate_failures[], subscores{}, higgsfield_hint}`.
Cablear en `run_video_pipeline` *después* de `compose_with_audio()`/`export_mp4()` y antes de marcar
el video listo (patrón `needs_review`). Casi todas las señales ya viven en tu `Script` + scene list
+ log de loudnorm; lo único nuevo es detección ligera de cortes/caras/bbox (o derivar cadencia
directo de tu timeline de escenas, que ya controlas).

## Banderas adversariales (folklore vs. evidencia)

- 🚩 **"Tienes 3s, mete todo"** — *parcialmente falso* [E]: amontonar = **−17%**; los **últimos 3s** importan más (+31%). Gancho de UNA idea; ingeniar el final.
- 🚩 **"Max cortes / overstim gana"** — *el originador lo retractó* [E, 2024]: frenar. Denso-en-claridad.
- 🚩 **Stats específicas de hooks/captions** — *direccionales* [F]: blogs, no papers.
- ✅ **Sólido:** clickbait erosiona confianza [E]; mayoría sin sonido → captions esenciales [E/I]; completion = señal #1 [I]; safe-zones [E/I]; filosofía MrBeast escalada/front-load/final [E]; "últimos 3s + pico emocional" [E].

## Fuentes

MrBeast handbook (Daniel Scrivner) · MrBeast "slow down editing" (Washington Post 2024) ·
"3-second rule debunked" (Billion Dollar Boy / The Drum) · Higgsfield Virality Predictor
(Pasquale Pillitteri; Quasa) · YouTube Shorts length (OpusClip) · Safe Zone Hub 2026 (Kreatli;
Orson Lord) · TikTok algorithm 2025 (Hashmeta) · TikTok covers (Creator Academy) · captions 2025
(Manchester Digital; Kapwing) · LUFS targets 2025 (Clicky) · clickbait & credibilidad (MDPI
2024; IEEE) · hooks ES (Metricool; CreatorsJet) · Johnny Harris storytelling (Medium).
