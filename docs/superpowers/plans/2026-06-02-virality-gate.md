# Gate de Viralidad — Plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development o superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Puntuar la viralidad del video antes de publicar y mandar a `needs_review` los flojos, con scorecard local (gratis, metadata) + Higgsfield `brain_activity` solo en banda borderline.

**Architecture:** Módulo nuevo `virality_scorer.py` (funciones puras + subprocess al CLI `higgsfield` para brain_activity, con degradación con gracia). Integración en el path VIVO: `mark_done_b` de `run_pipeline_phase_b` y el cierre de `_run_recompose` en `webapp/server.py`, reusando el branch `needs_review`. `run_video_pipeline` está MUERTO — no tocar.

**Tech Stack:** Python 3, pytest, subprocess (CLI higgsfield). Venv: `/Users/jr/projects/NewsViral/.venv/bin/python`. Tests: `… -m pytest <archivo> -v`.

**Spec:** `docs/superpowers/specs/2026-06-02-virality-gate-design.md`. Decisiones: brain_activity solo borderline (65-79); scorecard v1 metadata-only.

---

## File Structure
- **Create** `virality_scorer.py` — `ViralityReport`, `score_virality`, `run_brain_activity`, `finalize_virality`.
- **Modify** `webapp/server.py` — `mark_done_b` (Phase B ~:1103-1143) y cierre de `_run_recompose` (~:2046): computar y factorizar el gate.
- **Modify** `channel_engine/config.py` — `ExportConfig.virality_min_score` + `to_pipeline_kwargs`.
- **Modify** `video_config.py` — `virality_min_score` field (default 65).
- **Test** `tests/test_virality_scorer.py` (crear).

---

## Task 1: `virality_scorer.py` — scorecard local

**Files:** Create `virality_scorer.py`; Test `tests/test_virality_scorer.py`

- [ ] **Step 1: Write the failing test**

Crear `tests/test_virality_scorer.py`:
```python
from virality_scorer import score_virality, ViralityReport


def _scenes(hook="37 NEGOCIOS CERRADOS", opener="37 negocios cerraron hoy en Cancún.",
            body="La razón te sorprende.", n=3):
    sc = {"escena_1": {"on_screen_text": hook, "voiceover_text": opener}}
    for i in range(2, n + 1):
        sc[f"escena_{i}"] = {"on_screen_text": "", "voiceover_text": body}
    return sc


def test_good_video_scores_publish():
    r = score_virality(_scenes(), duration_secs=25, has_audio=True, news_source="SIPSE")
    assert isinstance(r, ViralityReport)
    assert not r.gate_failures
    assert r.band in ("publish", "borderline")
    assert r.score >= 65


def test_missing_hook_fails_gate():
    r = score_virality(_scenes(hook=""), duration_secs=25, has_audio=True, news_source="SIPSE")
    assert any("gancho" in g for g in r.gate_failures)


def test_out_of_band_duration_fails_gate():
    r = score_virality(_scenes(), duration_secs=120, has_audio=True, news_source="SIPSE")
    assert any("duración" in g for g in r.gate_failures)


def test_no_audio_fails_gate():
    r = score_virality(_scenes(), duration_secs=25, has_audio=False, news_source="SIPSE")
    assert any("audio" in g for g in r.gate_failures)


def test_promise_payoff_missing_fails_gate():
    # gancho dice "37" pero el cuerpo nunca lo sustenta
    sc = _scenes(hook="37 NEGOCIOS CERRADOS", body="Algo pasó sin números.")
    r = score_virality(sc, duration_secs=25, has_audio=True, news_source="SIPSE")
    assert any("payoff" in g for g in r.gate_failures)


def test_band_thresholds():
    # sin source + sin stake en opener baja el score a regenerate
    weak = {"escena_1": {"on_screen_text": "HOLA", "voiceover_text": "bienvenidos amigos"},
            "escena_2": {"on_screen_text": "", "voiceover_text": "texto"},
            "escena_3": {"on_screen_text": "", "voiceover_text": "texto"}}
    r = score_virality(weak, duration_secs=25, has_audio=True, news_source="", min_score=65)
    assert r.band == "regenerate" or r.gate_failures
```

- [ ] **Step 2: Run → FAIL**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_virality_scorer.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'virality_scorer'`.

- [ ] **Step 3: Implement**

Crear `virality_scorer.py`:
```python
"""Gate de viralidad pre-publicación: scorecard local (metadata) + Higgsfield
brain_activity como 2ª opinión solo en banda borderline. Ver
docs/superpowers/specs/2026-06-02-virality-gate-design.md y docs/higgsfield/02-virality-playbook.md §9.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

_STAKE_RE = re.compile(r"\d|¿|\?")
_QROO_PLACES = (
    "cancún", "cancun", "playa del carmen", "tulum", "chetumal", "cozumel",
    "quintana roo", "q. roo", "qroo", "bacalar", "holbox", "isla mujeres",
)


@dataclass
class ViralityReport:
    score: int = 0
    band: str = "regenerate"            # "publish" | "borderline" | "regenerate"
    gate_failures: list = field(default_factory=list)
    subscores: dict = field(default_factory=dict)
    brain_activity: Optional[dict] = None

    def to_dict(self) -> dict:
        return {
            "score": self.score, "band": self.band,
            "gate_failures": self.gate_failures, "subscores": self.subscores,
            "brain_activity": self.brain_activity,
        }


def _ordered(scenes: dict) -> list:
    def _idx(k):
        try:
            return int(k.rsplit("_", 1)[-1])
        except (ValueError, IndexError):
            return 99
    return [scenes[k] for k in sorted(scenes.keys(), key=_idx) if isinstance(scenes.get(k), dict)]


def score_virality(scenes: dict, duration_secs: float, has_audio: bool,
                   news_source: str, min_score: int = 65) -> ViralityReport:
    ordered = _ordered(scenes or {})
    s1 = ordered[0] if ordered else {}
    hook = (s1.get("on_screen_text") or "").strip()
    opener = (s1.get("voiceover_text") or "")
    dur = duration_secs or 0
    gate_failures = []

    # ── Gates duros ──
    if not hook:
        gate_failures.append("gancho on-screen ausente en escena 1")
    has_stake = bool(_STAKE_RE.search(opener)) or any(p in opener.lower() for p in _QROO_PLACES)
    if hook and not has_stake:
        gate_failures.append("el opener de la escena 1 no tiene cifra/pregunta/lugar")
    if not any((sc.get("voiceover_text") or "").strip() for sc in ordered):
        gate_failures.append("sin narración (no hay captions)")
    if not (12 <= dur <= 60):
        gate_failures.append(f"duración fuera de banda (12-60s): {dur}")
    if not has_audio:
        gate_failures.append("sin audio")
    nums = re.findall(r"\d+", hook)
    if nums:
        body = " ".join((sc.get("voiceover_text") or "") for sc in ordered[1:])
        if not any(n in body for n in nums):
            gate_failures.append(f"promesa-payoff: el número del gancho ({nums[0]}) no reaparece en el cuerpo")

    # ── Score ponderado (0-100) ──
    sub = {}
    sub["hook"] = 25 if (hook and has_stake) else (12 if hook else 0)
    covered = sum(1 for sc in ordered if (sc.get("voiceover_text") or "").strip())
    sub["captions"] = round(15 * covered / max(1, len(ordered)))
    last_txt = ((ordered[-1].get("voiceover_text") if ordered else "") or "").lower()
    sub["ending"] = 15 if any(w in last_txt for w in ("sigue", "seguimos", "comparte", "síguenos", "?")) else 8
    sub["credibility"] = 15 if (news_source or "").strip() else 5
    sub["duration"] = 15 if 22 <= dur <= 28 else (9 if 15 <= dur <= 45 else 3)
    sub["sound_off"] = 15 if hook else 5
    score = int(sum(sub.values()))

    if score >= 80:
        band = "publish"
    elif score >= min_score:
        band = "borderline"
    else:
        band = "regenerate"

    return ViralityReport(score=score, band=band, gate_failures=gate_failures, subscores=sub)
```

- [ ] **Step 4: Run → PASS**

Run: `/Users/jr/projects/NewsViral/.venv/bin/python -m pytest tests/test_virality_scorer.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add virality_scorer.py tests/test_virality_scorer.py
git commit -m "feat(virality): scorecard local (gates duros + score ponderado)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 2: `run_brain_activity` — Higgsfield Virality Predictor (degradación con gracia)

**Files:** Modify `virality_scorer.py`; Test `tests/test_virality_scorer.py`

- [ ] **Step 1: Write the failing test**

Añadir a `tests/test_virality_scorer.py`:
```python
from unittest.mock import patch, MagicMock


def test_brain_activity_parses_json():
    from virality_scorer import run_brain_activity
    fake = MagicMock(returncode=0, stdout='[{"overall_score":62,"peak_hook":{"second":1,"pct":48},"sustain":80}]', stderr="")
    with patch("virality_scorer.subprocess.run", return_value=fake):
        out = run_brain_activity("/tmp/x.mp4")
    assert out and out["overall"] == 62 and out["sustain"] == 80


def test_brain_activity_degrades_gracefully_when_cli_missing():
    from virality_scorer import run_brain_activity
    with patch("virality_scorer.subprocess.run", side_effect=FileNotFoundError()):
        assert run_brain_activity("/tmp/x.mp4") is None


def test_brain_activity_degrades_on_error():
    from virality_scorer import run_brain_activity
    fake = MagicMock(returncode=1, stdout="", stderr="Session expired")
    with patch("virality_scorer.subprocess.run", return_value=fake):
        assert run_brain_activity("/tmp/x.mp4") is None
```

- [ ] **Step 2: Run → FAIL** (`cannot import name 'run_brain_activity'`)

- [ ] **Step 3: Implement**

Añadir a `virality_scorer.py`:
```python
def run_brain_activity(video_path: str, timeout_s: int = 600) -> Optional[dict]:
    """Corre el Virality Predictor de Higgsfield sobre el mp4 final.

    `higgsfield generate create brain_activity --video <mp4> --wait --json`.
    Devuelve {overall, peak_hook_pct, peak_hook_s, sustain, report_url} o None
    si el CLI no está, no hay auth, o falla (degradación con gracia — nunca rompe).
    """
    try:
        proc = subprocess.run(
            ["higgsfield", "generate", "create", "brain_activity",
             "--video", video_path, "--wait", "--json"],
            capture_output=True, text=True, timeout=timeout_s,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
        logger.warning(f"brain_activity no disponible ({type(e).__name__}); usando solo score local")
        return None
    if proc.returncode != 0:
        logger.warning(f"brain_activity falló (rc={proc.returncode}): {proc.stderr[-200:]}")
        return None
    try:
        data = json.loads(proc.stdout)
        job = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else {})
        peak = job.get("peak_hook") or {}
        return {
            "overall": job.get("overall_score") or job.get("overall"),
            "peak_hook_pct": peak.get("pct"),
            "peak_hook_s": peak.get("second"),
            "sustain": job.get("sustain"),
            "report_url": job.get("report_url"),
        }
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as e:
        logger.warning(f"brain_activity output no parseable: {e}")
        return None
```

- [ ] **Step 4: Run → PASS** (`pytest tests/test_virality_scorer.py -v`)

- [ ] **Step 5: Commit**

```bash
git add virality_scorer.py tests/test_virality_scorer.py
git commit -m "feat(virality): run_brain_activity vía CLI higgsfield con degradación con gracia

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 3: `finalize_virality` — combinar y decidir status

**Files:** Modify `virality_scorer.py`; Test `tests/test_virality_scorer.py`

- [ ] **Step 1: Write the failing test**

```python
def test_finalize_publish_when_score_high():
    from virality_scorer import finalize_virality, ViralityReport
    r = ViralityReport(score=85, band="publish")
    status, rep = finalize_virality(r, "/tmp/x.mp4", min_score=65)
    assert status == "done" and rep.brain_activity is None  # no corre brain en publish


def test_finalize_needs_review_on_gate_failure():
    from virality_scorer import finalize_virality, ViralityReport
    r = ViralityReport(score=90, band="publish", gate_failures=["sin audio"])
    status, _ = finalize_virality(r, "/tmp/x.mp4")
    assert status == "needs_review"


def test_finalize_borderline_runs_brain_and_promotes():
    from virality_scorer import finalize_virality, ViralityReport
    r = ViralityReport(score=72, band="borderline")
    with patch("virality_scorer.run_brain_activity",
               return_value={"overall": 60, "peak_hook_pct": 45, "peak_hook_s": 1, "sustain": 80}):
        status, rep = finalize_virality(r, "/tmp/x.mp4")
    assert status == "done" and rep.brain_activity is not None


def test_finalize_borderline_needs_review_when_brain_weak():
    from virality_scorer import finalize_virality, ViralityReport
    r = ViralityReport(score=70, band="borderline")
    with patch("virality_scorer.run_brain_activity",
               return_value={"overall": 30, "peak_hook_pct": 10, "peak_hook_s": 3, "sustain": 40}):
        status, _ = finalize_virality(r, "/tmp/x.mp4")
    assert status == "needs_review"


def test_finalize_regenerate_needs_review():
    from virality_scorer import finalize_virality, ViralityReport
    r = ViralityReport(score=40, band="regenerate")
    status, _ = finalize_virality(r, "/tmp/x.mp4")
    assert status == "needs_review"
```

- [ ] **Step 2: Run → FAIL**

- [ ] **Step 3: Implement**

Añadir a `virality_scorer.py`:
```python
def finalize_virality(report: "ViralityReport", video_path: str, min_score: int = 65):
    """Decide el status final ('done' | 'needs_review') a partir del report.

    - gate duro fallido → needs_review.
    - band publish → done.
    - band regenerate → needs_review.
    - band borderline → corre brain_activity (2ª opinión) y promueve a done solo si
      overall>=50 y el peak_hook cae en seg 0-1 con pct>=40; si no, needs_review.
    Devuelve (status, report_actualizado_con_brain_activity).
    """
    if report.gate_failures:
        return "needs_review", report
    if report.band == "publish":
        return "done", report
    if report.band == "regenerate":
        return "needs_review", report
    # borderline → brain_activity
    brain = run_brain_activity(video_path)
    report.brain_activity = brain
    if brain is None:
        # sin señal neuronal: el score local borderline manda → needs_review (lado seguro)
        return "needs_review", report
    ok_overall = (brain.get("overall") or 0) >= 50
    ok_hook = (brain.get("peak_hook_s") in (0, 1)) and ((brain.get("peak_hook_pct") or 0) >= 40)
    return ("done", report) if (ok_overall and ok_hook) else ("needs_review", report)
```

- [ ] **Step 4: Run → PASS**

- [ ] **Step 5: Commit**

```bash
git add virality_scorer.py tests/test_virality_scorer.py
git commit -m "feat(virality): finalize_virality — combina local + brain y decide status

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 4: Config `virality_min_score` por canal

**Files:** Modify `channel_engine/config.py`, `video_config.py`; Test `tests/test_channel_engine.py`

- [ ] **Step 1: Write the failing test** (en `tests/test_channel_engine.py`)
```python
def test_export_has_virality_min_score_default():
    from channel_engine.config import ExportConfig
    assert ExportConfig().virality_min_score == 65
```

- [ ] **Step 2: Run → FAIL** (`AttributeError`)

- [ ] **Step 3: Implement**
- En `channel_engine/config.py` `ExportConfig` añadir: `virality_min_score: int = 65`.
- En `to_pipeline_kwargs` (devuelve el dict) añadir: `"virality_min_score": self.export.virality_min_score,`.
- En `video_config.py` `VideoConfig` añadir field `virality_min_score: int = 65` y en `from_options_dict` `virality_min_score=int(opts.get("virality_min_score", 65)),`.
- En `webapp/server.py`, en los bloques de override de canal (`run_pipeline_phase_a` y donde aplique), tras los otros `_kw.get(...)`, añadir:
  ```python
  if _kw.get("virality_min_score") and not opts.get("virality_min_score"):
      cfg.virality_min_score = _kw["virality_min_score"]
  ```

- [ ] **Step 4: Run → PASS** (`pytest tests/test_channel_engine.py tests/test_video_config.py -v`)

- [ ] **Step 5: Commit**
```bash
git add channel_engine/config.py video_config.py webapp/server.py tests/test_channel_engine.py
git commit -m "feat(virality): virality_min_score configurable por canal (default 65)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 5: Integrar el gate en `run_pipeline_phase_b` (`mark_done_b`)

**Files:** Modify `webapp/server.py` (~:1101-1143)

- [ ] **Step 1: Implementar (integración; verificación manual + suite)**

En `run_pipeline_phase_b`, ANTES del `def mark_done_b(s):` (~:1101, donde está `cover_path = elementos.get("cover")`), computar la viralidad:
```python
            # ---- Gate de viralidad ----
            from virality_scorer import score_virality, finalize_virality
            _final_video = music_video_path or overlays_video_path or str(archived)
            _scenes_for_vir = (load_state()["jobs"].get(job_id) or {}).get("scenes", {})
            virality_report = score_virality(
                _scenes_for_vir,
                duration_secs=quality_report.duration_secs or 0,
                has_audio=quality_report.has_audio,
                news_source=news_source,
                min_score=getattr(cfg, "virality_min_score", 65),
            )
            virality_status, virality_report = await asyncio.to_thread(
                finalize_virality, virality_report, _final_video,
                getattr(cfg, "virality_min_score", 65),
            )
```
Dentro de `mark_done_b`, tras `job_entry["quality"] = {...}` (~:1118) añadir:
```python
                job_entry["virality"] = virality_report.to_dict()
```
Y reemplazar el branch de status (~:1133-1143) para factorizar la viralidad. La regla: música de prueba O viralidad `needs_review` → `needs_review`:
```python
                uses_test_asset = bool(music_mix_report and music_mix_report.is_test_asset)
                _vir_block = virality_status == "needs_review"
                if (cfg.require_manual_approval and uses_test_asset) or _vir_block:
                    job_entry["status"] = "needs_review"
                    reasons = []
                    if cfg.require_manual_approval and uses_test_asset:
                        reasons.append("música de prueba")
                    if _vir_block:
                        gf = virality_report.gate_failures
                        reasons.append("viralidad baja: " + (", ".join(gf) if gf else f"score {virality_report.score}/100"))
                    job_entry["needs_review_reason"] = "; ".join(reasons)
                    _append_event(job_entry, "needs_review", "Requiere revisión: " + "; ".join(reasons))
                else:
                    job_entry["status"] = "done"
                    _append_event(job_entry, "done", f"Video generado (viralidad {virality_report.score}/100)")
```

- [ ] **Step 2: Verificar** — `… -m pytest tests/ -q` verde; revisar que el branch compila (`python -c "import ast; ast.parse(open('webapp/server.py').read())"`).

- [ ] **Step 3: Commit**
```bash
git add webapp/server.py
git commit -m "feat(virality): gate en Phase B mark_done_b (needs_review si baja viralidad)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Task 6: Integrar el gate en `_run_recompose`

**Files:** Modify `webapp/server.py` (~:1999-2050)

- [ ] **Step 1: Implementar** — Mismo patrón que Task 5, adaptado al cierre de `_run_recompose` (que hoy hace `j["status"] = "done"` en ~:2046 sin gate de viralidad). Tras su `quality_report` (~:1999) y antes de marcar `done`, computar `score_virality` + `finalize_virality` sobre el video final de recompose, guardar `j["virality"]`, y si `virality_status == "needs_review"` poner `j["status"] = "needs_review"` con razón en vez de `"done"`. Usar las escenas del job (`j.get("scenes", {})`) y `quality_report.duration_secs/has_audio`, `news_source = job.get("source","")`.

- [ ] **Step 2: Verificar** — `… -m pytest tests/ -q` verde + ast.parse de server.py.

- [ ] **Step 3: Commit**
```bash
git add webapp/server.py
git commit -m "feat(virality): gate también en recompose

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review
- **Cobertura del spec:** scorecard local (T1), brain_activity borderline + degradación (T2), combinación/decisión (T3), config umbral (T4), integración path vivo Phase B (T5) + recompose (T6). ✓
- **Placeholders:** ninguno; T1-T4 con código real, T5-T6 con anclas verbatim + reglas explícitas.
- **Consistencia de tipos:** `ViralityReport` (score:int, band:str, gate_failures:list, subscores:dict, brain_activity:dict|None); `score_virality(...)->ViralityReport`; `run_brain_activity(path)->dict|None`; `finalize_virality(report,path,min_score)->(status:str, report)`. Usados consistentes en integración.
- **Riesgo:** `run_brain_activity` shelea `higgsfield` (debe estar en PATH del server); cubierto por degradación con gracia (borderline es minoría; si falta → needs_review lado seguro). El cómputo de viralidad corre en `asyncio.to_thread` (brain_activity bloquea).

## Execution Handoff
Subagent-driven recomendado (T1-T4 = módulo puro, un implementer; T5-T6 = integración, otro). Controller-review entre planes + suite completa.
