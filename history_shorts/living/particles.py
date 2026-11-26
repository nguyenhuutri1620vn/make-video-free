"""Light particles over a living slide: falling lotus petals, drifting dust, rising embers,
and (2.5) drifting mist, rising smoke, falling rain and sweeping light rays.

Each particle moves on a smooth path that is periodic over the loop (``PARTICLE_LOOPS`` times
the ambient loop), so the sequence repeats without a seam. Particles stay inside the visual
region and fade out near its edges.
"""

from __future__ import annotations

import math
from functools import partial
from typing import Final

import numpy as np

from history_shorts.canvas import Canvas
from history_shorts.config import LivingSpec, Palette
from history_shorts.living.types import FloatRGBA, SpritePlane
from history_shorts.primitives import Box

PARTICLE_LOOPS: Final = 4  # a particle loop lasts this many ambient loops
EDGE_FADE: Final = 40.0  # px over which particles fade out at the region edges
SWAY_PX: Final = (12.0, 28.0)  # sideways sway range
DUST_WANDER: Final = (18.0, 30.0)  # vertical, horizontal wander of dust motes
# per kind: (rx, ry) size in px, alpha, vertical travel per loop (+1 down, -1 up, 0 wander)
SHAPES: Final = {
    "petals": ((6.0, 3.2), 0.85, 1),
    "dust": ((1.6, 1.6), 0.45, 0),
    "embers": ((2.2, 2.2), 0.8, -1),
}
# 2.5 kinds: soft procedural fields; the alpha ceiling of each is never exceeded
ALPHA_CEILING: Final = {"mist": 0.25, "smoke": 0.3, "rain": 0.35, "light_rays": 0.18}
MIST_BANDS: Final = (3, 5)  # inclusive count
MIST_SIGMA_Y: Final = (50.0, 110.0)  # px, band thickness
MIST_SIGMA_X: Final = 0.3  # of the region width
SMOKE_BLOBS: Final = (6, 10)
SMOKE_RADIUS: Final = (40.0, 75.0)  # px at the bottom
SMOKE_WIDEN: Final = 1.2  # relative growth of a blob over its rise
SMOKE_SWAY_PX: Final = (10.0, 30.0)
RAIN_STREAKS: Final = (60, 90)
RAIN_LENGTH: Final = (40.0, 90.0)  # px
RAIN_SLANT: Final = (0.18, 0.3)  # px sideways per px down
RAIN_PASSES: Final = 3  # times a streak crosses the region in one loop
RAIN_ALPHA: Final = (0.45, 1.0)  # of the ceiling, per streak
RAYS: Final = (2, 3)
RAY_SIGMA: Final = (40.0, 90.0)  # px across the band
RAY_SLANT: Final = 0.45  # px sideways per px down
RAY_TOP_BOOST: Final = 0.5  # how much brighter the top of a ray is than its foot
KINDS: Final = (*SHAPES, *ALPHA_CEILING)


def _edge(value: float, size: float) -> float:
    return max(0.0, min(1.0, value / EDGE_FADE, (size - value) / EDGE_FADE))


def _edge_fade(size: int) -> np.ndarray:
    """A 1-D ramp that is 0 at both ends of ``size`` and 1 from ``EDGE_FADE`` px in."""
    pos = np.arange(size, dtype=np.float64) + 0.5
    return np.clip(np.minimum(pos, size - pos) / EDGE_FADE, 0.0, 1.0)


def _wrap(delta: np.ndarray, period: float) -> np.ndarray:
    return (delta + period / 2) % period - period / 2


def _premul(alpha: np.ndarray, color: tuple[int, int, int]) -> FloatRGBA:
    """A premultiplied float RGBA crop of a flat ``color`` with the given alpha field."""
    rgb = alpha[..., None] * (np.asarray(color, dtype=np.float32) / 255)
    return np.concatenate([rgb, alpha[..., None]], axis=-1).astype(np.float32)


def _mist(params: np.ndarray, color: tuple[int, int, int], h: int, w: int, p: float) -> FloatRGBA:
    xs, ys = np.arange(w) + 0.5, np.arange(h)[:, None] + 0.5
    total = np.zeros((h, w))
    for y0, sy, amp, x0 in params:
        dx = _wrap(xs - (x0 + w * p), w)
        band = np.exp(-0.5 * ((ys - y0) / sy) ** 2) * np.exp(-0.5 * (dx / (MIST_SIGMA_X * w)) ** 2)
        total += amp * band
    alpha = np.minimum(total, ALPHA_CEILING["mist"]) * _edge_fade(h)[:, None] * _edge_fade(w)
    return _premul(alpha, color)


def _smoke(params: np.ndarray, color: tuple[int, int, int], h: int, w: int, p: float) -> FloatRGBA:
    xs, ys = np.arange(w) + 0.5, np.arange(h)[:, None] + 0.5
    total = np.zeros((h, w))
    for x0, r0, sway, phase, amp in params:
        t = (p + phase) % 1.0
        cy = h * (1.0 - t)
        r = r0 * (1.0 + SMOKE_WIDEN * t)
        cx = x0 + sway * math.sin(2 * math.pi * (t + phase))
        fade = math.sin(math.pi * t)  # in at the foot, out at the top
        blob = np.exp(-0.5 * ((ys - cy) / r) ** 2) * np.exp(-0.5 * ((xs - cx) / r) ** 2)
        total += amp * fade * blob
    alpha = np.minimum(total, ALPHA_CEILING["smoke"]) * _edge_fade(h)[:, None] * _edge_fade(w)
    return _premul(alpha, color)


def _rain(params: np.ndarray, color: tuple[int, int, int], h: int, w: int, p: float) -> FloatRGBA:
    acc = np.zeros((h, w))
    top, sides = _edge_fade(h), _edge_fade(w)
    for x0, y0, length, slant, strength in params:
        head = (y0 + RAIN_PASSES * h * p) % h
        steps = np.arange(int(length))  # one sample per px along the streak
        y = head - steps
        x = x0 + slant * y
        keep = (y >= 0) & (y < h - 1) & (x >= 0) & (x < w - 1)
        y, x, tail = y[keep], x[keep], 1.0 - steps[keep] / length  # bright head, faded tail
        iy, ix = y.astype(int), x.astype(int)
        fy, fx = y - iy, x - ix
        weight = strength * tail * top[iy] * sides[ix]
        for dy, dx, k in (
            (0, 0, (1 - fy) * (1 - fx)),
            (0, 1, (1 - fy) * fx),
            (1, 0, fy * (1 - fx)),
            (1, 1, fy * fx),
        ):
            np.add.at(acc, (iy + dy, ix + dx), weight * k)
    return _premul(np.minimum(acc, 1.0) * ALPHA_CEILING["rain"], color)


def _rays(params: np.ndarray, color: tuple[int, int, int], h: int, w: int, p: float) -> FloatRGBA:
    period = w + RAY_SLANT * h  # one sweep carries a band across the whole region
    ys, xs = np.arange(h)[:, None] + 0.5, np.arange(w) + 0.5
    along = xs + RAY_SLANT * ys  # position across the diagonal bands
    total = np.zeros((h, w))
    for c0, sigma, amp in params:
        d = _wrap(along - (c0 + period * p), period)
        total += amp * np.exp(-0.5 * (d / sigma) ** 2)
    boost = 1.0 - RAY_TOP_BOOST * ys / h
    alpha = np.minimum(total * boost, ALPHA_CEILING["light_rays"]) * _edge_fade(h)[:, None]
    return _premul(alpha * _edge_fade(w), color)


def _field_params(kind: str, rng: np.random.Generator, h: int, w: int) -> np.ndarray:
    """Per-element random parameters of a 2.5 kind, one row each."""
    if kind == "mist":
        n = int(rng.integers(MIST_BANDS[0], MIST_BANDS[1] + 1))
        cap = ALPHA_CEILING[kind]
        return np.stack(
            [
                rng.uniform(0.15 * h, 0.85 * h, n),
                rng.uniform(*MIST_SIGMA_Y, n),
                rng.uniform(0.6 * cap, cap, n),
                rng.uniform(0, w, n),
            ],
            axis=1,
        )
    if kind == "smoke":
        n = int(rng.integers(SMOKE_BLOBS[0], SMOKE_BLOBS[1] + 1))
        cap = ALPHA_CEILING[kind]
        return np.stack(
            [
                rng.uniform(0.25 * w, 0.75 * w, n),
                rng.uniform(*SMOKE_RADIUS, n),
                rng.uniform(*SMOKE_SWAY_PX, n),
                rng.uniform(0, 1, n),
                rng.uniform(0.7 * cap, cap, n),
            ],
            axis=1,
        )
    if kind == "rain":
        n = int(rng.integers(RAIN_STREAKS[0], RAIN_STREAKS[1] + 1))
        return np.stack(
            [
                rng.uniform(0, w, n),
                rng.uniform(0, h, n),
                rng.uniform(*RAIN_LENGTH, n),
                rng.uniform(*RAIN_SLANT, n),
                rng.uniform(*RAIN_ALPHA, n),
            ],
            axis=1,
        )
    n = int(rng.integers(RAYS[0], RAYS[1] + 1))
    cap = ALPHA_CEILING[kind]
    return np.stack(
        [
            rng.uniform(0, w + RAY_SLANT * h, n),
            rng.uniform(*RAY_SIGMA, n),
            rng.uniform(0.7 * cap, cap, n),
        ],
        axis=1,
    )


_FIELDS: Final = {"mist": _mist, "smoke": _smoke, "rain": _rain, "light_rays": _rays}


def _draw(
    params: np.ndarray, kind: str, color: tuple[int, int, int], h: int, w: int, p: float
) -> FloatRGBA:
    (rx, ry), alpha, travel = SHAPES[kind]
    cv = Canvas(w, h)
    for x0, y0, sway, freq, phase, wander in params:
        angle = 2 * math.pi * (freq * p + phase)
        x = x0 + sway * math.sin(angle)
        if travel:
            y = (y0 + travel * h * p) % h
        else:
            y = y0 + wander * math.sin(2 * math.pi * (p + phase))
        a = alpha * _edge(x, w) * _edge(y, h)
        if kind == "embers":
            a *= 0.6 + 0.4 * math.sin(2 * math.pi * (2 * p + phase)) ** 2
        if a <= 0:
            continue
        cv.save()
        cv.translate(x, y)
        cv.rotate(0.6 * math.sin(angle) if kind == "petals" else 0.0)
        cv.ellipse(0, 0, rx, ry).color(color, alpha=a).fill()
        cv.restore()
    rgb, mask = cv.to_premul()
    return np.concatenate([rgb, mask[..., None]], axis=-1).astype(np.float32)


def particle_sprite(
    kind: str,
    spec: LivingSpec,
    palette: Palette,
    rng: np.random.Generator,
    frames: int,
    region: Box,
) -> SpritePlane:
    """A sprite of ``spec.particle_count`` particles of ``kind`` filling ``region``;
    ``frames`` is the ambient loop length, the particle loop is ``PARTICLE_LOOPS`` times it."""
    if kind not in KINDS:
        raise ValueError(f"unknown particles {kind!r}; allowed: {', '.join(KINDS)}")
    h, w = int(region.y1 - region.y0), int(region.x1 - region.x0)
    if kind in _FIELDS:
        color = palette[spec.particle_colors[kind]]
        field = partial(_FIELDS[kind], _field_params(kind, rng, h, w), color, h, w)
        return SpritePlane(
            "near", (int(region.x0), int(region.y0)), (h, w), frames * PARTICLE_LOOPS, field
        )
    n = spec.particle_count
    params = np.stack(
        [
            rng.uniform(EDGE_FADE, w - EDGE_FADE, n),
            rng.uniform(0, h, n),
            rng.uniform(*SWAY_PX, n),
            rng.integers(1, 4, n).astype(np.float64),
            rng.uniform(0, 1, n),
            rng.uniform(*DUST_WANDER, n),
        ],
        axis=1,
    )
    color = palette[spec.particle_colors[kind]]
    render = partial(_draw, params, kind, color, h, w)
    return SpritePlane(
        "near", (int(region.x0), int(region.y0)), (h, w), frames * PARTICLE_LOOPS, render
    )
