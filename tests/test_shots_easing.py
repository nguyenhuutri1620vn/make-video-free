"""Easing curves for animated shots (M14)."""

from __future__ import annotations

import pytest

from history_shorts.config import AnimationSpec
from history_shorts.shots.easing import EASE_NAMES, Ease, ease

SPEC = AnimationSpec()
GRID = [i / 1000 for i in range(1001)]


@pytest.mark.parametrize("name", EASE_NAMES)
def test_ease_endpoints_exact(name: Ease) -> None:
    assert ease(name, 0.0, SPEC) == 0.0
    assert ease(name, 1.0, SPEC) == 1.0


def test_back_overshoot_bounded() -> None:
    peak = max(ease("back", u, SPEC) for u in GRID)
    assert 1.0 < peak <= 1.0 + SPEC.back_overshoot + 1e-6


def test_anticipate_dips_below_zero_first() -> None:
    low = min(ease("anticipate", u, SPEC) for u in GRID)
    assert low < 0.0
    assert low >= -SPEC.anticipation - 1e-6


def test_in_out_symmetric() -> None:
    for u in GRID:
        assert ease("in_out", u, SPEC) + ease("in_out", 1 - u, SPEC) == pytest.approx(1.0, abs=1e-9)


@pytest.mark.parametrize("name", EASE_NAMES)
def test_ease_clamps_u_outside_0_1(name: Ease) -> None:
    assert ease(name, -0.5, SPEC) == ease(name, 0.0, SPEC)
    assert ease(name, 1.5, SPEC) == ease(name, 1.0, SPEC)
