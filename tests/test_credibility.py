"""Tests para credibility_for_item — mapea el dominio de la fuente a 0-1
para el gating de lenguaje absoluto vs tentativo del guion.
"""
from credibility import credibility_for_item


def test_credible_outlet_scores_high():
    # sipse.com (QRoo) = 0.70, eluniversal.com.mx = 0.75 → ≥ umbral 0.7 (absoluto)
    assert credibility_for_item({"url": "https://sipse.com/noticia-cancun"}) >= 0.7
    assert credibility_for_item({"url": "https://www.eluniversal.com.mx/estados/x"}) >= 0.7


def test_unknown_domain_scores_low():
    # Desconocido → 0.4 (< 0.7 → tentativo)
    assert credibility_for_item({"url": "https://blog-random-12345.net/post"}) < 0.7


def test_missing_url_falls_back_low():
    assert credibility_for_item({}) < 0.7
    assert credibility_for_item({"url": ""}) < 0.7


def test_never_raises_on_bad_input():
    assert isinstance(credibility_for_item(None), float)
    assert isinstance(credibility_for_item({"url": None}), float)
