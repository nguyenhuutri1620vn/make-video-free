"""Decode local image files (M13) once per render run: oriented, RGBA, downscaled, cached.

Any Pillow mode (L, P, CMYK, RGB, RGBA, …) becomes RGBA after EXIF orientation is applied,
and an image whose long side passes ``max_side`` is downscaled with Lanczos on the 8-bit
source. Both caches are keyed on the file's path, modification time and ``max_side``, so an
edited file is decoded again; returned arrays are read-only and shared between callers.
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Final

import numpy as np
from PIL import Image, ImageOps

from history_shorts.living.types import FloatRGBA

MAX_SIDE: Final = 2400  # px; the long side of a decoded image (the canvas is 1080 wide)
CACHE_SIZE: Final = 16


@functools.lru_cache(maxsize=CACHE_SIZE)
def _source(path: Path, mtime_ns: int, max_side: int) -> Image.Image:
    del mtime_ns  # part of the cache key only
    with Image.open(path) as opened:
        im = ImageOps.exif_transpose(opened).convert("RGBA")
    w, h = im.size
    long = max(w, h)
    if long > max_side:
        scale = max_side / long
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
        im = im.resize(size, Image.Resampling.LANCZOS)  # Pillow premultiplies RGBA here
    return im


def load_source(path: Path, max_side: int = MAX_SIDE) -> Image.Image:
    """The 8-bit RGBA image (straight alpha), downscaled to ``max_side``; cached, do not mutate."""
    return _source(path, path.stat().st_mtime_ns, max_side)


def to_premul(im: Image.Image) -> FloatRGBA:
    """An 8-bit RGBA image as premultiplied float32 RGBA in 0..1."""
    arr = np.asarray(im.convert("RGBA"), dtype=np.float32) / np.float32(255)
    arr[..., :3] *= arr[..., 3:4]
    return np.asarray(arr, dtype=np.float32)


@functools.lru_cache(maxsize=CACHE_SIZE)
def _premul(path: Path, mtime_ns: int, max_side: int) -> FloatRGBA:
    arr = to_premul(_source(path, mtime_ns, max_side))
    arr.setflags(write=False)
    return arr


def load_image(path: Path, max_side: int = MAX_SIDE) -> FloatRGBA:
    """The image as read-only premultiplied float32 RGBA (h, w, 4), long side ≤ ``max_side``."""
    return _premul(path, path.stat().st_mtime_ns, max_side)
