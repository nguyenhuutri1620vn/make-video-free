"""M14: pure actor, param and camera tracks."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import pytest

from history_shorts.config import AnimationSpec
from history_shorts.layout import PICTURE_WINDOW
from history_shorts.scene_config import LayerScene
from history_shorts.shots.model import (
    CAMERA,
    ActorSpec,
    CameraView,
    Move,
    Shot,
    Transform,
)
from history_shorts.shots.timeline import AbsMove, ShotSpan
from history_shorts.shots.tracks import (
    CameraJoin,
    actor_at,
    arc_point,
    camera_at,
    fill_view,
    param_at,
    screen_speed,
    to_screen,
)

SPEC = AnimationSpec()
VISUAL = PICTURE_WINDOW  # match fill sizes to the picture window


def _actor(x: float = 100.0, y: float = 700.0, id_: str = "a") -> ActorSpec:
    return ActorSpec(id_, "layer", 0, None, Transform(x, y), "mid")


def _move(actor: str, at: float, dur: float, **kw: Any) -> Move:
    kw.setdefault("ease", "linear")
    to = kw.pop("to", {})
    param = kw.pop("param", {})
    return Move(actor, at, dur, to=MappingProxyType(to), param=MappingProxyType(param), **kw)


def _span(
    actors: list[ActorSpec], moves: list[Move], end: float = 10.0, camera: CameraView | None = None
) -> ShotSpan:
    shot = Shot("s", LayerScene(()), tuple(actors), camera or CameraView())
    abs_moves = tuple(AbsMove(m, m.at, min(m.at + m.dur, end)) for m in moves)
    return ShotSpan(shot, 0.0, end, (0,), (0.0,), abs_moves, 0.0)


def test_actor_holds_rest_before_first_move() -> None:
    a = _actor()
    span = _span([a], [_move("a", 2.0, 1.0, to={"x": 300})])
    assert actor_at(span, a, 1.0, SPEC) == a.rest


def test_actor_holds_target_after_move() -> None:
    a = _actor()
    span = _span([a], [_move("a", 1.0, 1.0, to={"x": 300, "opacity": 0.5})])
    r = actor_at(span, a, 5.0, SPEC)
    assert (r.x, r.y, r.opacity) == (300, 700, 0.5)
    mid = actor_at(span, a, 1.5, SPEC)
    assert mid.x == pytest.approx(200)


def test_moves_chain_from_previous_target() -> None:
    a = _actor()
    span = _span(
        [a],
        [_move("a", 0.0, 1.0, to={"x": 300}), _move("a", 1.0, 1.0, to={"x": 500, "scale": 2})],
    )
    r = actor_at(span, a, 1.5, SPEC)
    assert r.x == pytest.approx(400) and r.scale == pytest.approx(1.5)


def test_arc_passes_through_endpoints() -> None:
    p0, p1 = (0.0, 0.0), (100.0, 0.0)
    assert arc_point(p0, p1, 0.5, 0.0) == pytest.approx(p0)
    assert arc_point(p0, p1, 0.5, 1.0) == pytest.approx(p1)
    # control point sits perpendicular to the chord, so the mid-curve bows off the line
    mid = arc_point(p0, p1, 0.5, 0.5)
    assert mid[0] == pytest.approx(50) and mid[1] == pytest.approx(25)


def test_arc_bend_zero_is_line() -> None:
    p0, p1 = (10.0, 20.0), (110.0, 70.0)
    for u in (0.0, 0.25, 0.7, 1.0):
        x, y = arc_point(p0, p1, 0.0, u)
        assert (x, y) == pytest.approx((10 + 100 * u, 20 + 50 * u))


def test_arc_move_follows_arc() -> None:
    a = _actor(0, 0)
    span = _span([a], [_move("a", 0.0, 1.0, to={"x": 100, "y": 0}, path="arc", bend=0.5)])
    r = actor_at(span, a, 0.5, SPEC)
    assert (r.x, r.y) == pytest.approx((50, 25))


def test_zero_length_move_jumps() -> None:
    a = _actor()
    span = _span([a], [_move("a", 2.0, 0.0, to={"x": 900, "mirror": -1})])
    assert actor_at(span, a, 1.99, SPEC).x == 100
    r = actor_at(span, a, 2.0, SPEC)
    assert r.x == 900 and r.mirror == -1


def test_mirror_switches_at_half() -> None:
    a = _actor()
    span = _span([a], [_move("a", 0.0, 1.0, to={"mirror": -1})])
    assert actor_at(span, a, 0.4, SPEC).mirror == 1
    assert actor_at(span, a, 0.6, SPEC).mirror == -1


def test_other_actors_and_action_moves_ignored() -> None:
    a, b = _actor(), _actor(id_="b")
    span = _span(
        [a, b],
        [_move("b", 0.0, 1.0, to={"x": 900}), _move("a", 0.0, 1.0, action="wave")],
    )
    assert actor_at(span, a, 5.0, SPEC) == a.rest


def test_param_interpolates_with_ease() -> None:
    a = _actor()
    span = _span([a], [_move("a", 0.0, 2.0, ease="in", param={"sway": 1.0})])
    base = {"sway": 0.0, "other": 5.0}
    assert param_at(span, "a", 1.0, SPEC, base)["sway"] == pytest.approx(0.125)
    assert param_at(span, "a", 3.0, SPEC, base)["sway"] == 1.0
    assert param_at(span, "other", 1.0, SPEC, base) == {}


def test_param_starts_from_layer_value() -> None:
    a = _actor()
    span = _span([a], [_move("a", 1.0, 2.0, param={"pit": 1.0})])
    base = {"pit": 0.6}
    assert param_at(span, "a", 0.5, SPEC, base) == {"pit": 0.6}
    assert param_at(span, "a", 1.0, SPEC, base)["pit"] == pytest.approx(0.6)
    assert param_at(span, "a", 3.0, SPEC, base)["pit"] == 1.0


def test_arc_negative_bend_bows_the_other_way() -> None:
    mid = arc_point((0.0, 0.0), (100.0, 0.0), -0.5, 0.5)
    assert mid[0] == pytest.approx(50) and mid[1] == pytest.approx(-25)


def test_camera_defaults_to_shot_view() -> None:
    view = CameraView(1.5, (300.0, 800.0))
    span = _span([_actor()], [], camera=view)
    assert camera_at(span, 3.0, SPEC, {}) == view


def test_default_view_is_identity() -> None:
    assert to_screen(CameraView(), (123.0, 456.0)) == pytest.approx((123.0, 456.0))
    view = CameraView(2.0, (300.0, 600.0))
    assert to_screen(view, (300.0, 600.0)) == pytest.approx((540.0, 720.0))
    assert to_screen(view, (400.0, 600.0)) == pytest.approx((740.0, 720.0))


def test_camera_to_move_zoom_and_center() -> None:
    span = _span([], [_move(CAMERA, 1.0, 2.0, to={"scale": 2.0, "x": 640})])
    v = camera_at(span, 2.0, SPEC, {})
    assert v.zoom == pytest.approx(1.5) and v.center == pytest.approx((590, 720))


def test_camera_follow_keeps_actor_in_visual_region() -> None:
    a = _actor(200, 600)
    moves = [
        _move("a", 0.0, 8.0, to={"x": 900, "y": 1000}),
        _move(CAMERA, 1.0, 3.0, ease="in_out", follow="a"),
    ]
    span = _span([a], moves, end=10.0, camera=CameraView(1.3, (540.0, 720.0)))
    actors = {a.id: a}
    for k in range(30):
        t = k * 10.0 / 29
        pos = actor_at(span, a, t, SPEC)
        _, sy = to_screen(camera_at(span, t, SPEC, actors), (pos.x, pos.y))
        assert VISUAL.y0 <= sy <= VISUAL.y1, (t, sy)


def test_camera_follow_locks_on_actor_after_move() -> None:
    a = _actor(300, 500)
    span = _span([a], [_move(CAMERA, 0.0, 1.0, follow="a")])
    v = camera_at(span, 2.0, SPEC, {"a": a})
    assert v.center == pytest.approx((300, 500))


def test_screen_speed_px_per_frame() -> None:
    a = _actor(0, 700)
    span = _span([a], [_move("a", 0.0, 1.0, to={"x": 300})])
    assert screen_speed(span, a, 0.5, SPEC, 30) == pytest.approx(10.0)
    assert screen_speed(span, a, 5.0, SPEC, 30) == 0.0


def test_tracks_are_pure() -> None:
    a = _actor()
    span = _span(
        [a],
        [
            _move("a", 0.0, 2.0, to={"x": 300}, param={"p": 2.0}),
            _move(CAMERA, 0.0, 2.0, follow="a"),
        ],
    )
    base = {"p": 1.0}
    calls = (
        lambda t: actor_at(span, a, t, SPEC),
        lambda t: param_at(span, "a", t, SPEC, base),
        lambda t: camera_at(span, t, SPEC, {"a": a}),
        lambda t: screen_speed(span, a, t, SPEC, 30),
    )
    for fn in calls:
        first = fn(1.0)
        fn(0.2)  # an interleaved call at another time must not change later results
        assert fn(1.0) == first
    assert base == {"p": 1.0}


def test_camera_join_pushes_in_and_holds() -> None:
    span = _span([], [])
    target = CameraView(3.0, (300.0, 600.0))
    join = CameraJoin(2.0, 3.0, target, into=True)
    assert camera_at(span, 1.9, SPEC, {}, (join,)) == span.shot.camera
    mid = camera_at(span, 2.5, SPEC, {}, (join,))
    assert mid.zoom == pytest.approx(2.0)  # in_out is half way at the middle
    assert camera_at(span, 3.0, SPEC, {}, (join,)) == target
    assert camera_at(span, 9.0, SPEC, {}, (join,)) == target


def test_camera_join_pulls_back_to_shot_view() -> None:
    span = _span([], [])
    target = CameraView(3.0, (300.0, 600.0))
    join = CameraJoin(0.0, 1.0, target, into=False)
    assert camera_at(span, 0.0, SPEC, {}, (join,)) == target
    assert camera_at(span, 0.5, SPEC, {}, (join,)).zoom == pytest.approx(2.0)
    assert camera_at(span, 1.0, SPEC, {}, (join,)) == span.shot.camera


@pytest.mark.parametrize("factor", [1.0, 0.5])
def test_fill_view_fits_box_in_visual_region(factor: float) -> None:
    centre, size = (300.0, 800.0), (200.0, 100.0)  # (w, h): width is the binding side
    view = fill_view(centre, size, factor, 1.0, CameraView())
    plane = CameraView(
        1 + (view.zoom - 1) * factor,
        (540 + (view.center[0] - 540) * factor, 720 + (view.center[1] - 720) * factor),
    )
    sx, sy = to_screen(plane, centre)
    assert (sx, sy) == pytest.approx(((VISUAL.x0 + VISUAL.x1) / 2, (VISUAL.y0 + VISUAL.y1) / 2))
    assert plane.zoom * size[0] == pytest.approx(VISUAL.x1 - VISUAL.x0)
    assert fill_view(centre, (5000.0, 5000.0), factor, 1.0, CameraView()).zoom == pytest.approx(1.0)


def test_fill_view_of_a_fixed_plane_is_the_shot_camera() -> None:
    own = CameraView(1.3, (500.0, 700.0))
    assert fill_view((300.0, 800.0), (200.0, 100.0), 0.0, 0.9, own) == own
