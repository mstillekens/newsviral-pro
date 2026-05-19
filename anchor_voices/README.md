# anchor_voices/

Drop your voice reference audio files here.

## Naming convention

```
<anchor_id>.<ext>
```

Examples:
- `don_polibruh.wav`
- `dona_chispas.mp3`
- `cuauh_banqueta.wav`
- `compa_caribe.wav`

The anchor IDs match the `id` field in `brand_style.py`.

## Requirements (XTTS v2)

- **Duration:** 6–30 seconds of clean speech
- **Format:** WAV (preferred), MP3, M4A, OGG
- **Quality:** Single speaker, no background music, minimal echo/reverb
- **Language:** Same language as the target output (Spanish for this pipeline)
- Mic recordings are fine — enable `xtts_cleanup_voice` in Settings to denoise

## How it works

When you select **XTTS v2** in Settings:

1. The pipeline looks for `anchor_voices/<anchor_id>.wav` (or .mp3)
2. If found, it uploads the file to Replicate's Files API (cached after first upload)
3. The XTTS v2 model clones that voice for every scene narration

## Override via environment variable

Instead of a local file, you can point to any public URL:

```bash
# in your .env
XTTS_VOICE_DON_POLIBRUH=https://your-cdn.com/don_polibruh_sample.wav
XTTS_VOICE_DONA_CHISPAS=https://your-cdn.com/chispas_sample.wav
```

## Cost

~$0.088 per scene via `lucataco/xtts-v2` on Replicate.
A 5-scene video = ~$0.44 in voice alone (vs $0.10 with MiniMax).
Quality gain is significant for custom voices — worth it for brand consistency.
