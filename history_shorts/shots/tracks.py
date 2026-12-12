"""Pure motion tracks of an animated shot (M14): actor, param and camera values at a time.

Everything here is a function of its arguments: no I/O, no globals, no RNG. Times are
absolute seconds, like ``ShotSpan``. A ``walk_to`` move eases ``x`` and ``y`` (the baseline)
in and out (``characters.walk``); its bob is not part of the transform (``walk_bob_at``, which
needs the figure's height). An ``action`` move changes the pose, not the transform
(``shots.characters``). A move that flips ``mirror`` turns the actor: ``squash`` follows
``|turn_scale_x(u)|`` and the mirror flips half-way.

Camera model: ``CameraView.center`` is the canvas point shown at the centre of the visual
region and ``zoom`` scales about it. The default view (zoom 1, centre ``CAMERA_HOME``) is the
centre of that region, so ``to_screen`` is the identity for it. Camera moves use the ordinary
``to`` keys: ``x``/``y`` set the centre, ``scale`` sets the zoom; ``follow`` eases the centre
onto an actor and then stays locked on it until the next camera move.

A ``match`` transition adds its own camera (spec "Calls" 4): ``CameraJoin`` records, made by
the compositor, ease the view into an actor's fill view at the end of shot A and back out of
it at the start of shot B, over the camera moves.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import cast

from history_shorts.characters.walk import TURN_AT, turn_scale_x, walk_offset, walk_steps
from history_shorts.config import AnimationSpec
from history_shorts.layout import PICTURE_WINDOW
from history_shorts.shots.easing import Ease, ease
from history_shorts.shots.model import CAMERA, CAMERA_HOME, ActorSpec, CameraView, Transform
from history_shorts.shots.timeline import AbsMove, ShotSpan

Point = tuple[float, float]
_VISUAL = PICTURE_WINDOW  # the picture window: match fill sizing and the screen centre
_SCREEN_CENTRE: Point = ((_VISUAL.x0 + _VISUAL.x1) / 2, (_VISUAL.y0 + _VISUAL.y1) / 2)


@dataclass(frozen=True, slots=True)
class CameraJoin:
    """The automatic camera of a ``match`` join: over [``start``, ``end``] the view eases
    (``AnimationSpec.camera_ease``) from the shot's camera into ``view`` (``into``), or from
    ``view`` back out to the shot's camera; it holds ``view`` after a push-in ends."""

    start: float
    end: float
    view: CameraView
    into: bool


def fill_view(
    centre: Point, size: Point, factor: float, fill: float, own: CameraView
) -> CameraView:
    """The camera that shows a box of ``size`` (w, h) centred on canvas point ``centre`` at the
    middle of the visual region, as large as fits (``fill`` of it, never below zoom 1), for a
    plane whose parallax factor is ``factor`` (``composite.depth_view`` inverted). A plane
    that never moves (``factor`` <= 0) cannot be pushed into: the shot's ``own`` camera."""
    vw, vh = _VISUAL.x1 - _VISUAL.x0, _VISUAL.y1 - _VISUAL.y0
    plane = max(fill * min(vw / max(size[0], 1.0), vh / max(size[1], 1.0)), 1.0)
    if factor <= 0:
        return own
    return CameraView(
        1 + (plane - 1) / factor,
        (
            CAMERA_HOME[0] + (centre[0] - CAMERA_HOME[0]) / factor,
            CAMERA_HOME[1] + (centre[1] - CAMERA_HOME[1]) / factor,
        ),
    )


def to_screen(view: CameraView, point: Point) -> Point:
    """Canvas point -> screen point under ``view``."""
    cx, cy = view.center
    return (
        _SCREEN_CENTRE[0] + view.zoom * (point[0] - cx),
        _SCREEN_CENTRE[1] + view.zoom * (point[1] - cy),
    )


def arc_point(p0: Point, p1: Point, bend: float, u: float) -> Point:
    """Quadratic Bezier from ``p0`` to ``p1``; the control point is the chord midpoint pushed
    sideways by ``bend`` times the chord length (positive bends to the chord's left normal)."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    cx = (p0[0] + p1[0]) / 2 - bend * dy
    cy = (p0[1] + p1[1]) / 2 + bend * dx
    a, b, c = (1 - u) ** 2, 2 * u * (1 - u), u * u
    return (a * p0[0] + b * cx + c * p1[0], a * p0[1] + b * cy + c * p1[1])


def _progress(m: AbsMove, t: float) -> float | None:
    """Linear progress of ``m`` at ``t``; ``None`` before it starts, 1 once done."""
    if t < m.start:
        return None
    if m.end <= m.start or t >= m.end:
        return 1.0
    return (t - m.start) / (m.end - m.start)


def _mix(a: float, b: float, e: float) -> float:
    return a + (b - a) * e


def _apply_to(cur: Transform, m: AbsMove, u: float, spec: AnimationSpec) -> Transform:
    to = m.move.to
    e = ease(m.move.ease, u, spec)
    x, y = cur.x, cur.y
    if "x" in to or "y" in to:
        p1 = (to.get("x", cur.x), to.get("y", cur.y))
        if m.move.path == "arc":
            x, y = arc_point((cur.x, cur.y), p1, m.move.bend, e)
        else:
            x, y = _mix(cur.x, p1[0], e), _mix(cur.y, p1[1], e)
    mirror, squash = cur.mirror, cur.squash
    if "mirror" in to and int(to["mirror"]) != cur.mirror:
        squash = abs(turn_scale_x(u)) if u < 1.0 else 1.0
        if u >= TURN_AT:
            mirror = int(to["mirror"])
    return Transform(
        x,
        y,
        _mix(cur.rotate, to["rotate"], e) if "rotate" in to else cur.rotate,
        _mix(cur.scale, to["scale"], e) if "scale" in to else cur.scale,
        _mix(cur.opacity, to["opacity"], e) if "opacity" in to else cur.opacity,
        mirror,
        squash,
    )


def _walk(cur: Transform, m: AbsMove, u: float, spec: AnimationSpec) -> Transform:
    """``cur`` moved ``u`` of the way along ``m``'s walk: ``x`` and ``y`` only."""
    assert m.move.walk_to is not None
    e = walk_offset(u, 1.0, spec)[0]
    tx, ty = m.move.walk_to
    return replace(cur, x=_mix(cur.x, tx, e), y=_mix(cur.y, ty, e))


def _moves_of(span: ShotSpan, actor_id: str) -> list[AbsMove]:
    found = [m for m in span.moves if m.move.actor == actor_id]
    return sorted(found, key=lambda m: m.start)  # stable: ties keep timeline order


def actor_at(span: ShotSpan, actor: ActorSpec, t: float, spec: AnimationSpec) -> Transform:
    """The actor's transform at absolute time ``t``; each move starts where the last left off."""
    cur = actor.rest
    for m in _moves_of(span, actor.id):
        u = _progress(m, t)
        if u is None:
            break
        if m.move.to:
            cur = _apply_to(cur, m, u, spec)
        elif m.move.walk_to is not None:
            cur = _walk(cur, m, u, spec)
    return cur


def drawn_height(height: float, scale: float, drawn_scale: float) -> float:
    """On-canvas height of a figure ``height`` px tall as drawn at ``drawn_scale`` when the
    actor's scale is ``scale``: what its walk bob and FR-48 boxes both use."""
    return height * scale / drawn_scale


def walk_bob_at(
    span: ShotSpan, actor: ActorSpec, t: float, spec: AnimationSpec, height: float
) -> float:
    """Vertical bob (px, up is negative) at ``t`` of an actor ``height`` px tall: non-zero
    only while one of its ``walk_to`` moves runs."""
    for m in _moves_of(span, actor.id):
        if m.move.walk_to is None or not m.start <= t < m.end:
            continue
        u = (t - m.start) / (m.end - m.start)
        steps = walk_steps(m.end - m.start, spec)
        return walk_offset(u, 0.0, spec, height=height, steps=steps)[1]
    return 0.0


def param_at(
    span: ShotSpan, actor_id: str, t: float, spec: AnimationSpec, base: Mapping[str, float]
) -> Mapping[str, float]:
    """Animated parameters of ``actor_id`` at ``t``. ``base`` holds the layer's own field
    values; every parameter named by a move starts from its base value, so the result is
    complete (base values before the first move) at every ``t``."""
    moves = _moves_of(span, actor_id)
    values: dict[str, float] = {n: base[n] for m in moves for n in m.move.param}
    for m in moves:
        u = _progress(m, t)
        if u is None:
            break
        e = ease(m.move.ease, u, spec)
        for name, target in m.move.param.items():
            values[name] = _mix(values[name], target, e)
    return values


def _camera_state(
    span: ShotSpan,
    moves: Sequence[AbsMove],
    index: int,
    t: float,
    spec: AnimationSpec,
    actors: Mapping[str, ActorSpec],
) -> CameraView:
    """The view at ``t`` after the first ``index`` + 1 camera moves, starting at the shot view."""
    base = (
        span.shot.camera
        if index < 0
        else _camera_state(span, moves, index - 1, moves[index].start, spec, actors)
    )
    if index < 0:
        return base
    m = moves[index]
    u = _progress(m, t)
    if u is None:
        return base
    if m.move.follow is not None:
        target = actors.get(m.move.follow)
        if target is None:
            return base
        e = ease(cast(Ease, spec.camera_ease), u, spec)
        pos = actor_at(span, target, t, spec)
        return replace(
            base,
            center=(_mix(base.center[0], pos.x, e), _mix(base.center[1], pos.y, e)),
        )
    to = m.move.to
    e = ease(m.move.ease, u, spec)
    return CameraView(
        _mix(base.zoom, to["scale"], e) if "scale" in to else base.zoom,
        (
            _mix(base.center[0], to["x"], e) if "x" in to else base.center[0],
            _mix(base.center[1], to["y"], e) if "y" in to else base.center[1],
        ),
    )


def _join_weight(join: CameraJoin, t: float, spec: AnimationSpec) -> float:
    """How far ``join`` has taken the view towards its own view at ``t`` (0 to 1)."""
    if join.end <= join.start:
        u = 1.0 if t >= join.start else 0.0
    else:
        u = min(max((t - join.start) / (join.end - join.start), 0.0), 1.0)
    e = ease(cast(Ease, spec.camera_ease), u, spec)
    return e if join.into else 1.0 - e


def camera_at(
    span: ShotSpan,
    t: float,
    spec: AnimationSpec,
    actors: Mapping[str, ActorSpec],
    joins: Sequence[CameraJoin] = (),
) -> CameraView:
    """The camera view at ``t``: the shot's view, then its camera moves in order, then the
    automatic ``match`` camera of ``joins``."""
    moves = _moves_of(span, CAMERA)
    started = [m for m in moves if m.start <= t]
    view = (
        _camera_state(span, moves, len(started) - 1, t, spec, actors)
        if started
        else span.shot.camera
    )
    for join in joins:
        w = _join_weight(join, t, spec)
        if w > 0:
            view = CameraView(
                _mix(view.zoom, join.view.zoom, w),
                (
                    _mix(view.center[0], join.view.center[0], w),
                    _mix(view.center[1], join.view.center[1], w),
                ),
            )
    return view


def screen_speed(
    span: ShotSpan,
    actor: ActorSpec,
    t: float,
    spec: AnimationSpec,
    fps: int,
    joins: Sequence[CameraJoin] = (),
) -> float:
    """Screen-space distance the actor moves in one frame ending at ``t`` (px/frame)."""
    actors = {a.id: a for a in span.shot.actors}

    def screen(at: float) -> Point:
        pos = actor_at(span, actor, at, spec)
        return to_screen(camera_at(span, at, spec, actors, joins), (pos.x, pos.y))

    a, b = screen(t - 1.0 / fps), screen(t)
    return math.hypot(b[0] - a[0], b[1] - a[1])
