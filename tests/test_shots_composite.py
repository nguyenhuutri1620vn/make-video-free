"""M14: the per-frame Cairo compositor of an animated shot."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from history_shorts.compose import DrawContext, SlideContext, render_slide
from history_shorts.config import load_script
from history_shorts.layout import CANVAS_H, CANVAS_W, REGIONS
from history_shorts.primitives import FloatImage
from history_shorts.scene import draw_layers
from history_shorts.scene.templates import expand
from history_shorts.shots.bake import BakedShot, bake_shot
from history_shorts.shots.composite import ShotFrames, depth_view
from history_shorts.shots.model import CameraView
from history_shorts.shots.timeline import ShotSpan, build_timeline
from tests.helpers.visual import srgb_to_lab

ScriptFactory = Callable[..., Path]
FPS = 10
DURATIONS = [1.5, 1.0]
ART = {"type": "artwork", "name": "turtle", "x": 600, "y": 1000, "scale": 0.5, "id": "turtle"}
VISUAL = REGIONS["visual"]


def _move(actor: str, **kw: Any) -> dict[str, Any]:
    return {"actor": actor, "at": 0.2, "for": 1.0, **kw}


def _setup(
    tmp_script: ScriptFactory,
    theme: Any,
    root: Path,
    moves: list[dict[str, Any]],
    tone: str = "none",
) -> tuple[Any, ShotSpan, BakedShot]:
    shots = {"s": {"scene": {"layers": [dict(ART)]}}}
    slides = [
        {"title": "Mở đầu", "shot": "s", "moves": moves, "tone": tone},
        {"title": "Tiếp theo", "subtitle": "Dòng phụ", "shot": "s"},
    ]
    script, _ = load_script(
        tmp_script(slides=slides, extra={"schema_version": "2.6", "shots": shots})
    )
    spans, issues = build_timeline(script, DURATIONS, theme.animation, FPS)
    assert not [i for i in issues if i.severity == "error"]
    return script, spans[0], bake_shot(spans[0], script, theme, root, FPS)


def _rgb(frame: bytes) -> np.ndarray[Any, np.dtype[np.uint8]]:
    assert len(frame) == CANVAS_W * CANVAS_H * 3
    return np.frombuffer(frame, dtype=np.uint8).reshape(CANVAS_H, CANVAS_W, 3)


def _visual(img: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    return img[VISUAL.y0 : VISUAL.y1, VISUAL.x0 : VISUAL.x1]


def _still(script: Any, theme: Any) -> np.ndarray[Any, np.dtype[np.uint8]]:
    expanded = expand(script.shots["s"].scene, theme)

    def draw(img: FloatImage, dctx: DrawContext) -> FloatImage:
        return draw_layers(img, expanded.layers, dctx)

    ctx = SlideContext(script, theme, 0, expanded.style, draw, False)
    return np.asarray(render_slide(ctx).convert("RGB"), dtype=np.uint8)


@pytest.mark.parametrize("tone", ["none", "warm"])
def test_rest_frame_matches_still_scene(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path, tone: str
) -> None:
    """At rest (identity camera, no move) nothing is resampled; the tolerance covers 8-bit
    compositing of the planes (bilinear filtering would add to it under a moving camera)."""
    later = [_move("turtle", to={"x": 750, "rotate": 20, "scale": 0.7})]  # sprite drawn at t=0
    script, span, baked = _setup(tmp_script, theme, tmp_path / "bake", later, tone)
    assert "turtle" in baked.sprites
    shot = _visual(_rgb(ShotFrames(baked, span, theme).frame(span.start))).astype(int)
    still = _visual(_still(script, theme)).astype(int)
    assert np.abs(shot - still).max() <= 4
    delta_e = np.linalg.norm(srgb_to_lab(shot.astype(np.uint8)) - srgb_to_lab(still), axis=-1)
    assert delta_e.mean() <= 2


def test_actor_moves_between_frames(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    _, span, baked = _setup(tmp_script, theme, tmp_path / "bake", [_move("turtle", to={"x": 750})])
    frames = ShotFrames(baked, span, theme)
    early, late = _rgb(frames.frame(0.1)), _rgb(frames.frame(1.3))
    changed = np.abs(_visual(early).astype(int) - _visual(late).astype(int)).sum(-1) > 30
    assert changed.sum() > 1000
    outside = np.ones((CANVAS_H, CANVAS_W), dtype=bool)
    outside[VISUAL.y0 : VISUAL.y1] = False
    assert np.array_equal(early[outside], late[outside])  # only the picture moves


def test_actor_is_clipped_to_visual_region(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    _, span, baked = _setup(tmp_script, theme, tmp_path / "bake", [_move("turtle", to={"y": 1250})])
    sprite = baked.sprites["turtle"]
    alpha = np.load(sprite.path, allow_pickle=False)[..., 3]
    rows = np.nonzero(alpha.max(axis=1) > 0.5)[0] + sprite.origin[1] + 250
    assert rows.min() < VISUAL.y1 < rows.max()  # the moved turtle straddles the edge
    t = 1.4
    with_actor = _rgb(ShotFrames(baked, span, theme).frame(t))
    without = _rgb(ShotFrames(replace(baked, sprites={}), span, theme).frame(t))
    assert np.array_equal(with_actor[VISUAL.y1 :], without[VISUAL.y1 :])
    assert not np.array_equal(with_actor[: VISUAL.y1], without[: VISUAL.y1])


def _footprint(frames: ShotFrames, bare: ShotFrames, t: float) -> int:
    diff = np.abs(_rgb(frames.frame(t)).astype(int) - _rgb(bare.frame(t)).astype(int))
    return int((diff.sum(-1) > 6).sum())


def test_fast_actor_gets_blur(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    fast = [_move("turtle", to={"x": 900}, ease="linear", **{"for": 0.3})]
    _, span, baked = _setup(tmp_script, theme, tmp_path / "bake", fast)
    t = 0.35
    bare_baked = replace(baked, sprites={})
    sharp_theme = replace(theme, animation=replace(theme.animation, blur_speed_px=1e9))
    blurred = _footprint(ShotFrames(baked, span, theme), ShotFrames(bare_baked, span, theme), t)
    sharp = _footprint(
        ShotFrames(baked, span, sharp_theme), ShotFrames(bare_baked, span, sharp_theme), t
    )
    assert blurred > sharp * 1.05
    # at rest the threshold is not reached: the same footprint either way
    rest = _footprint(ShotFrames(baked, span, theme), ShotFrames(bare_baked, span, theme), 0.0)
    rest_sharp = _footprint(
        ShotFrames(baked, span, sharp_theme), ShotFrames(bare_baked, span, sharp_theme), 0.0
    )
    assert rest == rest_sharp


def test_text_changes_only_at_slide_start(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    _, span, baked = _setup(tmp_script, theme, tmp_path / "bake", [])
    frames = ShotFrames(baked, span, theme)
    second = span.slide_starts[1]
    fade = theme.animation.text_fade_s
    a, b = _rgb(frames.frame(0.0)), _rgb(frames.frame(second - 1 / FPS))
    assert np.array_equal(a, b)  # nothing changes inside slide 0
    mid, after = _rgb(frames.frame(second + fade / 2)), _rgb(frames.frame(second + fade + 0.01))
    assert not np.array_equal(a, after)
    assert np.array_equal(_visual(a), _visual(after))  # text only, not the picture
    text = REGIONS["title"]
    region = (slice(text.y0, text.y1), slice(text.x0, text.x1))
    d_mid = np.abs(mid[region].astype(int) - a[region].astype(int)).sum()
    d_after = np.abs(after[region].astype(int) - a[region].astype(int)).sum()
    assert 0 < d_mid < d_after  # cross-fading
    assert np.array_equal(after, _rgb(frames.frame(span.end - 0.01)))


def test_frame_is_deterministic(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    _, span, baked = _setup(tmp_script, theme, tmp_path / "bake", [_move("turtle", to={"x": 800})])
    one, two = ShotFrames(baked, span, theme), ShotFrames(baked, span, theme)
    for t in (0.0, 0.55, 1.2):
        assert one.frame(t) == two.frame(t) == one.frame(t)


def test_picture_is_finished_by_finish_frame(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    _, span, baked = _setup(tmp_script, theme, tmp_path / "bake", [_move("turtle", to={"x": 800})])
    frames = ShotFrames(baked, span, theme)
    picture = frames.picture(0.7)
    assert (picture.get_width(), picture.get_height()) == (CANVAS_W, CANVAS_H)
    assert frames.finish_frame(picture, 0.7) == frames.frame(0.7)


@pytest.mark.parametrize("depth", ["far", "mid", "near"])
def test_depth_view_scales_the_camera(theme: Any, depth: str) -> None:
    home = CameraView()
    assert depth_view(home, depth, theme.living) == home
    view = depth_view(CameraView(1.4, (640.0, 720.0)), depth, theme.living)
    f = theme.living.zoom_factor[depth]
    assert view.zoom == pytest.approx(1 + 0.4 * f)
    assert view.center == pytest.approx((540 + 100 * f, 720.0))
