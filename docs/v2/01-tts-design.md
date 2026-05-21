# Fase 1 — Narración Premium TTS: Documento de Diseño

**Estado**: Pre-implementación  
**Fecha**: 2026-05-21  
**Alcance**: Una sola llamada TTS por job + forced alignment para derivar timestamps por escena

---

## 1. Objetivo de Fase 1

Reemplazar el patrón actual (N llamadas TTS, una por escena con `previous_request_ids`
chaining) por una arquitectura de dos pasos:

1. **UNA sola llamada TTS** que genera audio continuo para toda la narración del job.
2. **Forced alignment** que analiza el audio generado y deriva timestamps word-level,
   permitiendo cortar el audio por escena con precisión sin nueva llamada API.

Beneficios:
- Prosodia 100% coherente entre escenas (misma generación, no encadenada).
- Menor costo (1 request vs N requests; sin riesgo de latencia acumulada).
- Timestamps auditables — el sistema sabe exactamente qué palabra cae en qué escena.

---

## 2. Decisión: Modelo ElevenLabs

### Opciones consideradas

| Modelo | Calidad | Latencia | Precio/1K chars | Notas |
|---|---|---|---|---|
| `eleven_multilingual_v2` | Alta fidelidad, expresión emocional rica | ~2-4s (no streaming) | **$0.10** | Recomendado para content creation, audiobooks, video narration |
| `eleven_flash_v2_5` | Buena (menor que v2) | ~75ms (streaming) | **$0.05** | Antes llamado `eleven_turbo_v2_5`; deprecado el nombre turbo |
| `eleven_turbo_v2_5` | Equivalente a flash_v2_5 | Similar | $0.05 | **Deprecado** — sustituido por `eleven_flash_v2_5` |

> **Fuente precios**: ElevenLabs API pricing page (verificado 2026-05-21):  
> Multilingual v2/v3: $0.10/1K chars. Flash/Turbo: $0.05/1K chars.

> **Nota importante**: `eleven_turbo_v2_5` está oficialmente deprecado. ElevenLabs
> recomienda migrar a `eleven_flash_v2_5`. El modelo turbo ya no recibe mejoras.

### Recomendación: `eleven_multilingual_v2`

**Justificación**: Noticiero regional requiere voz que transmita autoridad y credibilidad.
La latencia alta del modelo v2 (~2-4s) es irrelevante en este pipeline —
el job ya dura varios minutos (FLUX + Seedance). Ahorrar $0.05/1K chars no justifica
la pérdida perceptible en prosodia y riqueza emocional para un producto
que compite en TikTok/Reels.

ElevenLabs documenta explícitamente: "Use `eleven_multilingual_v2` — Ideal for
professional content, audiobooks & video narration."

**Override**: Variable de entorno `ELEVENLABS_MODEL_ID`. Si no está definida, el sistema
usa `eleven_multilingual_v2`.

---

## 3. Decisión: Voice ID default

### Voz configurada actualmente

- **Benjamin** — `80lPKtzJMPh1vjYMUgwe`  
  Voz masculina mexicana, ya integrada y verificada en esta cuenta.  
  `eleven_v3` no soporta `previous_request_ids` (retorna 400) — razón por la que
  el pipeline usa `eleven_multilingual_v2` como fallback confirmado.

### Candidatos adicionales del catálogo público

No fue posible obtener IDs específicos del Voice Library vía web search automatizado —
la biblioteca requiere login interactivo. Se documentan las características deseadas
para búsqueda manual:

**Candidato B** (buscar en https://elevenlabs.io/voice-library):
- Filtros: Language = Spanish, Gender = Male, Age = Middle Aged
- Descriptores: "news anchor", "authoritative", "clear diction"
- Idioma nativo: español (preferible es-MX o es neutro)

**Candidato C** (alternativa multilingüe):
- Filtros: Language = Multilingual, Gender = Male
- Descriptores: "professional", "trustworthy", "deep voice"
- Verificar que soporte español sin acento extranjero

### Recomendación

Mantener **Benjamin** (`80lPKtzJMPh1vjYMUgwe`) como default. Ya funciona, ya está
validado, y el pipeline tiene tests que lo referencian
(`tests/test_elevenlabs_orchestrator.py`). Cambio de voz = riesgo de regresión sin
beneficio claro.

Todos los IDs de voz van en `config/tts_config.json`. Nunca hardcoded en código.
Override por job vía UI o env var `ELEVENLABS_VOICE_ID`.

---

## 4. Decisión: Voice settings para tono noticiero

```json
{
  "stability": 0.65,
  "similarity_boost": 0.80,
  "style": 0.20,
  "use_speaker_boost": true
}
```

### Justificación por parámetro

| Parámetro | Valor | Rango aceptable | Justificación |
|---|---|---|---|
| `stability` | 0.65 | 0.55–0.75 | Voz noticiero: consistente pero no robótica. Valores <0.5 introducen variabilidad expresiva no deseada. >0.75 suena monótono. |
| `similarity_boost` | 0.80 | 0.70–0.90 | Reproduce fielmente el timbre de la voz seleccionada. Alto para mantener identidad de marca del conductor. |
| `style` | 0.20 | 0.10–0.30 | Algo de estilo para no sonar TTS genérico, pero bajo para no dramatizar en exceso. Noticiero ≠ telenovela. |
| `use_speaker_boost` | true | — | Activa post-procesado de claridad. Recomendado para habla en español donde la articulación es clave. |

Todos los valores en `config/tts_config.json`. El código no debe tener estos números
directamente.

---

## 5. Decisión: Output format

### Opciones

| Formato | Pros | Contras |
|---|---|---|
| `mp3_44100_192` | Archivo pequeño, estándar de facto | Requiere plan Creator o superior en ElevenLabs. Decodificación lossy añade latencia en FFmpeg |
| `pcm_44100` | Lossless, FFmpeg lo ingiere sin decodificar, 0 artefactos | Archivos ~6× más grandes (~5MB/min vs ~0.8MB/min) |
| `mp3_44100_128` | Más barato en plan | Calidad inferior, artifacts audibles en pauses largas |

### Recomendación: `mp3_44100_192`

**Justificación**: El pipeline ya usa FFmpeg para loudnorm (EBU R128) y concat.
FFmpeg maneja MP3 192kbps sin problemas y la re-codificación a AAC final para
el video ya implica generación. La ventaja de PCM (cero pérdida) se anula en
la etapa de export final. Mantener MP3 192k evita cambios en el almacenamiento
y es compatible con el plan Creator.

Requiere: cuenta ElevenLabs en plan Creator ($22/mes) o superior.  
Si el plan es Free/Starter, degradar a `mp3_44100_128` automáticamente.  
Override: `ELEVENLABS_OUTPUT_FORMAT` en `.env`.

---

## 6. Decisión: Forced alignment tool

| Herramienta | Precisión es-MX | CUDA requerido | Instalación | Recomendación |
|---|---|---|---|---|
| **WhisperX** | Alta (wav2vec2 por idioma) | Sí para GPU; CPU funciona con `--compute_type int8 --device cpu` | `pip install whisperx` + torch + CUDA opcional | No recomendado como default |
| **whisper-timestamped** | Alta (DTW sobre cross-attention, sin modelo adicional por idioma) | No — light install disponible con torch CPU | `pip install whisper-timestamped` + torch CPU | **Recomendado** |
| **faster-whisper** | Media (timestamps a nivel de segmento, word-level menos preciso) | No — optimizado para CPU/Apple Silicon | `pip install faster-whisper` | Alternativa si whisper-timestamped falla |

### Análisis

**WhisperX** usa wav2vec2 para alineación, lo que requiere un modelo wav2vec por idioma.
Su propio README advierte: "The need to find one wav2vec model per language does not
scale well." El modo CPU existe (`--device cpu`) pero no es el caso de uso primario.

**whisper-timestamped** usa DTW aplicado a los pesos de cross-attention de Whisper
directamente — no requiere modelo adicional por idioma. Tiene modo CPU explícito
("Light installation for CPU"), asigna score de confianza por palabra, y soporta
todos los idiomas de Whisper incluyendo español. La precisión es alta (±50ms a nivel
de palabra según su documentación).

**faster-whisper** es excelente para transcripción rápida en CPU/Apple Silicon pero
sus timestamps word-level son menos precisos que los enfoques de alineación dedicada.

### Recomendación: `whisper-timestamped`

Default para este pipeline (Mac/CPU). No requiere CUDA, funciona en Apple Silicon
M-series con torch CPU, no requiere descargar modelo adicional por idioma.
La confianza por palabra permite implementar el flag `narration_confidence` del schema.

Si el usuario tiene GPU CUDA disponible, WhisperX es la alternativa preferida.
Detección automática: si `torch.cuda.is_available()`, usar WhisperX; si no, usar
whisper-timestamped.

---

## 7. Arquitectura de Fase 1

```
ScriptWriter.write()
  → Script.continuous_narration: str   # texto completo, una sola cadena
  → Script.scene_boundaries: List[str] # marcadores internos, ej. "##SCENE_2##"
  → Script.scene_texts: List[str]      # texto por escena (para UI / debug)

TTS Adapter (ElevenLabs o MiniMax)
  → generate_full_narration(
        text: str,
        voice_config: VoiceConfig
    ) -> AudioTrack(path: str, duration_s: float, request_id: str)
  → UNA sola llamada API
  → Guarda en: logs/runs/<ts>/narration_full.mp3

ForcedAligner (whisper-timestamped / WhisperX)
  → align(
        audio_path: str,
        text: str,
        language: str = "es"
    ) -> List[WordTimestamp(word, start_s, end_s, confidence)]

SceneMapper
  → map_scenes(
        timestamps: List[WordTimestamp],
        boundaries: List[str]
    ) -> List[SceneSegment(
            scene_idx: int,
            start_s: float,
            end_s: float,
            confidence: float
        )]
  → Si SceneSegment.confidence < 0.6 → job.status = "needs_review"
  → Fallback: dividir audio en partes iguales si alignment falla total

AudioSplitter
  → split(
        audio_path: str,
        segments: List[SceneSegment]
    ) -> List[str]  # paths por escena
  → Implementado con pydub o FFmpeg subprocess
```

### Contrato de interfaces

`VoiceConfig` (dataclass, no hardcoded):
```python
@dataclass
class VoiceConfig:
    voice_id: str
    model_id: str
    stability: float
    similarity_boost: float
    style: float
    use_speaker_boost: bool
    output_format: str
```

Cargado desde `config/tts_config.json`. Override por env var por campo.

---

## 8. Cambios al schema de state.json por job

Campos nuevos a nivel de escena:

```json
{
  "scene_idx": 1,
  "narration_text": "...",
  "narration_start_s": 0.0,
  "narration_end_s": 6.2,
  "narration_confidence": 0.85,
  "narration_audio_path": "logs/runs/20260521_120000/scene_1_audio.mp3"
}
```

Campos nuevos a nivel de job:

```json
{
  "tts_provider": "elevenlabs",
  "tts_model_id": "eleven_multilingual_v2",
  "tts_voice_id": "80lPKtzJMPh1vjYMUgwe",
  "tts_full_audio_path": "logs/runs/20260521_120000/narration_full.mp3",
  "tts_total_chars": 487,
  "tts_cost_usd": 0.049,
  "tts_call_count": 1,
  "alignment_tool": "whisper-timestamped",
  "alignment_min_confidence": 0.85
}
```

Invariante: `tts_call_count` debe ser 1 en cualquier job que haya pasado por Fase 1.
Si es > 1, es un bug o fallback al pipeline V1.

---

## 9. Métricas de éxito (Gate de Fase 1)

| Métrica | Target | Medición |
|---|---|---|
| Llamadas TTS por job | **1** | `tts_call_count` en state.json |
| LUFS integrado del audio final | **-16 ± 1 LUFS** | FFmpeg loudnorm pass 1 |
| True peak | **≤ -1.0 dBTP** | FFmpeg loudnorm |
| Palabras cortadas en scene boundaries | **0** | Inspección manual + test |
| Variación short-term entre escenas | **< 1 LU** | Análisis con librosa |
| Confianza de alignment promedio | **≥ 0.75** | `narration_confidence` en state.json |

Definición de "pasar": los 6 targets cumplidos en 3 jobs de prueba consecutivos.

---

## 10. Dependencias a instalar

**Requieren confirmación del usuario antes de instalar:**

```
whisper-timestamped>=0.4.0   # forced alignment CPU, DTW cross-attention
pydub>=0.25.0                # audio splitting por segmento
librosa>=0.10.0              # análisis de loudness para QA de métricas
```

Nota: `elevenlabs` SDK oficial NO es necesario. El código ya usa `httpx` directamente
(`replicate_orchestrator.py`) y funciona. No agregar dependencia del SDK.

Nota: `whisper-timestamped` requiere `openai-whisper` como dependencia transitiva.
Si el modelo Whisper no está descargado localmente, se descargará en el primer run
(~140MB para `small`, ~1.5GB para `large-v2`). Recomendado: `small` para este uso
(el texto ya es conocido — no es transcripción libre, es alignment guiado).

---

## 11. Costos estimados por job

Asumiendo narración continua de ~500 caracteres (3 escenas, ~30s de video):

| Proveedor | Modelo | Chars | Costo/1K chars | Costo estimado |
|---|---|---|---|---|
| ElevenLabs | `eleven_multilingual_v2` | 500 | $0.10 | **~$0.05** |
| ElevenLabs | `eleven_flash_v2_5` | 500 | $0.05 | **~$0.025** |
| MiniMax | `speech-02-hd` (Replicate) | 500 | ~$0.02/escena* | **~$0.06** (3 escenas) |

*MiniMax en Replicate se cobra por llamada/escena, no por carácter. Precio exacto:
verificar en https://replicate.com/minimax/speech-02-hd.

**Conclusión de costos**: ElevenLabs multilingual_v2 con llamada única (~$0.05) es
comparable o más barato que MiniMax con 3 llamadas separadas (~$0.06), y produce
audio de mayor calidad con prosodia coherente.

---

## 12. Archivos a crear en implementación

```
config/
  tts_config.json              # voice settings, model IDs, format — NUNCA en código

tts/
  __init__.py
  elevenlabs_adapter.py        # generate_full_narration() → AudioTrack
  minimax_adapter.py           # mismo contrato (refactor del existente)
  forced_aligner.py            # ForcedAligner + SceneMapper
  audio_splitter.py            # split() con pydub/FFmpeg
  models.py                    # VoiceConfig, AudioTrack, WordTimestamp, SceneSegment
```

`config/tts_config.json` (esquema):
```json
{
  "default_provider": "elevenlabs",
  "elevenlabs": {
    "model_id": "eleven_multilingual_v2",
    "voice_id": "80lPKtzJMPh1vjYMUgwe",
    "output_format": "mp3_44100_192",
    "voice_settings": {
      "stability": 0.65,
      "similarity_boost": 0.80,
      "style": 0.20,
      "use_speaker_boost": true
    }
  },
  "alignment": {
    "tool": "whisper-timestamped",
    "model_size": "small",
    "language": "es",
    "confidence_threshold": 0.60
  }
}
```
