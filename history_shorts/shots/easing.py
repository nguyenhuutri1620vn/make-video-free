"""Easing curves for animated shots. Every curve maps 0 to 0 and 1 to 1 exactly."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Literal, cast, get_args

from history_shorts.config import EASE_NAMES as _EASE_NAMES
from history_shorts.config import AnimationSpec

Ease = Literal["linear", "in", "out", "in_out", "back", "anticipate", "settle"]
EASE_NAMES: tuple[str, ...] = _EASE_NAMES
assert set(EASE_NAMES) == set(get_args(Ease))  # keep config's names and the Literal in step

_SETTLE_WAVES = 2.5  # half-cycles of the damped ripple over the move


@lru_cache(maxsize=32)
def _back_constant(amount: float) -> float:
    """The back-curve constant ``c`` whose peak excess over 1 equals ``amount``."""
    if amount <= 0:
        return 0.0
    lo, hi = 0.0, 1.0
    while 4 * hi**3 / (27 * (hi + 1) ** 2) < amount:
        hi *= 2
    for _ in range(60):
        mid = (lo + hi) / 2
        if 4 * mid**3 / (27 * (mid + 1) ** 2) < amount:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def ease(name: Ease, u: float, spec: AnimationSpec) -> float:
    """Eased progress for ``u`` in [0, 1] (clamped); may leave [0, 1] for back/anticipate/settle."""
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    if name == "linear":
        return u
    if name == "in":
        return u * u * u
    if name == "out":
        return 1.0 - (1.0 - u) ** 3
    if name == "in_out":
        return 4 * u**3 if u < 0.5 else 1.0 - (2.0 - 2.0 * u) ** 3 / 2
    if name == "back":
        c = _back_constant(spec.back_overshoot)
        t = u - 1.0
        return 1.0 + (c + 1.0) * t**3 + c * t**2
    if name == "anticipate":
        c = _back_constant(spec.anticipation)
        return (c + 1.0) * u**3 - c * u**2
    if name == "settle":
        ripple = math.sin(_SETTLE_WAVES * math.pi * u) * (1.0 - u)
        return 1.0 - (1.0 - u) ** 3 + spec.settle_bounce * ripple
    raise ValueError(f"unknown ease {cast(str, name)!r}")
