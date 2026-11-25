"""Image planes (M13): a local illustration or photo drawn into the visual region.

``fill`` covers the whole visual region, cropped around the layer's ``focus`` and faded in
over ``feather_px`` at its top and bottom edges. ``frame`` fits the whole image inside the
region inset by ``frame_margin``, and its first plane draws a double line around it. The
image is resampled with Lanczos on the 8-bit source and composited premultiplied, so the
drawer is linear in the background (living slides recover it by drawing on black and white).
"""

from __future__ import annotations

from typing import Final

import numpy as np
from PIL import Image

from history_shorts.canvas import Canvas
from history_shorts.compose import DrawContext, over
from history_shorts.config import ImageSpec
from history_shorts.image_load import load_source, to_premul
from history_shorts.layout import CANVAS_H, CANVAS_W, REGIONS
from history_shorts.living.types import FloatRGBA
from history_shorts.primitives import Box, FloatImage
from history_shorts.scene_config import ImagePlaneLayer

from .registry import LayerDrawer, entry

REGION: Final = "visual"
INNER_LINE_RATIO: Final = 1 / 3  # inner frame line width, relative to the outer line


def _int_box(box: Box) -> tuple[int, int, int, int]:
    return round(box.x0), round(box.y0), round(box.x1), round(box.y1)


def _frame_area(spec: ImageSpec) -> Box:
    region, m = REGIONS[REGION], spec.frame_margin
    return Box(region.x0 + m, region.y0 + m, region.x1 - m, region.y1 - m)


def image_box(layer: ImagePlaneLayer, spec: ImageSpec) -> Box:
    """The drawn photo or illustration box, in whole canvas pixels."""
    if layer.fit == "fill":
        return Box(*_int_box(REGIONS[REGION]))
    w, h = load_source(layer.file).size
    area = _frame_area(spec)
    ax0, ay0, ax1, ay1 = _int_box(area)
    scale = min((ax1 - ax0) / w, (ay1 - ay0) / h)
    dw = min(ax1 - ax0, max(1, round(w * scale)))
    dh = min(ay1 - ay0, max(1, round(h * scale)))
    x0 = ax0 + (ax1 - ax0 - dw) // 2
    y0 = ay0 + (ay1 - ay0 - dh) // 2
    return Box(x0, y0, x0 + dw, y0 + dh)


def _crop(size: tuple[int, int], box: tuple[int, int], focus: tuple[float, float]) -> Box:
    """The source rectangle that covers ``box`` (w, h), centred on ``focus``, kept inside."""
    w, h = size
    bw, bh = box
    scale = max(bw / w, bh / h)
    cw, ch = bw / scale, bh / scale
    cx = min(max(focus[0] * w, cw / 2), w - cw / 2)
    cy = min(max(focus[1] * h, ch / 2), h - ch / 2)
    return Box(cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2)


def _feather(height: int, px: int) -> FloatRGBA:
    """A column of per-row factors fading in over ``px`` rows at the top and the bottom."""
    rows = np.arange(height, dtype=np.float32) + 0.5
    if px <= 0:
        return np.ones((height, 1, 1), dtype=np.float32)
    ramp = np.minimum(rows, height - rows) / px
    return np.asarray(np.clip(ramp, 0, 1)[:, None, None], dtype=np.float32)


def _resize(
    src: Image.Image, size: tuple[int, int], box: tuple[float, float, float, float] | None = None
) -> FloatRGBA:
    """Lanczos-resample ``src`` as premultiplied float channels (``F`` images, no 8-bit
    clipping of the filter's ringing), then clamp to valid premultiplied RGBA."""
    premul = to_premul(src)
    channels = [
        np.asarray(
            Image.fromarray(premul[..., c], "F").resize(size, Image.Resampling.LANCZOS, box=box),
            dtype=np.float32,
        )
        for c in range(4)
    ]
    out = np.stack(channels, axis=-1)
    # Ringing past full opacity: scale the pixel back to alpha 1, keeping its colour.
    over_one = np.maximum(out[..., 3:4], 1)
    out /= over_one
    alpha = np.clip(out[..., 3:4], 0, 1)
    return np.asarray(np.concatenate([np.clip(out[..., :3], 0, alpha), alpha], -1), np.float32)


def plane_rgba(layer: ImagePlaneLayer, spec: ImageSpec) -> tuple[FloatRGBA, Box]:
    """The plane's premultiplied RGBA pixels and the canvas box they cover (no frame)."""
    src = load_source(layer.file)
    box = image_box(layer, spec)
    x0, y0, x1, y1 = _int_box(box)
    size = (x1 - x0, y1 - y0)
    if layer.fit == "fill":
        crop = _crop(src.size, size, layer.focus)
        resized = _resize(src, size, (crop.x0, crop.y0, crop.x1, crop.y1))
        rgba = resized * _feather(size[1], spec.feather_px)
    else:
        rgba = _resize(src, size)
    return np.asarray(rgba, dtype=np.float32), box


def _draw_frame(img: FloatImage, box: Box, spec: ImageSpec, ctx: DrawContext) -> FloatImage:
    """Two lines around ``box``: a thin one next to it, then ``frame_gap``, then the outer."""
    outer = float(spec.frame_width)
    if outer <= 0:
        return img
    inner = outer * INNER_LINE_RATIO
    cv = Canvas(CANVAS_W, CANVAS_H)
    cv.color(ctx.palette[spec.frame_color])
    for offset, width in ((inner / 2, inner), (inner + spec.frame_gap + outer / 2, outer)):
        cv.rect(box.x0 - offset, box.y0 - offset, box.width + 2 * offset, box.height + 2 * offset)
        cv.stroke(width)
    return over(img, cv)


def draw_image(img: FloatImage, layer: ImagePlaneLayer, ctx: DrawContext, index: int) -> FloatImage:
    """Composite the plane over ``img``; ``index`` is unused (no randomness)."""
    del index
    spec = ctx.theme.image
    rgba, box = plane_rgba(layer, spec)
    x0, y0, x1, y1 = _int_box(box)
    out = img.copy()
    region = out[y0:y1, x0:x1]
    region[:] = rgba[..., :3] + region * (1 - rgba[..., 3:4])
    if layer.fit == "frame" and layer.first:
        out = _draw_frame(out, box, spec, ctx)
    return out


DRAWERS: dict[type, LayerDrawer] = dict([entry(ImagePlaneLayer, draw_image)])
