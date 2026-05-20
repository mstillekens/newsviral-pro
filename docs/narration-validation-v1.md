# Narration Migration — Validation Guide v1

**Branch:** `claude/inspiring-zhukovsky-241c1d`
**Date:** 2026-05-20
**Migration:** MiniMax TTS → ElevenLabs `eleven_v3` with `previous_request_ids` chaining + full audio pipeline refactor

---

## What Changed (Summary)

| Area | Before | After |
|------|--------|-------|
| TTS engine | MiniMax `speech-02-hd` (parallel) | ElevenLabs `eleven_v3` (sequential, chained) |
| Context chaining | None — each scene cold-starts | `previous_request_ids` (up to 3 prior scenes) |
| Per-scene processing | `loudnorm + adelay=300ms + afade=400ms` | `afade=100ms` only |
| Scene concat | FFmpeg concat demuxer (stream-copy) | `acrossfade=d=0.15:c1=tri:c2=tri` |
| Final normalization | Per-scene loudnorm (inaccurate on 4–8s clips) | Two-pass loudnorm on full composite track |
| Script schema | `emotion` + flat text | `audio_tags` + `*emphasis*` + `[pause:X]` + `hook_type` + `open_loop` |
| Fallback | No fallback | `TTS_PROVIDER=minimax` or missing creds → MiniMax |

---

## Prerequisites

```bash
# Required env vars (add to .env)
TTS_PROVIDER=elevenlabs
ELEVENLABS_API_KEY=<your_key>
ELEVENLABS_VOICE_ID=<voice_id>   # e.g. pNInz6obpgDQGcFmaJgB (Adam)

# MiniMax fallback (already in .env)
MINIMAX_API_KEY=<your_key>
```

To force MiniMax (original behavior): set `TTS_PROVIDER=minimax` or leave `ELEVENLABS_API_KEY` empty.

---

## Automated Test Suite

```bash
# Fast tests (no FFmpeg required)
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/ -m "not slow" -q

# Audio pipeline tests (mocked FFmpeg)
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_audio_pipeline.py -m "not slow" -v

# ElevenLabs orchestrator tests (mocked httpx)
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_elevenlabs_orchestrator.py -v

# Narration tags tests
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_narration_tags.py -v

# Real FFmpeg tests (require ffmpeg + ffprobe in PATH, ~30s)
/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_audio_pipeline.py -m slow -v
```

Expected: **389 passed** (fast suite) + **2 passed** (slow suite, if FFmpeg available).

---

## Manual E2E Checklist

### 1. Run the diagnostic tool first

```bash
/Users/jr/projects/NewsViral/.venv/bin/python scripts/audit_narration.py \
  --video video_output/video_viral.mp4
```

This reports: LUFS global, peak LUFS delta across segments, silences >200ms,
and loudnorm two-pass measurement values.

**Accept criteria:**
- Global LUFS: −18 to −14 LUFS (broadcast range)
- Peak LUFS delta across scenes: < 3 dB
- Silences >200ms at junctions: 0

### 2. Generate a test video

Open `http://localhost:8000`, pick any news item, click **Generar**.
Monitor `logs/runs/<timestamp>/` for the new log entries:

```
[ElevenLabs] scene 1/3 — request_id=abc123
[ElevenLabs] scene 2/3 — chaining 1 prior request_ids
[ElevenLabs] scene 3/3 — chaining 2 prior request_ids
[_concat_with_crossfade] 3 scenes → acrossfade d=0.15
[_loudnorm_two_pass] pass1 measured_I=-20.1 measured_TP=-4.3
[_loudnorm_two_pass] pass2 applied linear=true
```

### 3. Perceptual audio check (listen to the output MP4)

| Check | Pass criterion |
|-------|---------------|
| Tone consistency | Same "voice feel" across all 3 scenes — no timbre shifts |
| Scene transitions | Smooth audio blend at junctions (no click, no 300ms silence) |
| Volume consistency | No scene sounds notably louder or quieter than others |
| Emphasis rendering | *starred words* in script → audible stress in TTS |
| Pause rendering | `[pause:X]` in script → audible beat before next phrase |
| Overall loudness | Comfortable listen on mobile speaker (not too quiet, not peaking) |

### 4. Verify schema fields in logs

Look for the script JSON logged by ScriptWriter. Confirm:

```json
{
  "escena_1": {
    "hook_type": "claim",           // non-empty for scene 1
    "open_loop": "¿Qué sigue?",     // non-empty for scenes 1..N-1
    "audio_tags": ["serious"],       // list, not "neutral" string
    "audio_script": "*Cinco* mil millones. [pause:0.4] Nadie lo esperaba.",
    ...
  }
}
```

### 5. MiniMax fallback test

```bash
# Force fallback by unsetting ElevenLabs creds
ELEVENLABS_API_KEY="" /Users/jr/projects/NewsViral/.venv/bin/python -c "
import asyncio
from replicate_orchestrator import ReplicateOrchestrator
orch = ReplicateOrchestrator.__new__(ReplicateOrchestrator)
# Should log: [TTS] ElevenLabs creds missing — falling back to MiniMax
"
```

---

## Rollback

```bash
# To revert to MiniMax for all videos without code changes:
echo "TTS_PROVIDER=minimax" >> .env

# Full rollback to main:
# (merge decision is the user's — see CLAUDE.md conventions)
```

---

## Known Limitations

1. **ElevenLabs `eleven_v3` is sequential** — N scenes take N sequential HTTP calls (~1–3s each). For 8-scene videos, TTS adds ~8–24s vs. MiniMax's parallel ~3s. This is by design (prosodic continuity requires sequential chaining).

2. **`previous_request_ids` window is capped at 3** — scenes 4+ only look back 3 scenes. Tested acceptable for typical 3–5 scene videos.

3. **Fallback is automatic but silent** — if ElevenLabs returns a non-200 on scene 1, the orchestrator logs a warning and falls back to MiniMax for all scenes. Check logs if audio sounds like old MiniMax style.

4. **acrossfade shortens audio, not video** — the composite video container duration equals the sum of scene durations (video concatenated without overlap). Audio is blended 0.15s at each junction; perceived gap is eliminated but total runtime = sum of scenes, not sum minus (N-1)×0.15.

---

## Files Modified (Full List)

| File | Phase | Change |
|------|-------|--------|
| `docs/narration-audit.md` | 1 | Formal root-cause audit (4 problems, exact line refs) |
| `scripts/audit_narration.py` | 1 | Diagnostic CLI: LUFS, peaks, silences, loudnorm measure |
| `replicate_orchestrator.py` | 2 | ElevenLabs adapter with `previous_request_ids` chaining; MiniMax fallback |
| `.env.example` | 2 | New vars: `TTS_PROVIDER`, `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` |
| `tests/test_elevenlabs_orchestrator.py` | 2 | 6 tests: chaining, fallback, provider routing |
| `video_compositor.py` | 3 | Remove per-scene loudnorm/adelay; add `_concat_with_crossfade` + `_loudnorm_two_pass` |
| `pytest.ini` | 3 | Add `slow` marker for real-FFmpeg tests |
| `tests/test_audio_pipeline.py` | 3 | 9 tests: filter assertions + duration + silence check |
| `narration_tags.py` | 4 | `apply_audio_tags`, `apply_tags_to_script_batch`, `emotion_to_audio_tags` |
| `script_writer.py` | 4 | 3 prompts + `_normalize_scenes` called in `write()`; `audio_tags`/`hook_type`/`open_loop` schema |
| `tests/test_narration_tags.py` | 4 | 21 tests for narration_tags module |
| `tests/test_script_writer_modes.py` | 4 | 6 new schema tests; `test_script_writer_voiceover.py` compat update |
