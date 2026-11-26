"""Lacquer materials: ground, gold leaf, eggshell inlay, and the sheen + grain finish.

Pure numpy/scipy functions. All randomness comes from the ``rng`` argument, drawn in a
fixed order, so the same generator state always gives the same pixels. Colours come from
the theme palette (C-07). The only surface finish is a warm sheen and fine grain (C-08).
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt
from numpy.random import Generator
from scipy.ndimage import binary_dilation, gaussian_filter
from scipy.spatial import cKDTree

from .config import Palette, SheenSpec, ToneSpec
from .layout import CANVAS_H, CANVAS_W
from .primitives import FloatImage, FloatMask

GROUND_NOISE_SCALE = 4  # low-frequency depth noise is made at 1/4 resolution
GROUND_NOISE_SIGMA = 18.0
GROUND_NOISE_AMOUNT = 0.10
GROUND_BOTTOM_BLEND = 0.30
GROUND_PROFILE_POWER = 1.5

GOLD_TONE_RANGE = (-0.09, 0.07)
GOLD_SHEEN_AMOUNT = 0.10
GOLD_SHEEN_PERIOD = 260.0
GOLD_GRAIN_AMOUNT = 0.04
GOLD_GRAIN_SIGMA = 0.8
GOLD_SEAM_WIDTH = 1.2
GOLD_SEAM_DARKEN = 0.82
GOLD_WORN_SCALE = 2  # worn-spot noise is made at 1/2 resolution
GOLD_WORN_SIGMA = 6.0
GOLD_WORN_SPREAD = 2.2
GOLD_WORN_DILATE = 3
GOLD_WORN_KEEP = 0.35

EGG_SHADE_RANGE = (-0.16, 0.02)
EGG_MIN_SEED_SEPARATION = 0.35  # of the cell size: closer seeds blur into one dark blob

FINISH_GRAIN_SIGMA = 0.7


def noise(h: int, w: int, sigma: float, rng: Generator) -> FloatMask:
    """Smoothed standard-normal noise, zero mean, scaled so that max |v| is 1."""
    n = gaussian_filter(rng.standard_normal((h, w)).astype(np.float32), sigma)
    n -= n.mean()
    return np.asarray(n / (np.abs(n).max() + 1e-6), dtype=np.float32)


def _cover(size: int, factor: int) -> int:
    """Smallest coarse size whose upsample by ``factor`` covers ``size`` pixels."""
    return max(1, -(-size // factor))


def _upsample(small: FloatMask, factor: int, h: int, w: int) -> FloatMask:
    """Nearest-neighbour upsample by an integer factor, cropped to (h, w).

    ``small`` must be at least ``ceil(h / factor)`` by ``ceil(w / factor)``.
    """
    big = np.kron(small, np.ones((factor, factor), dtype=np.float32))
    return np.asarray(big[:h, :w], dtype=np.float32)


def _colour(palette: Palette, key: str) -> FloatImage:
    return np.array(palette.rgb01(key), dtype=np.float32)


def lacquer_ground(
    rng: Generator,
    palette: Palette,
    top: str = "black",
    mid: str = "deep",
    bottom: str = "black",
    *,
    width: int = CANVAS_W,
    height: int = CANVAS_H,
) -> FloatImage:
    """Black-to-deep-to-black vertical ground with low-frequency depth variation."""
    y = np.linspace(0, 1, height, dtype=np.float32)[:, None, None]
    k = np.clip(np.sin(y * math.pi), 0, 1) ** GROUND_PROFILE_POWER
    base = _colour(palette, top) * (1 - k) + _colour(palette, mid) * k
    base = base * (1 - y * GROUND_BOTTOM_BLEND) + _colour(palette, bottom) * (
        y * GROUND_BOTTOM_BLEND
    )
    base = np.broadcast_to(base, (height, width, 3)).copy()
    low = noise(
        _cover(height, GROUND_NOISE_SCALE),
        _cover(width, GROUND_NOISE_SCALE),
        GROUND_NOISE_SIGMA,
        rng,
    )
    low = _upsample(low, GROUND_NOISE_SCALE, height, width)
    base *= (1 + GROUND_NOISE_AMOUNT * low)[..., None]
    return np.asarray(np.clip(base, 0, 1), dtype=np.float32)


def gold_leaf(
    rng: Generator,
    palette: Palette,
    tile: int,
    worn: float,
    under: str = "vermilion_dk",
    *,
    width: int = CANVAS_W,
    height: int = CANVAS_H,
) -> FloatImage:
    """Gold-leaf squares with tone jitter, seams, and worn spots showing the under-layer."""
    tiles_h, tiles_w = height // tile + 2, width // tile + 2
    tone = rng.uniform(*GOLD_TONE_RANGE, (tiles_h, tiles_w)).astype(np.float32)
    tone = np.kron(tone, np.ones((tile, tile), dtype=np.float32))[:height, :width]
    g = _colour(palette, "gold")[None, None, :] * (1 + tone[..., None])
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    g *= (1 + GOLD_SHEEN_AMOUNT * np.sin((xx + yy) / GOLD_SHEEN_PERIOD))[..., None]
    g *= (1 + GOLD_GRAIN_AMOUNT * noise(height, width, GOLD_GRAIN_SIGMA, rng))[..., None]
    seam = ((xx % tile) < GOLD_SEAM_WIDTH) | ((yy % tile) < GOLD_SEAM_WIDTH)
    g[seam] *= GOLD_SEAM_DARKEN
    wear = noise(
        _cover(height, GOLD_WORN_SCALE), _cover(width, GOLD_WORN_SCALE), GOLD_WORN_SIGMA, rng
    )
    wear = _upsample(wear, GOLD_WORN_SCALE, height, width)
    near_seam = binary_dilation(seam, iterations=GOLD_WORN_DILATE)
    worn_mask = (wear > 1 - worn * GOLD_WORN_SPREAD) & near_seam
    g[worn_mask] = g[worn_mask] * GOLD_WORN_KEEP + _colour(palette, under) * (1 - GOLD_WORN_KEEP)
    return np.asarray(np.clip(g, 0, 1), dtype=np.float32)


def _separated(pts: FloatImage, radius: float) -> npt.NDArray[np.bool_]:
    """Boolean keep-mask: of any two points closer than ``radius`` the later one is dropped.

    Two seeds that close make the whole region between them read as one gap-coloured blob.
    """
    drop = {max(a, b) for a, b in cKDTree(pts).query_pairs(r=radius)}
    keep = np.ones(len(pts), dtype=bool)
    keep[sorted(drop)] = False
    return keep


def eggshell_crop(
    rng: Generator, mask: FloatMask, palette: Palette, cell: int, gap: float
) -> tuple[FloatImage, tuple[int, int]]:
    """Voronoi eggshell mosaic of the mask's bounding box, plus the box's ``(y0, x0)`` offset.

    An empty mask gives a ``(0, 0, 3)`` crop at offset ``(0, 0)``.
    """
    ys, xs = np.nonzero(mask > 0.01)
    if len(ys) == 0:
        return np.zeros((0, 0, 3), dtype=np.float32), (0, 0)
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    gy, gx = np.mgrid[y0:y1:cell, x0:x1:cell]
    pts = np.stack([gy.ravel(), gx.ravel()], 1).astype(np.float32)
    pts += rng.uniform(0, cell, pts.shape)
    shade = rng.uniform(*EGG_SHADE_RANGE, len(pts)).astype(np.float32)  # drawn for every point
    keep = _separated(pts, EGG_MIN_SEED_SEPARATION * cell)
    pts, shade = pts[keep], shade[keep]
    tree = cKDTree(pts)
    py, px = np.mgrid[y0:y1, x0:x1]
    query = np.stack([py.ravel(), px.ravel()], 1)
    dist, idx = tree.query(query, k=2)
    edge = (dist[:, 1] - dist[:, 0]) < gap
    region = _colour(palette, "egg_tone")[None, :] * (1 + shade[idx[:, 0]])[:, None]
    region[edge] = _colour(palette, "egg_gap")
    return region.reshape(y1 - y0, x1 - x0, 3).astype(np.float32, copy=False), (y0, x0)


def eggshell(
    rng: Generator, mask: FloatMask, palette: Palette, cell: int, gap: float
) -> FloatImage:
    """Full-frame eggshell texture: the bounding-box crop on zeros."""
    h, w = mask.shape
    out = np.zeros((h, w, 3), dtype=np.float32)
    crop, (y0, x0) = eggshell_crop(rng, mask, palette, cell, gap)
    out[y0 : y0 + crop.shape[0], x0 : x0 + crop.shape[1]] = crop
    return out


def sheen_field(h: int, w: int, palette: Palette, sheen: SheenSpec) -> FloatImage:
    """The warm radial sheen that ``finish`` adds (living slides keep it as a fixed plane)."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt((xx - sheen.x) ** 2 + (yy - sheen.y) ** 2) / sheen.r
    glow = (np.clip(1 - d, 0, 1) ** 2 * sheen.strength)[..., None] * _colour(palette, "sheen")
    return np.asarray(glow, dtype=np.float32)


def unlit(glow: FloatImage, bare: FloatMask | None) -> FloatImage:
    """``glow`` without its share over ``bare`` (unchanged when ``bare`` is None)."""
    if bare is None:
        return glow
    return np.asarray(glow * (1 - bare)[..., None], dtype=np.float32)


def grain_field(h: int, w: int, rng: Generator, grain: float) -> FloatMask:
    """The multiplicative grain factor of ``finish``: 1 ± ``grain``."""
    return np.asarray(1 + grain * noise(h, w, FINISH_GRAIN_SIGMA, rng), dtype=np.float32)


def finish(
    img: FloatImage,
    rng: Generator,
    palette: Palette,
    sheen: SheenSpec,
    grain: float,
    bare: FloatMask | None = None,
) -> FloatImage:
    """Warm radial sheen (added) and very fine grain (multiplied); nothing else. The sheen
    is left out by ``bare`` (0-1, e.g. a photo's coverage), the grain is not."""
    h, w = img.shape[:2]
    out = img + unlit(sheen_field(h, w, palette, sheen), bare)
    out *= grain_field(h, w, rng, grain)[..., None]
    return np.asarray(np.clip(out, 0, 1), dtype=np.float32)


LUMA: tuple[float, float, float] = (0.299, 0.587, 0.114)  # Rec. 601 weights for saturation


ToneMatrix = tuple[tuple[float, float, float], ...]  # 3 rows: out_c = sum_j m[c][j] * in_j


def tone_matrix(tone: ToneSpec) -> ToneMatrix:
    """``tone_grade`` as a 3x3 matrix (it is linear before its clip), for FFmpeg's
    ``colorchannelmixer`` on living slides."""
    keep = tone.brightness * (1 - tone.strength)

    def row(c: int) -> tuple[float, float, float]:
        mix = keep * (1 - tone.saturation) + 2 * tone.strength * tone.tint[c] / 255.0
        own = keep * tone.saturation
        r, g, b = (mix * w for w in LUMA)
        return (r + own * (c == 0), g + own * (c == 1), b + own * (c == 2))

    return (row(0), row(1), row(2))


def tone_grade(img: FloatImage, tone: ToneSpec) -> FloatImage:
    """Colour grade for a slide ``tone`` (spec A.2.1): scale saturation around the luma, scale
    brightness, then mix in the tint colour by ``strength``."""
    luma = (img @ np.asarray(LUMA, dtype=np.float32))[..., None]
    out = luma + (img - luma) * tone.saturation
    out = out * tone.brightness
    tint = np.asarray(tone.tint, dtype=np.float32) / 255.0
    out = out * (1 - tone.strength) + tint * luma * 2 * tone.strength
    return np.asarray(np.clip(out, 0, 1), dtype=np.float32)
