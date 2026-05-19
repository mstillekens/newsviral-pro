# assets/music — Background Music Assets

Este directorio contiene los tracks de música de fondo para el pipeline NewsViral PRO.

---

## Estructura

```
assets/music/
  news/          ← Noticias: uptempo, enérgico, periodístico
  cinematic/     ← Cinemático: épico, dramático, cinematográfico
  urgent/        ← Urgente: alerta, breaking news, tensión
  emotional/     ← Emocional: humano, reflexivo, cercano
  neutral/       ← Neutral: fondo suave, no distrae (fallback)
```

El sistema usa el estilo configurado en los settings. Si no hay tracks para
el estilo pedido, hace fallback a `neutral/`, luego a cualquier estilo disponible.

---

## Formatos aceptados

| Formato | Extensión | Recomendado |
|---------|-----------|-------------|
| MP3     | `.mp3`    | Sí — compatible universal |
| WAV     | `.wav`    | Sí — mayor calidad |
| AAC     | `.aac`    | Sí |
| M4A     | `.m4a`    | Sí |
| OGG     | `.ogg`    | Solo si ffmpeg tiene soporte |

**Recomendación:** MP3 320kbps o WAV 44.1kHz/16bit para producción.

---

## Naming

```
# Producción (real, licenciado)
news_energico_01.mp3
cinematic_epic_loop.mp3

# Archivos de prueba (NO usar en producción)
news_bed_test.mp3       ← detectado automáticamente como test
anything_demo.mp3       ← detectado automáticamente como test
sample_track.mp3        ← detectado automáticamente como test
placeholder_music.mp3   ← detectado automáticamente como test
```

**Regla:** archivos cuyo nombre termina en `_test`, `_demo`, `_placeholder`
o `_sample` son tratados como assets de prueba. El sistema emite un warning
en logs y dashboard cuando uno de estos se usa en producción.

---

## Volumen recomendado

Los tracks deben estar alrededor de **-14 LUFS a -12 LUFS**.
El mixer aplica ducking automático a **-24 dB** sobre la voz (configurable).
Para normalizar volumen de un track existente:

```bash
ffmpeg -i input.mp3 -af "loudnorm=I=-14:TP=-1.5" output.mp3
```

---

## Duración recomendada

| Duración | Comportamiento |
|----------|----------------|
| 30s – 120s | El mixer hace loop automático si el video es más largo |
| Más de 120s | Se usa la parte necesaria |
| Menos de 10s | Funciona pero el loop puede sonar artificial |

**Recomendación:** tracks de 60–90s con fade-in/out suave para loops más naturales.

---

## Reglas de copyright

Solo usar música que:
- Tengas los derechos completos (música propia o encargada).
- Sea royalty-free con licencia que permita uso comercial en video.
- Provenga de bibliotecas licenciadas (Epidemic Sound, Artlist, Musicbed, etc.).
- Tenga licencia Creative Commons con uso comercial permitido.

Nunca usar música de streaming sin licencia explícita para video, ni samples sin clearance.
TikTok/Instagram pueden silenciar el video si detectan copyright.

---

## Cómo agregar música real

1. Coloca el archivo en el subdirectorio del estilo:

   ```bash
   cp ~/Downloads/mi_track.mp3 assets/music/news/news_energico_01.mp3
   ```

2. Verifica que el sistema lo detecta:

   ```bash
   python -c "
   from music_registry import list_tracks, has_real_tracks, is_test_asset, MUSIC_STYLES
   for s in sorted(MUSIC_STYLES):
       for t in list_tracks(s):
           tag = '[TEST]' if is_test_asset(t) else '[OK]'
           print(f'  {s}/{t.name}  {tag}')
   print('Real tracks available:', has_real_tracks())
   "
   ```

3. Ve a /assets en el dashboard para confirmar visualmente.

4. Genera un video con música ON y verifica en el job detail:
   - `music_applied: true`
   - Sin warning de test asset.

---

## Assets de prueba incluidos

| Archivo | Tipo | Descripción |
|---------|------|-------------|
| `news/news_bed_test.mp3` | TEST | Tono sintético 220Hz generado con FFmpeg. Solo para validar pipeline. No usar en producción. |

Para reemplazarlo, agrega un `.mp3` real en `news/` sin el sufijo `_test`.
