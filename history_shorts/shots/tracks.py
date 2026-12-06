"""Pure motion tracks of an animated shot (M14): actor, param and camera values at a time.

Everything here is a function of its arguments: no I/O, no globals, no RNG. Times are
absolute seconds, like ``ShotSpan``. ``walk_to`` and ``action`` moves are not handled here.

Camera model: ``CameraView.center`` is the canvas point shown at the centre of the visual
region and ``zoom`` scales about it. The default view (zoom 1, centre ``CAMERA_HOME``) is the
centre of that region, so ``to_screen`` is the identity for it. Camera moves use the ordinary
``to`` keys: ``x``/``y`` set the centre, ``scale`` sets the zoom; ``follow`` eases the centre
onto an actor and then stays locked on it until the next camera move.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import cast

from history_shorts.config import AnimationSpec
from history_shorts.layout import REGIONS
from history_shorts.shots.easing import Ease, ease
from history_shorts.shots.model import CAMERA, ActorSpec, CameraView, Transform
from history_shorts.shots.timeline import AbsMove, ShotSpan

Point = tuple[float, float]
_VISUAL = REGIONS["visual"]
_SCREEN_CENTRE: Point = ((_VISUAL.x0 + _VISUAL.x1) / 2, (_VISUAL.y0 + _VISUAL.y1) / 2)
_MIRROR_AT = 0.5  # mirror flips half-way through its move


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
    mirror = cur.mirror
    if "mirror" in to and u >= _MIRROR_AT:
        mirror = int(to["mirror"])
    return Transform(
        x,
        y,
        _mix(cur.rotate, to["rotate"], e) if "rotate" in to else cur.rotate,
        _mix(cur.scale, to["scale"], e) if "scale" in to else cur.scale,
        _mix(cur.opacity, to["opacity"], e) if "opacity" in to else cur.opacity,
        mirror,
    )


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
    return cur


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


def camera_at(
    span: ShotSpan, t: float, spec: AnimationSpec, actors: Mapping[str, ActorSpec]
) -> CameraView:
    """The camera view at ``t``: the shot's view, then its camera moves in order."""
    moves = _moves_of(span, CAMERA)
    started = [m for m in moves if m.start <= t]
    if not started:
        return span.shot.camera
    return _camera_state(span, moves, len(started) - 1, t, spec, actors)


def screen_speed(
    span: ShotSpan, actor: ActorSpec, t: float, spec: AnimationSpec, fps: int
) -> float:
    """Screen-space distance the actor moves in one frame ending at ``t`` (px/frame)."""
    actors = {a.id: a for a in span.shot.actors}

    def screen(at: float) -> Point:
        pos = actor_at(span, actor, at, spec)
        return to_screen(camera_at(span, at, spec, actors), (pos.x, pos.y))

    a, b = screen(t - 1.0 / fps), screen(t)
    return math.hypot(b[0] - a[0], b[1] - a[1])
