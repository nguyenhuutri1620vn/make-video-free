"""Image planes (M13): a local illustration or photo drawn into the visual region.

``fill`` covers the whole visual region, cropped around the layer's ``focus`` and faded in
over ``feather_px`` at its top and bottom edges. ``frame`` fits the whole image, with its
double line, inside the visual region and the chrome's inner frame line (``frame_layout``),
and its first plane draws that line. The image is resampled with Lanczos on the 8-bit
source and composited premultiplied, so the drawer is linear in the background (living
slides recover it by drawing on black and white).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import numpy as np
from PIL import Image

from history_shorts import chrome
from history_shorts.canvas import Canvas
from history_shorts.compose import DrawContext, over
from history_shorts.config import ImageSpec, Theme
from history_shorts.image_config import slide_images
from history_shorts.image_load import load_source, to_premul
from history_shorts.layout import CANVAS_H, CANVAS_W, REGIONS, visual_point
from history_shorts.living.motion import ZOOM_STEP
from history_shorts.living.types import FloatRGBA
from history_shorts.primitives import Box, FloatImage, FloatMask
from history_shorts.scene_config import ImagePlaneLayer

from .registry import LayerDrawer, entry

if TYPE_CHECKING:
    from history_shorts.script_config import Slide

REGION: Final = "visual"
INNER_LINE_RATIO: Final = 1 / 3  # inner frame line width, relative to the outer line
PUSH_ZOOM: Final = 2  # push_in zooms twice the zoom_in step (``motion.camera``)


def _int_box(box: Box) -> tuple[int, int, int, int]:
    return round(box.x0), round(box.y0), round(box.x1), round(box.y1)


def frame_lines(spec: ImageSpec) -> float:
    """How far past the image the frame's outer line reaches (0 without lines)."""
    outer = float(spec.frame_width)
    return outer * INNER_LINE_RATIO + spec.frame_gap + outer if outer > 0 else 0.0


@dataclass(frozen=True, slots=True)
class _Camera:
    """The largest moves a living plane makes (``motion.camera``), in output px."""

    travel: float = 0.0  # pans; the idle drift of ``none`` is a fraction of it
    shake: float = 0.0  # added on hits, under any motion
    zoom: float = 0.0  # zoom_in and zoom_out, about the canvas centre
    push: float = 0.0  # push_in, about the focus point

    def lower(self, lo: float, centre: float, focus: float) -> float:
        """The smallest start of an edge that every move keeps at or above ``lo``."""
        return max(
            lo + self.travel + self.shake,
            (lo + self.shake + centre * self.zoom) / (1 + self.zoom),
            (lo + self.shake + focus * self.push) / (1 + self.push),
        )

    def upper(self, hi: float, centre: float, focus: float) -> float:
        """The largest end of an edge that every move keeps at or below ``hi``."""
        return min(
            hi - self.travel - self.shake,
            (hi - self.shake + centre * self.zoom) / (1 + self.zoom),
            (hi - self.shake + focus * self.push) / (1 + self.push),
        )

    def reach(self, start: float, end: float, centre: float, focus: float) -> tuple[float, float]:
        """How far an edge pair ``start``-``end`` can be carried by any move."""
        back = max(self.travel, (centre - start) * self.zoom, (focus - start) * self.push)
        ahead = max(self.travel, (end - centre) * self.zoom, (end - focus) * self.push)
        return start - self.shake - back, end + self.shake + ahead


def _camera(layer: ImagePlaneLayer, theme: Theme) -> _Camera:
    if not layer.living:
        return _Camera()
    spec = theme.living
    step = ZOOM_STEP * spec.zoom_factor[layer.depth]
    return _Camera(spec.travel_px[layer.depth], spec.shake_px, step, PUSH_ZOOM * step)


@dataclass(frozen=True, slots=True)
class FrameLayout:
    """Where an image sits: ``box`` (the picture), ``outer`` (with its frame lines) and
    ``reach`` (``outer`` under every camera move of its plane; ``outer`` on a still slide)."""

    box: Box
    outer: Box
    reach: Box


def _limits(theme: Theme) -> Box:
    """The box a framed image's outer line, wherever it moves, stays in: the visual region
    and the chrome's inner frame line, less ``frame_margin``, and the caption band below."""
    region, margin = REGIONS[REGION], theme.image.frame_margin
    inner = chrome.FRAME_INNER_INSET + chrome.FRAME_INNER_WIDTH / 2
    bottom = region.y1 - margin - chrome.caption_band(theme) - margin
    return Box(
        max(region.x0, inner) + margin,
        region.y0 + margin,
        min(region.x1, CANVAS_W - inner) - margin,
        bottom,
    )


def frame_layout(layer: ImagePlaneLayer, theme: Theme) -> FrameLayout:
    """The image's boxes in canvas pixels (``box`` whole pixels)."""
    if layer.fit == "fill":
        region = Box(*_int_box(REGIONS[REGION]))
        return FrameLayout(region, region, region)
    lines = frame_lines(theme.image)
    limits, cam = _limits(theme), _camera(layer, theme)
    fx, fy = visual_point(*layer.focus)
    cx, cy = CANVAS_W / 2, CANVAS_H / 2
    ax0 = math.ceil(cam.lower(limits.x0, cx, fx) + lines)
    ay0 = math.ceil(cam.lower(limits.y0, cy, fy) + lines)
    ax1 = max(ax0 + 1, math.floor(cam.upper(limits.x1, cx, fx) - lines))
    ay1 = max(ay0 + 1, math.floor(cam.upper(limits.y1, cy, fy) - lines))
    w, h = load_source(layer.file).size
    scale = min((ax1 - ax0) / w, (ay1 - ay0) / h)
    dw = min(ax1 - ax0, max(1, round(w * scale)))
    dh = min(ay1 - ay0, max(1, round(h * scale)))
    x0 = ax0 + (ax1 - ax0 - dw) // 2
    y0 = ay0 + (ay1 - ay0 - dh) // 2
    box = Box(x0, y0, x0 + dw, y0 + dh)
    outer = Box(box.x0 - lines, box.y0 - lines, box.x1 + lines, box.y1 + lines)
    rx0, rx1 = cam.reach(outer.x0, outer.x1, cx, fx)
    ry0, ry1 = cam.reach(outer.y0, outer.y1, cy, fy)
    return FrameLayout(box, outer, Box(rx0, ry0, rx1, ry1))


def image_box(layer: ImagePlaneLayer, theme: Theme) -> Box:
    """The drawn photo or illustration box, in whole canvas pixels."""
    return frame_layout(layer, theme).box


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


def plane_rgba(layer: ImagePlaneLayer, theme: Theme) -> tuple[FloatRGBA, Box]:
    """The plane's premultiplied RGBA pixels and the canvas box they cover (no frame)."""
    spec = theme.image
    src = load_source(layer.file)
    box = image_box(layer, theme)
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
    rgba, box = plane_rgba(layer, ctx.theme)
    x0, y0, x1, y1 = _int_box(box)
    out = img.copy()
    region = out[y0:y1, x0:x1]
    region[:] = rgba[..., :3] + region * (1 - rgba[..., 3:4])
    if layer.fit == "frame" and layer.first:
        out = _draw_frame(out, box, ctx.theme.image, ctx)
    return out


def _erode(a: FloatMask, before: int, after: int, axis: int) -> FloatMask:
    """``out[i] = min(a[i - before : i + after + 1])`` along ``axis``, 0 beyond the ends."""
    if before <= 0 and after <= 0:
        return a
    pad = [(0, 0), (0, 0)]
    pad[axis] = (max(before, 0), max(after, 0))
    padded = np.pad(a, pad)
    n = a.shape[axis]
    out = a.copy()
    for k in range(max(before, 0) + max(after, 0) + 1):
        np.minimum(out, np.take(padded, range(k, k + n), axis=axis), out=out)
    return out


def _held(layer: ImagePlaneLayer, theme: Theme, box: Box, alpha: FloatMask) -> FloatMask:
    """``alpha`` where the plane covers it in every frame: eroded by how far its plane's
    camera can carry each edge (``_Camera.reach``; unchanged on a still slide)."""
    cam = _camera(layer, theme)
    fx, fy = visual_point(*layer.focus)
    rx0, rx1 = cam.reach(box.x0, box.x1, CANVAS_W / 2, fx)
    ry0, ry1 = cam.reach(box.y0, box.y1, CANVAS_H / 2, fy)
    left, right = math.ceil(box.x0 - rx0), math.ceil(rx1 - box.x1)
    top, bottom = math.ceil(box.y0 - ry0), math.ceil(ry1 - box.y1)
    # moved right by s <= ``right`` (left by <= ``left``), the plane covers i where it
    # covered i - s: a pixel is held if covered over [i - right, i + left]
    held = _erode(alpha, right, left, axis=1)
    return _erode(held, bottom, top, axis=0)


def photo_cover(slide: Slide, theme: Theme, moving: bool = False) -> FloatMask | None:
    """Coverage (0-1) of the slide's photos on the canvas, where the sheen is left out
    (a photo is a record: it gets the grain and the tone, not the painted glow); ``None``
    when the slide has no photo. With ``moving`` (a living slide's fixed sheen plane) only
    what the photo covers in every frame, so the ground it uncovers keeps its sheen."""
    photos = [layer for layer in slide_images(slide) if layer.kind == "photo"]
    if not photos:
        return None
    cover = np.zeros((CANVAS_H, CANVAS_W), dtype=np.float32)
    for layer in photos:
        rgba, box = plane_rgba(layer, theme)
        alpha = rgba[..., 3]
        if moving:
            alpha = _held(layer, theme, box, alpha)
        x0, y0, x1, y1 = _int_box(box)
        np.maximum(cover[y0:y1, x0:x1], alpha, out=cover[y0:y1, x0:x1])
    return cover


DRAWERS: dict[type, LayerDrawer] = dict([entry(ImagePlaneLayer, draw_image)])
