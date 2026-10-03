"""Tests that _animate_single routes to Higgsfield when video_model is higgsfield-seedance-2."""
import asyncio
from unittest.mock import patch, AsyncMock

from replicate_orchestrator import ReplicateOrchestrator, ReplicateConfig


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def test_animate_single_routes_to_higgsfield(tmp_path):
    cfg = ReplicateConfig(
        api_token="x",
        video_model="higgsfield-seedance-2",
        video_aspect_ratio="9:16",
        skip_replicate=True,
    )
    orch = ReplicateOrchestrator(cfg)
    orch.output_dir = tmp_path
    with patch("replicate_orchestrator.is_generic_scene", return_value=False), \
         patch("replicate_orchestrator.animate_still_higgsfield",
               new=AsyncMock(return_value=str(tmp_path / "video_1.mp4"))) as m:
        out = _run(orch._animate_single("/tmp/img.png", "anchor talking to camera", 0))
    assert m.called
    assert out.endswith("video_1.mp4")
