"""M14 Task 10: walk progress, walk bob and the turn squash, and their tracks."""

from __future__ import annotations

import math
from types import MappingProxyType
from typing import Any

import pytest

from history_shorts.characters.walk import turn_scale_x, walk_offset, walk_steps
from history_shorts.config import AnimationSpec
from history_shorts.scene_config import LayerScene
from history_shorts.shots.model import ActorSpec, CameraView, Move, Shot, Transform
from history_shorts.shots.timeline import AbsMove, ShotSpan
from history_shorts.shots.tracks import actor_at, walk_bob_at

SPEC = AnimationSpec()


def _actor(x: float = 300.0, y: float = 1100.0) -> ActorSpec:
    return ActorSpec("gen", "character", 0, None, Transform(x, y), "mid")


def _move(at: float, dur: float, **kw: Any) -> Move:
    kw.setdefault("ease", "linear")
    to = kw.pop("to", {})
    return Move("gen", at, dur, to=MappingProxyType(to), **kw)


def _span(actor: ActorSpec, moves: list[Move], end: float = 10.0) -> ShotSpan:
    shot = Shot("s", LayerScene(()), (actor,), CameraView())
    abs_moves = tuple(AbsMove(m, m.at, min(m.at + m.dur, end)) for m in moves)
    return ShotSpan(shot, 0.0, end, (0,), (0.0,), abs_moves, 0.0)


def test_walk_ends_at_target() -> None:
    assert walk_offset(0.0, 400.0, SPEC) == (0.0, 0.0)
    assert walk_offset(1.0, 400.0, SPEC) == (400.0, 0.0)
    assert walk_offset(0.5, 400.0, SPEC)[0] == pytest.approx(200.0)  # in_out: half at half
    assert walk_offset(0.25, 400.0, SPEC)[0] < 100.0  # eases in
    a = _actor()
    span = _span(a, [_move(1.0, 2.0, walk_to=(700.0, 1150.0))])
    assert actor_at(span, a, 0.5, SPEC) == a.rest
    mid = actor_at(span, a, 2.0, SPEC)
    assert (mid.x, mid.y) == pytest.approx((500.0, 1125.0))
    end = actor_at(span, a, 3.0, SPEC)
    assert (end.x, end.y) == (700.0, 1150.0)
    assert actor_at(span, a, 9.0, SPEC) == Transform(700.0, 1150.0)  # x, baseline only


def test_walk_bob_zero_at_ends() -> None:
    steps = walk_steps(1.8, SPEC)
    assert steps == 4  # 1.8 s / 0.45 s
    height = 400.0
    assert walk_offset(0.0, 300.0, SPEC, height=height, steps=steps)[1] == 0.0
    assert walk_offset(1.0, 300.0, SPEC, height=height, steps=steps)[1] == pytest.approx(0.0)
    peak = walk_offset(0.5 / steps, 300.0, SPEC, height=height, steps=steps)[1]
    assert peak == pytest.approx(-SPEC.walk_bob * height)  # up: negative y
    assert all(
        walk_offset(k / 50, 300.0, SPEC, height=height, steps=steps)[1] <= 0 for k in range(51)
    )
    assert walk_steps(0.1, SPEC) == 1  # never zero steps
    a = _actor()
    span = _span(a, [_move(1.0, 1.8, walk_to=(700.0, 1100.0))])
    assert walk_bob_at(span, a, 0.5, SPEC, height) == 0.0
    assert walk_bob_at(span, a, 1.0 + 0.5 * 1.8 / steps, SPEC, height) == pytest.approx(-6.0)
    assert walk_bob_at(span, a, 2.8, SPEC, height) == pytest.approx(0.0)
    assert walk_bob_at(span, a, 5.0, SPEC, height) == 0.0


def test_turn_flips_mirror_once() -> None:
    assert turn_scale_x(0.0) == 1.0
    assert turn_scale_x(0.5) == pytest.approx(0.0)
    assert turn_scale_x(1.0) == -1.0
    signs = [math.copysign(1, turn_scale_x(k / 40)) for k in range(41) if k != 20]
    assert sum(1 for p, q in zip(signs, signs[1:], strict=False) if p != q) == 1
    a = _actor()
    span = _span(a, [_move(0.0, 1.0, to={"mirror": -1})])
    seen = [actor_at(span, a, k / 20, SPEC) for k in range(21)]
    mirrors = [t.mirror for t in seen]
    assert sum(1 for p, q in zip(mirrors, mirrors[1:], strict=False) if p != q) == 1
    assert actor_at(span, a, 0.4, SPEC).mirror == 1
    assert actor_at(span, a, 0.6, SPEC).mirror == -1
    for k, t in enumerate(seen):
        assert t.mirror * t.squash == pytest.approx(turn_scale_x(k / 20))
    assert actor_at(span, a, 2.0, SPEC).squash == 1.0
    same = _span(a, [_move(0.0, 1.0, to={"mirror": 1})])  # no change of facing: no squash
    assert actor_at(same, a, 0.5, SPEC).squash == 1.0
