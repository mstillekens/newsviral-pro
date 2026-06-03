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
        # El número del gancho debe SUSTENTARSE en el CUERPO (escenas 2..N), no solo
        # repetirse en el opener — si solo está en el opener es clickbait sin payoff.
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
        # Shape REAL verificado (2026-06-03, `generate create brain_activity --json`):
        # los scores 0-100 viven en job["params"]["analysis"]["scores"].
        scores = (((job.get("params") or {}).get("analysis") or {}).get("scores")) or {}
        return {
            "overall": scores.get("overall_score"),
            "hook": scores.get("hook_score"),
            "peak_second": scores.get("peak_second"),
            "sustain": scores.get("sustain"),
            "viral_potential": scores.get("viral_potential"),
            "report_url": job.get("result_url"),
        }
    except (json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError) as e:
        logger.warning(f"brain_activity output no parseable: {e}")
        return None


def finalize_virality(report: "ViralityReport", video_path: str, min_score: int = 65):
    """Decide el status final ('done' | 'needs_review') a partir del report.

    - gate duro fallido → needs_review.
    - band publish → done.
    - band regenerate → needs_review.
    - band borderline → corre brain_activity (2ª opinión) y promueve a done solo si
      overall_score>=50 y hook_score>=40 (ambos 0-100); si no, needs_review.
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
    ok_hook = (brain.get("hook") or 0) >= 40
    return ("done", report) if (ok_overall and ok_hook) else ("needs_review", report)
