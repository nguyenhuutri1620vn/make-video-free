"""M14: baking a shot into background planes, actor sprites, parameter caches and loops."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from history_shorts.compose import STEP_FUNCTIONS, DrawContext, SlideContext, SlideState
from history_shorts.config import load_script
from history_shorts.errors import ValidationFailed
from history_shorts.layout import CANVAS_H, CANVAS_W
from history_shorts.living.planes import matte
from history_shorts.primitives import FloatImage
from history_shorts.scene import draw_layers
from history_shorts.scene.templates import expand
from history_shorts.shots.bake import PARAM_STEPS, BakedShot, Sprite, bake_shot
from history_shorts.shots.timeline import build_timeline

ScriptFactory = Callable[..., Path]
FPS = 10
SUN = {"type": "sun", "x": 300, "y": 420, "r": 70, "id": "sun"}
RIVER = {"type": "river", "y": 900, "height": 120, "id": "river"}
ART = {"type": "artwork", "name": "turtle", "x": 600, "y": 1000, "scale": 0.5, "id": "turtle"}


def _move(actor: str, **kw: Any) -> dict[str, Any]:
    return {"actor": actor, "at": 0.2, "for": 1.0, **kw}


def _load(
    tmp_script: ScriptFactory,
    moves: list[dict[str, Any]],
    layers: tuple[dict[str, Any], ...] = (ART,),  # the gold-leaf sun is slow to draw
    **shot: Any,
) -> tuple[Any, Any]:
    shots = {"s": {"scene": {"layers": [dict(layer) for layer in layers]}, **shot}}
    slides = [{"title": "A", "shot": "s", "moves": moves}, {"title": "B", "shot": "s"}]
    script, _ = load_script(
        tmp_script(slides=slides, extra={"schema_version": "2.6", "shots": shots})
    )
    return script, shots


def _bake(script: Any, theme: Any, root: Path) -> BakedShot:
    spans, issues = build_timeline(script, [1.5, 1.0], theme.animation, FPS)
    assert not [i for i in issues if i.severity == "error"]
    return bake_shot(spans[0], script, theme, root, FPS)


def _still_scene(script: Any, theme: Any) -> FloatImage:
    """The ground and scene steps of ``render_slide`` for the shot's scene (slide 0)."""
    expanded = expand(script.shots["s"].scene, theme)

    def draw(img: FloatImage, dctx: DrawContext) -> FloatImage:
        return draw_layers(img, expanded.layers, dctx)

    ctx = SlideContext(script, theme, 0, expanded.style, draw, False)
    state = SlideState(np.zeros((CANVAS_H, CANVAS_W, 3), dtype=np.float32))
    STEP_FUNCTIONS["ground"](ctx, state)
    STEP_FUNCTIONS["scene"](ctx, state)
    return state.array()


def _frame_plane_alpha(script: Any, theme: Any) -> Any:
    from history_shorts.chrome import draw_frame
    from history_shorts.living.planes import _canvas_rgba

    return _canvas_rgba(lambda cv: draw_frame(cv, theme.palette))[..., 3]


def _background(baked: BakedShot) -> FloatImage:
    img = np.zeros((CANVAS_H, CANVAS_W, 3), dtype=np.float32)
    for plane in baked.background:
        rgba = np.load(plane.path, allow_pickle=False)
        img = rgba[..., :3] + img * (1 - rgba[..., 3:])
    return img


def _paste(img: FloatImage, sprite: Sprite) -> FloatImage:
    rgba = np.load(sprite.path, allow_pickle=False)
    canvas = np.zeros((CANVAS_H, CANVAS_W, 4), dtype=np.float32)
    x0, y0 = sprite.origin
    h, w = sprite.size
    ys = slice(max(y0, 0), min(y0 + h, CANVAS_H))
    xs = slice(max(x0, 0), min(x0 + w, CANVAS_W))
    canvas[ys, xs] = rgba[ys.start - y0 : ys.stop - y0, xs.start - x0 : xs.stop - x0]
    out: FloatImage = canvas[..., :3] + img * (1 - canvas[..., 3:])
    return out


def test_background_excludes_actor_layers(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    script, _ = _load(tmp_script, [_move("turtle", to={"x": 700})])
    baked = _bake(script, theme, tmp_path / "bake")
    assert all(0 not in plane.layer_indices for plane in baked.background)
    assert set(baked.sprites) == {"turtle"}
    sprite = baked.sprites["turtle"]
    rgba = np.load(sprite.path, allow_pickle=False)
    assert rgba.dtype == np.float32 and rgba.shape == (*sprite.size, 4)
    assert rgba[..., 3].max() > 0.9
    covered = _paste(np.zeros((CANVAS_H, CANVAS_W, 3), np.float32), sprite).sum(-1) > 0.05
    diff = np.abs(_background(baked) - _still_scene(script, theme)).sum(-1)
    assert diff[covered].mean() > 0.05  # the turtle is not in the background


def test_actor_sprite_matches_still(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    script, _ = _load(tmp_script, [_move("turtle", to={"x": 700})])
    baked = _bake(script, theme, tmp_path / "bake")
    sprite = baked.sprites["turtle"]
    alpha = np.load(sprite.path, allow_pickle=False)[..., 3]
    border = np.concatenate([alpha[0], alpha[-1], alpha[:, 0], alpha[:, -1]])
    assert border.max() == 0  # the rotation margin is transparent
    ax, ay = sprite.anchor
    assert (sprite.origin[0] + ax, sprite.origin[1] + ay) == pytest.approx((600, 1000))
    composite = _paste(_background(baked), sprite)
    assert np.abs(composite - _still_scene(script, theme)).max() <= 1 / 255


def test_part_sprite_cut_from_artwork(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    script, _ = _load(tmp_script, [_move("turtle.p10", to={"x": 20})])
    baked = _bake(script, theme, tmp_path / "bake")
    assert set(baked.sprites) == {"turtle.p10"}
    part = baked.sprites["turtle.p10"]
    alpha = np.load(part.path, allow_pickle=False)[..., 3]
    assert 0 < (alpha > 0.5).sum()
    still = _still_scene(script, theme)
    layers = expand(script.shots["s"].scene, theme).layers
    dctx = DrawContext(theme, theme.palette, theme.seed, 0)
    turtle_alpha = matte(lambda img: draw_layers(img, layers, dctx), CANVAS_H, CANVAS_W)[..., 3]
    assert (alpha > 0.5).sum() < (turtle_alpha > 0.5).sum()  # one part, not the whole turtle
    covered = _paste(np.zeros((CANVAS_H, CANVAS_W, 3), np.float32), part).sum(-1) > 0.05
    background = _background(baked)
    assert np.abs(background - still).sum(-1)[covered].mean() > 0.01  # cut out of the layer
    assert np.abs(_paste(background, part) - still).mean() < 0.002  # and pasted back


def test_param_cache_quantised(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    moves = [_move("river", param={"height": 300}, ease="linear", **{"for": 0.5})]
    script, _ = _load(tmp_script, moves, (RIVER,))
    baked = _bake(script, theme, tmp_path / "bake")
    cache = baked.params["river"]
    assert cache.names == ("height",)
    values = [v[0] for v in cache.values]
    assert len(cache.paths) == len(values) <= PARAM_STEPS
    assert values == sorted(values) and values[0] == 120 and values[-1] == 300
    assert all(p.exists() for p in cache.paths)
    small = np.load(cache.paths[0], allow_pickle=False)[..., 3]
    large = np.load(cache.paths[-1], allow_pickle=False)[..., 3]
    assert small.shape == large.shape == cache.size
    assert (large > 0.1).sum() > (small > 0.1).sum() * 1.5


def test_param_steps_bound_long_moves(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    from history_shorts.shots.bake import param_values

    script, _ = _load(tmp_script, [_move("sun", param={"r": 400}, **{"for": 1.2})], (SUN, ART))
    spans, _ = build_timeline(script, [1.5, 1.0], theme.animation, 240)
    span = spans[0]
    found = param_values(span, script.shots["s"].actors[0], {"r": 70.0}, theme.animation, 240)
    assert len(found) <= PARAM_STEPS
    assert found[0] == (70.0,) and found[-1] == (400.0,)


@pytest.mark.parametrize(
    ("param", "expected"),
    [({"radius": 2}, '"radius"'), ({"kind": 1}, '"kind"'), ({"x": 2}, "transform property")],
)
def test_unknown_param_field_is_error(
    tmp_script: ScriptFactory, param: dict[str, float], expected: str
) -> None:
    with pytest.raises(ValidationFailed) as info:
        _load(tmp_script, [_move("sun", param=param)], (SUN, ART))
    text = "\n".join(str(i) for i in info.value.issues.errors)
    assert "slides[0].moves[0].param" in text and expected in text and '"sun"' in text


def test_param_on_part_actor_is_error(tmp_script: ScriptFactory) -> None:
    with pytest.raises(ValidationFailed) as info:
        _load(tmp_script, [_move("turtle.p3", param={"x": 2})])
    assert "turtle.p3" in str(info.value.issues.errors[0])


def test_chrome_text_sheen_grain(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    script, _ = _load(tmp_script, [])
    baked = _bake(script, theme, tmp_path / "bake")
    chrome = np.load(baked.chrome, allow_pickle=False)
    frame = np.load(baked.frame, allow_pickle=False)
    for layer in (chrome, frame):
        assert layer.dtype == np.uint8 and layer.shape == (CANVAS_H, CANVAS_W, 4)
    gold = _frame_plane_alpha(script, theme) > 0.5
    assert gold.any() and (frame[..., 3][gold] >= 127).all()  # the frame is in ``frame``
    waves = np.load(baked.waves, allow_pickle=False)
    assert waves.dtype == np.uint8 and waves.shape == (CANVAS_H, CANVAS_W, 4)
    apart = (waves[..., 3] > 0) & (_frame_plane_alpha(script, theme) == 0)
    assert apart.any() and (frame[..., 3][apart] == 0).all()  # waves are not in ``frame``
    assert (chrome[..., 3][gold] == 0).mean() > 0.9  # not in chrome (the seal may overlap)
    assert chrome[..., 3].max() == 255  # the seal
    assert len(baked.texts) == 2
    texts = [np.load(p, allow_pickle=False) for p in baked.texts]
    assert all(t.dtype == np.uint8 and t[..., 3].max() == 255 for t in texts)
    assert not np.array_equal(texts[0], texts[1])  # title "A" vs "B"
    assert (texts[0][..., :3] <= texts[0][..., 3:]).all()  # premultiplied
    sheen = np.load(baked.sheen, allow_pickle=False)
    grain = np.load(baked.grain, allow_pickle=False)
    assert sheen.shape == (CANVAS_H, CANVAS_W, 3) and 0 <= sheen.min() and sheen.max() <= 0.11
    assert grain.shape == (CANVAS_H, CANVAS_W) and abs(float(grain.mean()) - 1) < 0.01
    assert not baked.sprites and not baked.params and not baked.loops


def test_living_shot_stores_loops(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    living = replace(theme.living, loop_seconds=0.3, idle_loop_seconds=0.3)
    quick = replace(theme, living=living, video=replace(theme.video, fps=10))
    script, _ = _load(tmp_script, [], (SUN, ART), living=True, particles=["dust"])
    baked = _bake(script, quick, tmp_path / "bake")
    assert baked.loops
    indices = {i for plane in baked.background for i in plane.layer_indices}
    looped = {loop.layer_index for loop in baked.loops}
    assert not indices & looped
    for loop in baked.loops:
        frames = np.load(loop.path, allow_pickle=False, mmap_mode="r")
        assert frames.shape == (loop.frames, *loop.size, 4) and frames.dtype == np.uint8
        assert loop.loop_seconds == pytest.approx(loop.frames / quick.video.fps)
    still, _ = _load(tmp_script, [], (SUN, ART), particles=["dust"])
    assert not _bake(still, quick, tmp_path / "still").loops  # not living: baked still


def test_bake_is_deterministic(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    moves = [_move("turtle", to={"x": 700}), _move("river", param={"height": 200}, **{"for": 0.3})]
    script, _ = _load(tmp_script, moves, (RIVER, ART))
    first, second = tmp_path / "one", tmp_path / "two"
    _bake(script, theme, first)
    _bake(script, theme, second)
    names = sorted(p.relative_to(first) for p in first.rglob("*.npy"))
    assert names == sorted(p.relative_to(second) for p in second.rglob("*.npy"))
    assert len(names) > 5
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name


def test_character_actor_is_cut_from_its_layer(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    people = {
        "type": "characters",
        "baseline": 1100,
        "items": [
            {"role": "general", "x": 300, "height": 300, "id": "gen"},  # layer baseline
            {"role": "general", "x": 800, "baseline": 1100, "height": 300},
        ],
    }
    script, _ = _load(tmp_script, [_move("gen", to={"x": 400})], (people,))
    baked = _bake(script, theme, tmp_path / "bake")
    sprite = baked.sprites["gen"]
    anchor = (sprite.origin[0] + sprite.anchor[0], sprite.origin[1] + sprite.anchor[1])
    assert anchor == pytest.approx((300, 1100))
    assert sprite.origin[0] + sprite.size[1] < 800  # the other figure stays behind
    assert any(0 in plane.layer_indices for plane in baked.background)
    composite = _paste(_background(baked), sprite)
    assert np.abs(composite - _still_scene(script, theme)).max() <= 1 / 255


def test_layer_actor_without_its_moved_characters(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    crowd = {
        "type": "characters",
        "id": "crowd",
        "items": [{"role": "general", "x": 300, "height": 300, "id": "gen"}],
    }
    moves = [_move("crowd", to={"x": 10}), _move("gen", to={"x": 400})]
    script, _ = _load(tmp_script, moves, (crowd,))
    baked = _bake(script, theme, tmp_path / "bake")
    empty = np.load(baked.sprites["crowd"].path, allow_pickle=False)
    assert empty[..., 3].max() == 0  # the general is drawn once, in its own sprite
    composite = _paste(_paste(_background(baked), baked.sprites["crowd"]), baked.sprites["gen"])
    assert np.abs(composite - _still_scene(script, theme)).max() <= 1 / 255


def test_sheen_skips_photo_of_plain_slide(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    from PIL import Image

    photo = {"type": "image", "file": "a.png", "kind": "photo", "credit": "Ảnh: X"}
    slides = [{"title": "A", "scene": {"layers": [photo]}}]
    path = tmp_script(slides=slides, extra={"schema_version": "2.6"})
    Image.new("RGB", (1200, 1000), (120, 90, 60)).save(path.parent / "a.png")
    script, _ = load_script(path)
    spans, _ = build_timeline(script, [1.0], theme.animation, FPS)
    baked = bake_shot(spans[0], script, theme, tmp_path / "bake", FPS)
    sheen = np.load(baked.sheen, allow_pickle=False)
    visual = sheen[720, 540]  # centre of the visual region, under the photo
    assert visual.max() == 0
    assert sheen.max() > 0  # the sheen is still there elsewhere
