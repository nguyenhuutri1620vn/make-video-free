"""Series chrome shared by every slide: frame, waves, seal, tag pill, progress bar, footer.

Frame and waves are Cairo shapes drawn on a ``Canvas`` (composited onto the float buffer by
``compose``); seal, tag, progress bar and footer are Pillow drawings on the final image.
Geometry is copied from the approved prototype (``lac.frame``, ``lac.tag_pill``,
``lac.seal``, ``elements.waves``); every colour comes from the theme palette.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from PIL import Image, ImageDraw, ImageFilter

from history_shorts.canvas import Canvas
from history_shorts.config import Palette, Theme, WavesSpec
from history_shorts.image_config import slide_images
from history_shorts.layout import (
    CANVAS_H,
    CANVAS_W,
    SAFE_ZONE,
)
from history_shorts.layout import FRAME_INNER_INSET as FRAME_INNER_INSET  # re-exported
from history_shorts.layout import FRAME_INNER_WIDTH as FRAME_INNER_WIDTH  # re-exported
from history_shorts.primitives import Box
from history_shorts.text import font

if TYPE_CHECKING:
    from history_shorts.script_config import Slide

# --- frame -----------------------------------------------------------------------------
FRAME_OUTER_INSET: Final = 40
FRAME_OUTER_WIDTH: Final = 5.0
SCROLL_OUTER: Final = ((0, 70), (0, 20, 20, 0, 70, 0))  # M(0,70) C(0,20 20,0 70,0)
SCROLL_OUTER_WIDTH: Final = 2.5
SCROLL_INNER: Final = ((18, 54), (18, 30, 30, 18, 54, 18))  # M(18,54) C(18,30 30,18 54,18)
SCROLL_INNER_WIDTH: Final = 1.5
SCROLL_DOT_CENTER: Final = (30, 30)
SCROLL_DOT_RADIUS: Final = 6

# --- waves -----------------------------------------------------------------------------
WAVE_ROW_SPACING: Final = 46
WAVE_STEP: Final = 104
WAVE_RADII: Final = (46, 32, 18)
WAVE_ALPHA_START: Final = 0.9
WAVE_ALPHA_DROP: Final = 0.15
WAVE_LINE_WIDTH: Final = 2.0
WAVE_CREST: Final = 1.1  # control-point height as a multiple of the radius
WAVE_COLOR_KEYS: Final = ("gold", "gold_dk")

# --- seal (metrics are proportional to the theme's seal size; 118 is the reference) -------
SEAL_REF_SIZE: Final = 118.0
SEAL_FONT_REF: Final = 36
SEAL_LINE_PITCH_REF: Final = 46
SEAL_TOP_REF: Final = 14
SEAL_INSET_REF: Final = 8
SEAL_RADIUS_REF: Final = 10
SEAL_INNER_RADIUS_REF: Final = 6
SEAL_BORDER_WIDTH: Final = 3
SEAL_INNER_WIDTH: Final = 1

# --- tag pill --------------------------------------------------------------------------
TAG_PAD_X: Final = 26  # per side
TAG_EXTRA_HEIGHT: Final = 26
TAG_RADIUS: Final = 30
TAG_BORDER_WIDTH: Final = 2
TAG_TEXT_DY: Final = 10
TAG_SEAL_GAP: Final = 12  # minimum clearance between seal and pill
TAG_RIGHT_MARGIN: Final = 58

# --- progress bar and footer (spec §8.2, amended) ---------------------------------------
PROGRESS_Y: Final = 1540
PROGRESS_HEIGHT: Final = 4
PROGRESS_X0: Final = 80
PROGRESS_X1: Final = 930
PROGRESS_TRACK_ALPHA: Final = 0.4
FOOTER_CENTER_X: Final = 540
FOOTER_TOP: Final = 1830


# --------------------------------------------------------------------------------------
# Frame and waves (Cairo)
# --------------------------------------------------------------------------------------


def draw_frame(cv: Canvas, palette: Palette) -> None:
    """Double gold frame with a cloud scroll in each inner corner."""
    gold, gold_dk = palette["gold"], palette["gold_dk"]
    outer, inner = FRAME_OUTER_INSET, FRAME_INNER_INSET
    cv.color(gold).rect(outer, outer, cv.w - 2 * outer, cv.h - 2 * outer).stroke(FRAME_OUTER_WIDTH)
    cv.color(gold_dk).rect(inner, inner, cv.w - 2 * inner, cv.h - 2 * inner).stroke(
        FRAME_INNER_WIDTH
    )
    corners = (
        (inner, inner, 1, 1),
        (cv.w - inner, inner, -1, 1),
        (inner, cv.h - inner, 1, -1),
        (cv.w - inner, cv.h - inner, -1, -1),
    )
    for x, y, flip_x, flip_y in corners:
        cv.save()
        cv.translate(x, y)
        cv.scale(flip_x, flip_y)
        _draw_scroll(cv, palette)
        cv.restore()


def _draw_scroll(cv: Canvas, palette: Palette) -> None:
    gold = palette["gold"]
    (mx, my), curve = SCROLL_OUTER
    cv.color(gold).M(mx, my).C(*curve).stroke(SCROLL_OUTER_WIDTH)
    (mx, my), curve = SCROLL_INNER
    cv.M(mx, my).C(*curve).stroke(SCROLL_INNER_WIDTH)
    dx, dy = SCROLL_DOT_CENTER
    cv.new_path().ellipse(dx, dy, SCROLL_DOT_RADIUS, SCROLL_DOT_RADIUS).fill()


def draw_waves(cv: Canvas, palette: Palette, spec: WavesSpec) -> None:
    """Rows of nested wave arcs (sóng nước); odd rows are shifted half a step."""
    for row in range(spec.rows):
        y = spec.y + row * WAVE_ROW_SPACING
        offset = 0.0 if row % 2 == 0 else WAVE_STEP / 2
        rgb = palette[WAVE_COLOR_KEYS[row % 2]]
        x = -WAVE_STEP + offset
        while x < cv.w + WAVE_STEP:
            for k, r in enumerate(WAVE_RADII):
                alpha = WAVE_ALPHA_START - k * WAVE_ALPHA_DROP
                crest = y - r * WAVE_CREST
                cv.color(rgb, alpha).M(x - r, y).C(x - r, crest, x + r, crest, x + r, y)
                cv.stroke(WAVE_LINE_WIDTH)
            x += WAVE_STEP


# --------------------------------------------------------------------------------------
# Seal and tag (Pillow)
# --------------------------------------------------------------------------------------


def seal_box(theme: Theme) -> Box:
    seal = theme.chrome.seal
    return Box(seal.x, seal.y, seal.x + seal.size, seal.y + seal.size)


def draw_seal(img: Image.Image, theme: Theme) -> None:
    """Vermilion seal with a gold border, an inner ivory line and the theme's seal lines."""
    spec, palette = theme.chrome.seal, theme.palette
    unit = spec.size / SEAL_REF_SIZE
    x, y, size = spec.x, spec.y, spec.size
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        (x, y, x + size, y + size),
        radius=SEAL_RADIUS_REF * unit,
        fill=palette["vermilion"],
        outline=palette["gold"],
        width=SEAL_BORDER_WIDTH,
    )
    inset = SEAL_INSET_REF * unit
    draw.rounded_rectangle(
        (x + inset, y + inset, x + size - inset, y + size - inset),
        radius=SEAL_INNER_RADIUS_REF * unit,
        outline=palette["egg"],
        width=SEAL_INNER_WIDTH,
    )
    face = font(theme.fonts.title, round(SEAL_FONT_REF * unit))
    for i, line in enumerate(spec.lines):
        w = draw.textlength(line, font=face)
        top = y + (SEAL_TOP_REF + i * SEAL_LINE_PITCH_REF) * unit
        draw.text((x + (size - w) / 2, top), line, font=face, fill=palette["egg"])


def tag_box(text: str, theme: Theme) -> Box | None:
    """The pill's box (centred on ``tag.cx``), or ``None`` for an empty tag."""
    if not text.strip():
        return None
    size = theme.type_scale.tag
    width = font(theme.fonts.tag, size).getlength(text) + 2 * TAG_PAD_X
    spec = theme.chrome.tag
    return Box(spec.cx - width / 2, spec.y, spec.cx + width / 2, spec.y + size + TAG_EXTRA_HEIGHT)


def draw_tag(img: Image.Image, text: str, theme: Theme) -> None:
    box = tag_box(text, theme)
    if box is None:
        return
    palette = theme.palette
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        (box.x0, box.y0, box.x1, box.y1),
        radius=TAG_RADIUS,
        fill=palette["vermilion"],
        outline=palette["gold"],
        width=TAG_BORDER_WIDTH,
    )
    face = font(theme.fonts.tag, theme.type_scale.tag)
    draw.text((box.x0 + TAG_PAD_X, box.y0 + TAG_TEXT_DY), text, font=face, fill=palette["gold_lt"])


def tag_too_wide(box: Box, theme: Theme) -> bool:
    """True when the pill would touch the seal or run past the right margin."""
    return box.x0 < seal_box(theme).x1 + TAG_SEAL_GAP or box.x1 > CANVAS_W - TAG_RIGHT_MARGIN


# --------------------------------------------------------------------------------------
# Progress bar and footer (Pillow, off by default)
# --------------------------------------------------------------------------------------


def draw_progress_bar(img: Image.Image, theme: Theme, index: int, count: int) -> None:
    """Thin track with a gold fill showing ``(index + 1) / count`` of the video."""
    palette = theme.palette
    y1 = PROGRESS_Y + PROGRESS_HEIGHT
    track = Image.new("RGB", (PROGRESS_X1 - PROGRESS_X0, PROGRESS_HEIGHT), palette["gold_dk"])
    mask = Image.new("L", track.size, round(255 * PROGRESS_TRACK_ALPHA))
    img.paste(track, (PROGRESS_X0, PROGRESS_Y), mask)
    fill_x1 = PROGRESS_X0 + round((PROGRESS_X1 - PROGRESS_X0) * (index + 1) / count)
    ImageDraw.Draw(img).rectangle(
        (PROGRESS_X0, PROGRESS_Y, fill_x1 - 1, y1 - 1), fill=palette["gold"]
    )


def draw_footer(img: Image.Image, theme: Theme) -> None:
    text = theme.chrome.footer.text
    if not text.strip():
        return
    face = font(theme.fonts.tag, theme.type_scale.tag)
    draw = ImageDraw.Draw(img)
    width = draw.textlength(text, font=face)
    draw.text(
        (FOOTER_CENTER_X - width / 2, FOOTER_TOP), text, font=face, fill=theme.palette["gold_dk"]
    )


# --------------------------------------------------------------------------------------
# Image caption (M13): photo credit or the AI-illustration label, in the fixed chrome
# --------------------------------------------------------------------------------------

CAPTION_INSET: Final = 12  # px kept from the picture's edge, the safe zone and the frame line
CAPTION_SHEAR: Final = 0.2  # slant of the italic (the subtitle font has no italic face)
CAPTION_JOIN: Final = " · "
CAPTION_ELLIPSIS: Final = "…"
SHADOW_REACH: Final = 3  # the backing's blur tail, in multiples of ``caption_shadow_px``
CAPTION_SAMPLE: Final = "ẢỆỹgjy|"  # tall marks and descenders: the caption band's height


def caption_text(slide: Slide, theme: Theme) -> str:
    """The credit of a photo, ``theme.image.label`` for an illustration (followed by its
    credit when it has one); ``""`` when the slide has no image."""
    images = slide_images(slide)
    if not images:
        return ""
    first = images[0]
    if first.kind == "photo":
        return first.caption
    return CAPTION_JOIN.join(part for part in (theme.image.label, first.caption) if part)


@dataclass(frozen=True, slots=True)
class _Sprite:
    """A caption drawn on its own: glyph and backing masks (L, same size) and their ink."""

    text: Image.Image
    shadow: Image.Image | None
    ink: Box  # inside the sprite


def _sprite(text: str, theme: Theme) -> _Sprite:
    """The slanted caption with its soft dark backing, as masks."""
    spec = theme.image
    face = font(theme.fonts.subtitle, spec.caption_size)
    _, _, right_f, bottom_f = face.getbbox(text)
    right, bottom = math.ceil(right_f), math.ceil(bottom_f)
    spread = SHADOW_REACH * spec.caption_shadow_px
    height = bottom + 2 + 2 * spread
    pad = math.ceil(CAPTION_SHEAR * height) + 1
    mask = Image.new("L", (right + 2 * pad + 2 * spread, height), 0)
    ImageDraw.Draw(mask).text((pad + spread, spread), text, font=face, fill=255)
    # x_src = x + shear * (y - height): slants the glyph tops to the right
    shear = CAPTION_SHEAR
    mask = mask.transform(
        mask.size, Image.Transform.AFFINE, (1, shear, -shear * height, 0, 1, 0),
        Image.Resampling.BICUBIC,
    )  # fmt: skip
    shadow = None
    px, alpha = spec.caption_shadow_px, spec.caption_shadow_alpha
    if px > 0 and alpha > 0:
        grown = mask.filter(ImageFilter.MaxFilter(2 * px + 1)).filter(ImageFilter.GaussianBlur(px))
        shadow = grown.point(lambda v: round(v * alpha))
    glyphs = mask.point(lambda v: round(v * spec.caption_alpha))
    boxes = [b for b in (glyphs.getbbox(), shadow.getbbox() if shadow else None) if b]
    if not boxes:
        return _Sprite(glyphs, shadow, Box(0, 0, 0, 0))
    ink = Box(
        min(b[0] for b in boxes), min(b[1] for b in boxes),
        max(b[2] for b in boxes), max(b[3] for b in boxes),
    )  # fmt: skip
    return _Sprite(glyphs, shadow, ink)


def caption_band(theme: Theme) -> int:
    """The height a one-line caption needs, backing included (room kept under a frame)."""
    return math.ceil(_sprite(CAPTION_SAMPLE, theme).ink.height)


def _caption_bounds() -> Box:
    """Where caption ink may go: the safe zone, inside the chrome's inner frame line."""
    inner = FRAME_INNER_INSET + FRAME_INNER_WIDTH / 2
    return Box(
        max(SAFE_ZONE.x0, inner) + CAPTION_INSET,
        max(SAFE_ZONE.y0, inner) + CAPTION_INSET,
        min(SAFE_ZONE.x1, CANVAS_W - inner) - CAPTION_INSET,
        min(SAFE_ZONE.y1, CANVAS_H - inner) - CAPTION_INSET,
    )


def _fit(text: str, width: float, theme: Theme) -> tuple[str, _Sprite]:
    """``text`` as drawn within ``width``: shortened with an ellipsis when it is too long."""
    sprite = _sprite(text, theme)
    words = text
    while sprite.ink.width > width and words:
        words = words[:-1].rstrip(" ·")
        text = words + CAPTION_ELLIPSIS
        sprite = _sprite(text, theme)
    return text, sprite


@dataclass(frozen=True, slots=True)
class CaptionLayout:
    """The caption as drawn: its text (possibly shortened) and its ink box on the canvas,
    backing included."""

    text: str
    box: Box
    sprite: _Sprite
    origin: tuple[int, int]


def caption_layout(slide: Slide, theme: Theme) -> CaptionLayout | None:
    """Where the slide's caption goes, or ``None`` without one.

    A ``fill`` picture's caption sits ``CAPTION_INSET`` inside its bottom-right corner; a
    framed picture's sits under the frame's outer line (below wherever the plane's motion
    takes it, on a living slide), right-aligned with it. Either way the ink stays inside the
    safe zone (YouTube's buttons are to its right) and the chrome's inner frame line."""
    from history_shorts.scene.image import frame_layout  # scene imports compose imports chrome

    text = caption_text(slide, theme)
    if not text:
        return None
    layout = frame_layout(slide_images(slide)[0], theme)
    bounds = _caption_bounds()
    if layout.box == layout.outer:  # fill: on the picture's bottom edge
        right = min(layout.box.x1 - CAPTION_INSET, bounds.x1)
        edge, below = min(layout.box.y1 - CAPTION_INSET, bounds.y1), False
    else:  # frame: on the ground under the frame
        right = min(layout.outer.x1, bounds.x1)
        edge, below = layout.reach.y1 + theme.image.frame_margin, True
    text, sprite = _fit(text, right - bounds.x0, theme)
    ink = sprite.ink
    x = round(right - ink.x1)
    y = round(edge - ink.y0) if below else round(edge - ink.y1)
    box = Box(x + ink.x0, y + ink.y0, x + ink.x1, y + ink.y1)
    return CaptionLayout(text, box, sprite, (x, y))


def draw_image_caption(img: Image.Image, layout: CaptionLayout, theme: Theme) -> None:
    """The backing, then the italic caption, at ``layout``."""
    spec, sprite = theme.image, layout.sprite
    if sprite.shadow is not None:
        backing = Image.new("RGB", sprite.shadow.size, theme.palette[spec.caption_shadow])
        img.paste(backing, layout.origin, sprite.shadow)
    glyphs = Image.new("RGB", sprite.text.size, theme.palette[spec.caption_color])
    img.paste(glyphs, layout.origin, sprite.text)


def draw_slide_image_caption(img: Image.Image, slide: Slide, theme: Theme) -> None:
    """The slide's image caption, if it has one (``caption_layout``)."""
    layout = caption_layout(slide, theme)
    if layout is not None:
        draw_image_caption(img, layout, theme)
