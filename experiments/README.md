# Experimentos — NewsViral PRO

Pruebas de herramientas externas antes de integrarlas al pipeline.

## Setup

```bash
cd /Users/jr/projects/NewsViral
pip install higgsfield-client httpx
```

Agregar al `.env`:
```
HF_KEY=<tu_api_key_de_higgsfield>
```

Obtener key: https://higgsfield.ai → Settings → API Keys → Create Key

---

## Higgsfield.ai — 3 Experimentos

Objetivo: determinar si Higgsfield puede sustituir o mejorar algún
componente del stack actual (Replicate Seedance + MiniMax TTS + FFmpeg drawtext).

### Exp 1 — Seedance 2.0 con audio nativo

```bash
python experiments/higgsfield_exp1_seedance2_audio.py
```

**Pregunta:** ¿Seedance 2.0 genera video + voz en español + lip-sync en un solo pass?
**Si sí:** simplifica el pipeline eliminando TTS separado y Wav2Lip.
**Output:** `experiments/output/exp1_seedance2_<ts>.mp4` + reporte JSON.

---

### Exp 2 — Costo real por video completo (4 escenas)

```bash
python experiments/higgsfield_exp2_costo_video_completo.py
```

**Pregunta:** ¿Cuánto cuesta un video completo en Higgsfield vs stack actual ($2.07 por 4 escenas)?
**Post-ejecución:** revisar dashboard https://higgsfield.ai/dashboard → créditos consumidos.
**Output:** `experiments/output/exp2_cost_report_<ts>.json`

Conversión de créditos a USD:
| Plan         | Precio  | Créditos | $/crédito |
|--------------|---------|----------|-----------|
| Starter      | $15/mo  | 200      | $0.075    |
| Pro          | $39/mo  | 600      | $0.065    |
| Business     | $99/mo  | 2,000    | $0.050    |

---

### Exp 3 — Vibe Motion para motion graphics

```bash
python experiments/higgsfield_exp3_vibe_motion.py
```

**Pregunta:** ¿Vibe Motion tiene API programática para reemplazar el `drawtext` FFmpeg?
**Output:** 
- `experiments/output/exp3_vibe_motion_<ts>.json`
- `experiments/output/exp3_prompts.md` — prompts listos para uso manual en higgsfield.ai/vibe-motion

Si la API no está disponible, usar los prompts manualmente en:
https://higgsfield.ai/vibe-motion

---

## Resultados esperados → Decisión de integración

| Resultado Exp 1 | Resultado Exp 2 | Acción |
|---|---|---|
| Audio nativo ✓ + calidad OK | Más barato que Replicate | Integrar Higgsfield como proveedor principal |
| Audio nativo ✓ + calidad OK | Más caro | Mantener Replicate, evaluar casos específicos |
| Sin audio nativo | Cualquier costo | Solo evaluar mejora de calidad de video |
| Falla / baja calidad | — | Descartar Higgsfield |

Criterio de éxito mínimo:
- Latencia ≤ 3 min por escena (comparable a Seedance 1 Pro en Replicate)
- Calidad de voz en español: natural y sin acento robótico
- Costo total video 6 escenas ≤ $1.50 (vs $2.30 actual)
