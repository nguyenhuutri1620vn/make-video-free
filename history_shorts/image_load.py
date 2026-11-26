"""Decode local image files (M13) once per render run: oriented, RGBA, downscaled, cached.

Any Pillow mode (L, P, CMYK, RGB, RGBA, …) becomes RGBA after EXIF orientation is applied
(16-bit gray, Pillow's ``I;16`` or ``I``, is scaled to 8 bits first), and an image whose
long side passes ``max_side`` is downscaled with Lanczos on the 8-bit source. A file that
does not decode raises ``ImageUnreadable`` naming it. Both caches are keyed on the file's
path, modification time and ``max_side``, so an edited file is decoded again; returned
arrays are read-only and shared between callers.
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Final

import numpy as np
from PIL import Image, ImageOps

from history_shorts.errors import ImageUnreadable
from history_shorts.living.types import FloatRGBA

MAX_SIDE: Final = 2400  # px; the long side of a decoded image (the canvas is 1080 wide)
CACHE_SIZE: Final = 16
WIDE_GRAY_SCALE: Final = 257  # 65535 / 255: a 16-bit gray level to 8 bits
UNREADABLE: Final = (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError)


def _to_rgba(im: Image.Image) -> Image.Image:
    """RGBA of any mode; 16-bit gray is scaled down (``convert`` would clip it to white)."""
    if im.mode.startswith("I"):
        wide = np.asarray(im, dtype=np.float64) / WIDE_GRAY_SCALE
        im = Image.fromarray(np.clip(np.rint(wide), 0, 255).astype(np.uint8), "L")
    return im.convert("RGBA")


@functools.lru_cache(maxsize=CACHE_SIZE)
def _source(path: Path, mtime_ns: int, max_side: int) -> Image.Image:
    del mtime_ns  # part of the cache key only
    try:
        with Image.open(path) as opened:
            im = _to_rgba(ImageOps.exif_transpose(opened))
    except UNREADABLE as exc:
        raise ImageUnreadable(path, exc) from exc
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
