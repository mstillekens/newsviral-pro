# Higgsfield + Viralidad — Documentación de referencia

Base de conocimiento para integrar **Higgsfield AI** al pipeline de NewsViral y
producir contenido vertical con mayor probabilidad de viralidad.

Investigada y verificada el **2026-06-02** (catálogo/params/costos contra el CLI
`higgsfield` en vivo, autenticado como `hola@walabi.ai`). Alimenta los 3
sub-proyectos del sistema:

1. **Motor de Estilo** — codifica el playbook de viralidad en `script_writer.py`,
   `video_compositor.py`, `brand_style.py`.
2. **Gate de Viralidad** — `virality_scorer.py`: scorecard local + Higgsfield
   `brain_activity`, engancha antes de `mark_done`.
3. **Generación Higgsfield** — `HiggsfieldOrchestrator` (Seedance 2.0 + GPT Image 2
   + ancla Soul) con selección de provider por canal vía `model_router.py`.

## Índice

| Doc | Contenido |
|---|---|
| [01-higgsfield-reference.md](01-higgsfield-reference.md) | Catálogo de modelos, params reales, costos en créditos medidos, Seedance 2.0 a fondo, Marketing Studio, Soul ID, **Virality Predictor (`brain_activity`)**, media inputs, límites y gotchas. |
| [02-virality-playbook.md](02-virality-playbook.md) | Ganchos (12 plantillas ES), retención (traducción MrBeast→noticias), tensión credibilidad, captions, cover, specs de formato 2026 + safe-zones, audio/loudness, métricas, y **scorecard pre-publicación** con gates go/no-go. |

## Reglas de oro (TL;DR)

- **Higgsfield factura solo en éxito** — jobs fallidos/NSFW se auto-reembolsan.
  Outputs se purgan a los **~7 días**: descargar al instante a `logs/runs/<ts>/`.
- **`higgsfield generate cost <jst> [params]`** estima créditos **sin gastar** →
  usarlo como pre-flight budget gate.
- Siempre llavear por **`job_set_type`**, nunca por display name (hay aliases
  engañosos, p. ej. display "Nano Banana 2" = `nano_banana_flash`).
- El mayor lift de viralidad está en **edición/estructura** (gancho, captions,
  ritmo, final), no en qué modelo genera el b-roll.
- El Virality Predictor es un **filtro, no un oráculo** — segunda opinión, no
  gate único.
- Para **noticias**: curiosity-gap sí, romper la promesa no (el clickbait erosiona
  confianza de forma medible). Ganchos absolutos ("CONFIRMADO") condicionados a
  `fact_check`.
