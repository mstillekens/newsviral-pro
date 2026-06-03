from cover_text import cover_text_for


class _S:  # stub Script-like
    def __init__(self, scenes): self.scenes = scenes


class _I:  # stub item
    def __init__(self, title): self.title = title


def test_cover_uses_hook_when_present():
    s = _S({"escena_1": {"on_screen_text": "PLAYA CERRADA EN TULUM"}})
    assert cover_text_for(s, _I("Cierran playa por marea roja en Tulum")) == "PLAYA CERRADA EN TULUM"


def test_cover_falls_back_to_title():
    s = _S({"escena_1": {"on_screen_text": ""}})
    assert cover_text_for(s, _I("Cierran playa")) == "Cierran playa"
