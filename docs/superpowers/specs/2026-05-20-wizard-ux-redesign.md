# Diseño: Wizard UX — Rediseño de job_detail

**Fecha:** 2026-05-20  
**Scope:** `webapp/templates/job_detail.html`, `webapp/static/app.css`, `webapp/server.py` (mínimo)  
**Estimado:** 3–4 días

---

## Resumen

Rediseño de la página de detalle de job (`/job/<id>`) para reemplazar el layout actual (todo visible a la vez, sin guía) por un **wizard de 4 fases** con stepper sticky en la parte superior. Cada fase muestra solo las acciones relevantes para ese momento.

Se incluyen los **bug-fixes de superficie** (Approach A) en paralelo: links 404, nombres técnicos, tooltips.

---

## Decisión de diseño: pipeline se detiene en errores

Cuando una escena falla (Seedance rechaza, FLUX falla, etc.), el sistema **no continúa con un fallback silencioso**. En cambio:

- El pipeline se marca como `needs_attention` en esa escena.
- La UI muestra la escena como **🛑 Bloqueada** con recomendaciones numeradas.
- El botón "Exportar video →" permanece deshabilitado hasta que todas las escenas estén aprobadas.
- El usuario decide explícitamente: regenerar, cambiar estilo, editar prompt, o ignorar.

Esto reemplaza el comportamiento actual de `apply_lipsync_to_anchor_scenes` y las escenas con `fallback_used` que se mostraban sin advertencia prominente.

---

## Las 4 fases del wizard

### Fase 1 — Generando ⚙️

**Cuándo:** `job.status in ("queued", "video_generating")`

**Qué muestra:**
- Panel "Generando contenido — no se requiere acción"
- Barra de 4 sub-pasos: Guion / Imágenes / Video (con escena actual) / Audio
- Cada sub-paso tiene estado: ✓ hecho / ↻ en progreso / pendiente
- Hint: "Esto tarda ~3–5 min. La página se actualiza automáticamente. Puedes navegar a otra parte y volver."

**Qué NO muestra:** escenas, acciones, overlays, descarga.

---

### Fase 2 — Revisando escenas 🎬

**Cuándo:** `job.status in ("needs_review", "needs_attention")`

**Qué muestra:**
- Panel "Revisa cada escena — aprueba las que quieres conservar"
- Si hay escenas bloqueadas: banner rojo con recomendaciones numeradas (ver abajo)
- Cards de escenas con:
  - Nombre humano: "Escena 1 · Apertura", "Escena 2 · Evento", "Escena 3 · Cierre" (en lugar de `escena_1`)
  - Badge de tipo: ANCLA / B-ROLL (en lugar de `anchor_camera` / `event`)
  - Miniatura o placeholder con "SIN VIDEO" si falló
  - Script preview (primeras 100 chars)
  - Botones: ▶ Ver detalle / ↺ Regenerar / ✓ Aprobar / 🔒 Bloquear
  - "🔒 Bloquear" tiene tooltip: "Evita que esta escena se regenere accidentalmente"
  - Botón Aprobar solo aparece si la escena tiene video y audio (no está bloqueada)
- Footer: "N de M escenas aprobadas" + botón "Exportar video →" (deshabilitado hasta N=M y sin bloqueadas)

**Escena bloqueada (error):**
- Card con borde rojo, "SIN VIDEO" en el placeholder, badge "🛑 Bloqueada · acción requerida"
- Sin botón Aprobar
- Banner de error global encima de las cards con:
  - Título: "🛑 Pipeline detenido · Escena N requiere tu atención"
  - Descripción: causa técnica en lenguaje humano (ver tabla de mensajes abajo)
  - Lista numerada de opciones recomendadas, la #1 resaltada en verde

**Tabla de mensajes de error → lenguaje humano:**

| Error técnico | Mensaje mostrado | Recomendación #1 |
|---|---|---|
| Seedance prediction failed / rejected | "Seedance rechazó la solicitud de video." | Regenerar con imagen diferente (prompt más neutro) |
| Seedance URL expired (FLUX image 404) | "La imagen generada expiró antes de que Seedance la descargara." | Regenerar — se creará nueva imagen y nuevo video |
| FLUX generation failed | "No se pudo generar la imagen para esta escena." | Cambiar estilo visual o editar el prompt manualmente |
| MiniMax TTS failed | "No se generó el audio para esta escena." | Regenerar solo el audio desde Ver detalle |
| timeout / unknown | "Error desconocido en la generación." | Regenerar la escena completa |

---

### Fase 3 — Exportando 📤

**Cuándo:** todas las escenas aprobadas, aún no se ha generado el export  
(estado interno: `job.status == "needs_review"` pero `all scenes approved`)

**Qué muestra:**
- Panel "Exportar video final — todas las escenas aprobadas"
- 4 checkboxes de export:
  - ✅ Video principal (siempre marcado, no editable)
  - ✅ Overlays / subtítulos (marcado por defecto si hay overlays generados)
  - ☐ Versión con música (desmarcado por defecto)
  - ✅ Portada TikTok 9:16 (marcado si `cover_path` existe o `generate_cover=True`)
- Botón "🎬 Generar exports" + "~1–2 min · FFmpeg local"

---

### Fase 4 — Listo para publicar ✅

**Cuándo:** `job.status == "done"`

**Qué muestra:**
- Tarjeta verde oscuro con:
  - Thumbnail de portada (si existe)
  - Metadata: formato · duración · N escenas · tamaño MB · estilo
  - Links: ⬇ Descargar MP4 / ⬇ Portada TikTok / ▶ Previsualizar / 🎨 Con subtítulos
- Botones secundarios: "↺ Regenerar todo desde cero" / "← Volver a la Cola"

---

## Stepper sticky

Barra fija en `position: sticky; top: 0; z-index: 100` con 4 pasos y separadores `›`.

Cada paso tiene 3 estados:
- **done**: número reemplazado por ✓, texto tachado, opacidad 55%
- **active**: borde inferior verde oscuro (`#235B4E`), círculo verde
- **pending**: círculo gris, texto gris

El stepper se actualiza según `job.status` al cargar la página (renderizado desde Jinja2, no JS dinámico).

---

## Bug-fixes de superficie (Approach A)

| Bug | Fix |
|-----|-----|
| Status `needs_review` visible al usuario | → "Revisión pendiente" |
| Status `video_generating` | → "Generando…" |
| Status `done` | → "¡Publicar!" / "Listo" |
| Status `failed` | → "Falló · requiere atención" |
| `escena_1`, `escena_2`, `escena_3` | → "Escena 1 · Apertura", "Escena 2 · Evento", "Escena 3 · Cierre" |
| `anchor_camera` (tipo escena) | → "Ancla" |
| `event` (tipo escena) | → "B-Roll" / "Evento" |
| Link `/video/{id}?overlay=1` (404) | Mostrar solo si `job.overlays_video_path` existe; si no, ocultar |
| Link música video (404) | Mostrar versión con música solo si el archivo existe |
| Botón "Lock" sin explicación | Tooltip: "Evita regeneración accidental. Útil cuando ya aprobaste esta escena." |
| Botón "Aprobar" sin contexto | Tooltip: "Marca esta escena como lista para el export final." |
| `needs_regen` badge | → "⚡ Cambios sin regenerar" |
| `Render Overlays` sin descripción | → "🎨 Quemar subtítulos en el video" con descripción: "genera una versión del MP4 con texto visible" |

---

## Lógica de fase activa (server.py)

```python
def get_wizard_phase(job) -> int:
    status = job.get("status", "")
    scenes = job.get("scenes", {})
    
    if status in ("queued", "video_generating"):
        return 1
    
    if status == "done":
        return 4
    
    # needs_review, needs_attention, failed con escenas
    if scenes:
        all_approved = all(s.get("approved") for s in scenes.values())
        has_blocked = any(
            s.get("status") == "failed" or (s.get("status") == "done" and not s.get("video_url") and not s.get("clip_path"))
            for s in scenes.values()
        )
        if all_approved and not has_blocked:
            return 3  # listo para export
        return 2  # revisando
    
    return 2  # default: revisando
```

La fase se pasa al template como `wizard_phase: int` desde el endpoint `/job/{job_id}`.

---

## Archivos a modificar

| Archivo | Cambios |
|---------|---------|
| `webapp/templates/job_detail.html` | Reemplazar estructura actual por 4 bloques de fase condicionales + stepper sticky |
| `webapp/static/app.css` | Estilos para stepper, phase panels, scene cards rediseñadas, error bloqueado, recommendations list |
| `webapp/server.py` | Añadir `get_wizard_phase()`, pasarla al template; añadir `human_status()` helper; fix link de overlay/música solo si archivo existe |

**No se modifican:** `replicate_orchestrator.py`, `video_compositor.py`, `script_writer.py` (el rediseño es 100% capa de presentación + server helpers).

---

## Lo que NO cambia

- El pipeline backend sigue igual (no se elimina el mecanismo de fallback del código Python, solo deja de presentarse como "transparente" en la UI)
- Las rutas de API existentes (`/recompose`, `/retry`, `/approve`, `/lock`, `/regenerate`) no cambian
- El Mermaid pipeline graph y la tabla de Pasos se mantienen, pero se mueven dentro de la Fase 1 (colapsados por defecto)
- La sección de overlays se mantiene dentro de la Fase 3

---

## Criterios de éxito

1. Un usuario nuevo puede completar el flujo sin documentación externa
2. Cuando una escena falla, el usuario sabe exactamente qué hacer y tiene al menos 2 opciones de recuperación visibles
3. El botón "Exportar" nunca está habilitado si hay escenas con errores sin resolver
4. Los nombres técnicos (`needs_review`, `escena_1`, `anchor_camera`) no aparecen en ningún texto visible al usuario
5. Los links de descarga (overlay video, música) no generan 404 — se muestran solo si el archivo existe
