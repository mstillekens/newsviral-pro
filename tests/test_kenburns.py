from video_compositor import _still_scene_filter


def test_still_scene_filter_has_zoompan():
    f = _still_scene_filter(v_in=0, idx=0, dur=6.0, width=1080, height=1920, fps=30)
    assert "zoompan" in f
    assert "[v0]" in f
    # push lento centrado (reusa la expresión de _render_ken_burns)
    assert "min(zoom+0.0008,1.15)" in f
