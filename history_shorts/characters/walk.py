"""A character's walk and turn in an animated shot (M14): pure functions of progress.

A walk moves the feet along a straight line with ``in_out`` easing and bobs the figure up
once per step: ``-walk_bob * height * |sin(pi * steps * u)|`` pixels, zero at both ends.
A turn squashes the figure horizontally through a cosine, 1 -> 0 -> -1; the mirror flips
where the scale crosses zero, half-way through the move.
"""

from __future__ import annotations

import math

from history_shorts.config import AnimationSpec
from history_shorts.shots.easing import ease

TURN_AT = 0.5  # the progress at which a turning figure's mirror flips


def walk_steps(duration: float, spec: AnimationSpec) -> int:
    """Whole steps of a walk lasting ``duration`` seconds (at least one)."""
    return max(1, round(duration / spec.walk_step_s))


def walk_offset(
    u: float,
    distance_px: float,
    spec: AnimationSpec,
    *,
    height: float = 0.0,
    steps: int = 1,
) -> tuple[float, float]:
    """(distance walked, vertical bob) in pixels at progress ``u`` (0..1, clamped) of a walk
    of ``distance_px`` by a figure ``height`` px tall taking ``steps`` steps; the bob is
    negative (up) or zero."""
    u = min(max(u, 0.0), 1.0)
    along = distance_px * ease("in_out", u, spec)
    bob = -spec.walk_bob * height * abs(math.sin(math.pi * steps * u))
    return along, (bob if bob != 0.0 else 0.0)


def turn_scale_x(u: float) -> float:
    """Horizontal scale of a turning figure at progress ``u`` (0..1, clamped): 1 -> 0 -> -1."""
    u = min(max(u, 0.0), 1.0)
    if u == 1.0:
        return -1.0
    return math.cos(math.pi * u)


__all__ = ["TURN_AT", "turn_scale_x", "walk_offset", "walk_steps"]
