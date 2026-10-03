from virality_scorer import score_virality, ViralityReport


def _scenes(hook="37 NEGOCIOS CERRADOS", opener="37 negocios cerraron hoy en Cancún.",
            body="Los 37 comercios bajaron cortinas por la marea roja.", n=3):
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
    # El opener REPITE el "37" (caso realista), pero el CUERPO no lo sustenta → clickbait.
    # El gate debe fallar escaneando solo escenas 2..N, no el opener.
    sc = _scenes(hook="37 NEGOCIOS CERRADOS", opener="37 negocios cerraron hoy en Cancún.",
                 body="Algo pasó sin cifras concretas.")
    r = score_virality(sc, duration_secs=25, has_audio=True, news_source="SIPSE")
    assert any("payoff" in g for g in r.gate_failures)


def test_band_thresholds():
    # sin source + sin stake en opener baja el score a regenerate
    weak = {"escena_1": {"on_screen_text": "HOLA", "voiceover_text": "bienvenidos amigos"},
            "escena_2": {"on_screen_text": "", "voiceover_text": "texto"},
            "escena_3": {"on_screen_text": "", "voiceover_text": "texto"}}
    r = score_virality(weak, duration_secs=25, has_audio=True, news_source="", min_score=65)
    assert r.band == "regenerate" or r.gate_failures


# ── Task 2 tests ──────────────────────────────────────────────────────────────
from unittest.mock import patch, MagicMock


def test_brain_activity_parses_json():
    from virality_scorer import run_brain_activity
    # Shape REAL del CLI: scores en params.analysis.scores; report en result_url.
    real = ('[{"id":"j","status":"completed","result_url":"http://r/report",'
            '"params":{"analysis":{"scores":{"overall_score":62,"hook_score":48,'
            '"sustain":80,"peak_second":1,"viral_potential":55}}}}]')
    fake = MagicMock(returncode=0, stdout=real, stderr="")
    with patch("virality_scorer.subprocess.run", return_value=fake):
        out = run_brain_activity("/tmp/x.mp4")
    assert out and out["overall"] == 62 and out["hook"] == 48 and out["sustain"] == 80
    assert out["report_url"] == "http://r/report"


def test_brain_activity_degrades_gracefully_when_cli_missing():
    from virality_scorer import run_brain_activity
    with patch("virality_scorer.subprocess.run", side_effect=FileNotFoundError()):
        assert run_brain_activity("/tmp/x.mp4") is None


def test_brain_activity_degrades_on_error():
    from virality_scorer import run_brain_activity
    fake = MagicMock(returncode=1, stdout="", stderr="Session expired")
    with patch("virality_scorer.subprocess.run", return_value=fake):
        assert run_brain_activity("/tmp/x.mp4") is None


# ── Task 3 tests ──────────────────────────────────────────────────────────────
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
               return_value={"overall": 60, "hook": 45, "sustain": 80}):
        status, rep = finalize_virality(r, "/tmp/x.mp4")
    assert status == "done" and rep.brain_activity is not None


def test_finalize_borderline_needs_review_when_brain_weak():
    from virality_scorer import finalize_virality, ViralityReport
    r = ViralityReport(score=70, band="borderline")
    with patch("virality_scorer.run_brain_activity",
               return_value={"overall": 30, "hook": 10, "sustain": 40}):
        status, _ = finalize_virality(r, "/tmp/x.mp4")
    assert status == "needs_review"


def test_finalize_regenerate_needs_review():
    from virality_scorer import finalize_virality, ViralityReport
    r = ViralityReport(score=40, band="regenerate")
    status, _ = finalize_virality(r, "/tmp/x.mp4")
    assert status == "needs_review"
