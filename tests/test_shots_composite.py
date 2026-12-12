"""M14: the per-frame Cairo compositor of an animated shot."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from history_shorts.compose import DrawContext, SlideContext, render_slide
from history_shorts.config import load_script
from history_shorts.layout import CANVAS_H, CANVAS_W, PICTURE_WINDOW, REGIONS
from history_shorts.primitives import FloatImage
from history_shorts.scene import draw_layers
from history_shorts.scene.templates import expand
from history_shorts.shots.bake import BakedShot, bake_shot
from history_shorts.shots.composite import ShotFrames, _pixels, depth_view
from history_shorts.shots.model import CameraView
from history_shorts.shots.timeline import ShotSpan, build_timeline
from tests.helpers.visual import srgb_to_lab

ScriptFactory = Callable[..., Path]
FPS = 10
DURATIONS = [1.5, 1.0]
RIVER = {"type": "river", "y": 900, "height": 120}
ART = {"type": "artwork", "name": "turtle", "x": 600, "y": 1000, "scale": 0.5, "id": "turtle"}
VISUAL = PICTURE_WINDOW  # where the picture shows and joins


def _move(actor: str, **kw: Any) -> dict[str, Any]:
    return {"actor": actor, "at": 0.2, "for": 1.0, **kw}


def _setup(
    tmp_script: ScriptFactory,
    theme: Any,
    root: Path,
    moves: list[dict[str, Any]],
    tone: str = "none",
    shot: dict[str, Any] | None = None,
) -> tuple[Any, ShotSpan, BakedShot]:
    shots = {"s": shot or {"scene": {"layers": [dict(ART)]}}}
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
    quarter = _rgb(frames.frame(second + fade / 4))
    q_old = np.abs(quarter[region].astype(int) - a[region].astype(int)).sum()
    q_new = np.abs(quarter[region].astype(int) - after[region].astype(int)).sum()
    assert q_old < q_new  # a quarter in: only the old text shows, fading out
    assert np.array_equal(after, _rgb(frames.frame(span.end - 0.01)))


def test_text_fade_is_sequential(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    """At the middle of ``text_fade_s`` neither title shows: the old one has faded out and
    the new one starts fading in (never two different titles overlapping)."""
    _, span, baked = _setup(tmp_script, theme, tmp_path / "bake", [])
    frames = ShotFrames(baked, span, theme)
    second, fade = span.slide_starts[1], theme.animation.text_fade_s
    no_text = replace(baked, texts=(_blank(tmp_path),) * len(baked.texts))
    blank = _rgb(ShotFrames(no_text, span, theme).frame(second + fade / 2))
    mid = _rgb(frames.frame(second + fade / 2))
    text = REGIONS["title"]
    region = (slice(text.y0, text.y1), slice(text.x0, text.x1))
    assert np.abs(mid[region].astype(int) - blank[region].astype(int)).max() <= 1


def _blank(root: Path) -> Path:
    path = root / "blank_text.npy"
    np.save(path, np.zeros((CANVAS_H, CANVAS_W, 4), dtype=np.uint8), allow_pickle=False)
    return path


def test_camera_never_moves_pixels_outside_the_picture_window(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    """A zoomed camera changes only the picture window (inside the gold frame's inner rule,
    the visual region's rows); full-width layers never spill past the rules."""
    shot = {"scene": {"layers": [dict(RIVER, id="river"), dict(ART)]}}
    zoom = [_move("camera", to={"scale": 1.75, "y": 980})]
    _, span, baked = _setup(tmp_script, theme, tmp_path / "bake", zoom, shot=shot)
    frames = ShotFrames(baked, span, theme)
    rest, zoomed = _rgb(frames.frame(0.1)), _rgb(frames.frame(1.4))
    win = PICTURE_WINDOW
    outside = np.ones((CANVAS_H, CANVAS_W), dtype=bool)
    outside[int(win.y0) : int(win.y1), math.ceil(win.x0) : int(win.x1)] = False
    assert np.array_equal(rest[outside], zoomed[outside])
    inside = (slice(int(win.y0), int(win.y1)), slice(math.ceil(win.x0), int(win.x1)))
    assert not np.array_equal(rest[inside], zoomed[inside])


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


def _actor_pixels(frames: ShotFrames, bare: ShotFrames, t: float) -> FloatImage:
    """How much the actor changes each pixel of the picture at ``t``."""
    with_actor = _pixels(frames.picture(t))[..., :3].astype(np.float32)
    without = _pixels(bare.picture(t))[..., :3].astype(np.float32)
    weight: FloatImage = np.abs(with_actor - without).sum(-1)
    return weight


def _centroid_x(weight: FloatImage) -> float:
    xs = np.arange(weight.shape[1], dtype=np.float64)
    return float((weight.sum(axis=0) * xs).sum() / weight.sum())


def test_extra_actor_shows_its_declared_rest(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    """An extra actor rests where it is declared (x, y, scale, rotate, opacity), exactly like
    the same artwork as a scene layer turned and faded there by a move; then it moves."""
    rest = {"x": 500, "y": 900, "scale": 0.4, "rotate": 20, "opacity": 0.5}
    layer = {k: v for k, v in ART.items() if k != "id"}
    extra = {"scene": {"layers": [RIVER]}, "actors": [{"id": "t2", "layer": layer, **rest}]}
    away = [_move("t2", to={"x": 750})]
    _, span, baked = _setup(tmp_script, theme, tmp_path / "a", away, shot=extra)
    placed = {**layer, "x": 500, "y": 900, "scale": 0.4, "id": "t2"}
    scene = {"scene": {"layers": [RIVER, placed]}}
    turn = [_move("t2", to={"rotate": 20, "opacity": 0.5}, at=0.0, **{"for": 0.1})]
    _, span_b, baked_b = _setup(tmp_script, theme, tmp_path / "b", turn, shot=scene)
    a, b = ShotFrames(baked, span, theme), ShotFrames(baked_b, span_b, theme)
    pic_a = _pixels(a.picture(0.2)).astype(int)
    pic_b = _pixels(b.picture(0.2)).astype(int)
    assert np.abs(pic_a - pic_b).max() <= 2
    bare = ShotFrames(replace(baked, sprites={}), span, theme)
    start = _actor_pixels(a, bare, 0.2)
    end = _actor_pixels(a, bare, 1.4)
    assert start.sum() > 0
    assert _centroid_x(end) - _centroid_x(start) == pytest.approx(250, abs=2)


def test_waves_get_the_finish_as_on_the_still(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    """Waves lie under the sheen and grain and the gold frame over them, as on the still."""
    script, span, baked = _setup(tmp_script, theme, tmp_path / "bake", [])
    shot = _rgb(ShotFrames(baked, span, theme).frame(span.start)).astype(int)
    still = _still(script, theme).astype(int)
    chrome = np.load(baked.chrome, allow_pickle=False)[..., 3]
    text = np.load(baked.texts[0], allow_pickle=False)[..., 3]
    band = REGIONS["chrome"]
    free = (chrome == 0) & (text == 0)
    free[: band.y0] = False
    waves = np.load(baked.waves, allow_pickle=False)[..., 3] > 0
    assert (free & waves).sum() > 10000  # the comparison covers the waves
    assert np.abs(shot - still)[free].max() <= 2
