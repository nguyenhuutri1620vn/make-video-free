"""Per-frame Cairo compositor of an animated shot (M14).

A ``ShotFrames`` reads a ``BakedShot`` once (every ``.npy`` becomes a premultiplied BGRA
Cairo surface; loop and parameter frames on first use) and then draws any time of the shot:

1. the picture (``picture``): background planes, loops and actors in the still's layer order,
   each placed by the camera scaled by its depth's parallax factor (``depth_view``), all
   clipped to the picture window (``layout.PICTURE_WINDOW``: the visual region's rows inside
   the gold frame's inner rule); outside it only the opaque ground plane shows, unmoved, so a
   camera move never changes a pixel there. Actors are motion-blurred when they move fast;
2. the finish (``finish_frame``), in the still's order: the waves over the scene, then
   ``clip((img + sheen) * grain)``, the gold frame, the slide's tone, the chrome, the slide's
   text (at a slide start the previous text fades out over the first half of
   ``text_fade_s`` and the new one fades in over the second; what both share stays).

A shot joined to its neighbours (``transitions.open_shots``) also knows the next shot, for the
automatic push-in of a ``match`` join, and the previous shot's last text, to fade from it.

Times are absolute seconds, like ``ShotSpan``; loops run on the time since the shot start.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import cairo
import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage

from history_shorts.config import LivingSpec, Theme
from history_shorts.layout import CANVAS_H, CANVAS_W, PICTURE_WINDOW
from history_shorts.scene.templates import expand
from history_shorts.scene_config import Depth
from history_shorts.shots.bake import (
    BakedShot,
    LoopSprite,
    ParamCache,
    PoseCache,
    Sprite,
    actor_layer,
    param_base,
)
from history_shorts.shots.model import CAMERA_HOME, ActorSpec, CameraView
from history_shorts.shots.timeline import ShotSpan
from history_shorts.shots.tracks import (
    CameraJoin,
    actor_at,
    camera_at,
    drawn_height,
    fill_view,
    param_at,
    screen_speed,
    walk_bob_at,
)
from history_shorts.textures import tone_matrix

U8 = NDArray[np.uint8]
F32 = NDArray[np.float32]

_VISUAL: Final = PICTURE_WINDOW
_SCREEN_CENTRE: Final = ((_VISUAL.x0 + _VISUAL.x1) / 2, (_VISUAL.y0 + _VISUAL.y1) / 2)
TEXT_SHARED_MARGIN: Final = 16  # px from any change within which text counts as changing
_AT_SLIDE: Final = 1e-9  # a time this close after a slide start belongs to that slide
_FLAT: Final = 1e-6  # |det| of an actor matrix below which it draws nothing
_PHASE_EPS: Final = 1e-6  # keeps a loop frame index from flooring one short


def depth_view(view: CameraView, depth: Depth, spec: LivingSpec) -> CameraView:
    """The camera as a plane of ``depth`` sees it: zoom and centre offset from the home view
    scaled by the living parallax factor of that depth (``zoom_factor``; near is 1)."""
    f = spec.zoom_factor[depth]
    return CameraView(
        1 + (view.zoom - 1) * f,
        (
            CAMERA_HOME[0] + (view.center[0] - CAMERA_HOME[0]) * f,
            CAMERA_HOME[1] + (view.center[1] - CAMERA_HOME[1]) * f,
        ),
    )


def view_matrix(view: CameraView) -> cairo.Matrix:
    """Canvas -> screen for ``view`` (``tracks.to_screen`` as a Cairo matrix)."""
    z, (cx, cy) = view.zoom, view.center
    return cairo.Matrix(z, 0, 0, z, _SCREEN_CENTRE[0] - z * cx, _SCREEN_CENTRE[1] - z * cy)


def surface_from_rgba(rgba: U8) -> cairo.ImageSurface:
    """A Cairo ARGB32 surface holding premultiplied 8-bit RGBA ``rgba`` (h, w, 4)."""
    h, w = rgba.shape[:2]
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    stride = surface.get_stride()
    data = np.ndarray((h, stride // 4, 4), dtype=np.uint8, buffer=surface.get_data())
    data[:, :w] = rgba[..., [2, 1, 0, 3]]
    surface.mark_dirty()
    return surface


def _lanes(bgr: NDArray[np.floating[Any]], alpha: NDArray[np.floating[Any]]) -> F32:
    """(h, w, 3) and (h, w, 1) joined into one contiguous float32 (h, w, 4)."""
    return np.ascontiguousarray(np.concatenate([bgr, alpha], axis=-1), dtype=np.float32)


def _float_surface(path: Path) -> cairo.ImageSurface:
    rgba = np.load(path, allow_pickle=False)
    return surface_from_rgba(np.asarray(np.clip(rgba * 255 + 0.5, 0, 255), dtype=np.uint8))


def _u8_surface(path: Path) -> cairo.ImageSurface:
    return surface_from_rgba(np.load(path, allow_pickle=False))


def _pixels(surface: cairo.ImageSurface) -> U8:
    """The (h, w, 4) BGRA bytes of ``surface`` (a view: writes go to the surface)."""
    surface.flush()
    h, w, stride = surface.get_height(), surface.get_width(), surface.get_stride()
    return np.ndarray((h, stride // 4, 4), dtype=np.uint8, buffer=surface.get_data())[:, :w]


def _paint(
    ctx: cairo.Context[cairo.ImageSurface],
    surface: cairo.ImageSurface,
    matrix: cairo.Matrix,
    alpha: float = 1.0,
    extend: cairo.Extend = cairo.EXTEND_NONE,
) -> None:
    """Paint ``surface`` (its top-left at the user origin) under ``matrix``."""
    ctx.save()
    ctx.set_matrix(matrix)
    pattern = cairo.SurfacePattern(surface)
    pattern.set_filter(cairo.FILTER_BILINEAR)
    pattern.set_extend(extend)
    ctx.set_source(pattern)
    ctx.paint_with_alpha(alpha)
    ctx.restore()


def _paint_drawn(
    ctx: cairo.Context[cairo.ImageSurface],
    surface: cairo.ImageSurface,
    matrix: cairo.Matrix,
    alpha: float,
) -> None:
    """``_paint`` an actor, unless ``matrix`` flattens it to nothing (a turn half-way
    through, a zero scale): Cairo cannot invert such a matrix."""
    if abs(matrix.xx * matrix.yy - matrix.xy * matrix.yx) > _FLAT:
        _paint(ctx, surface, matrix, alpha)


def clip_visual(ctx: cairo.Context[cairo.ImageSurface], outside: bool = False) -> None:
    """Clip ``ctx`` to the picture window (``layout.PICTURE_WINDOW``), or to everything
    outside it."""
    matrix, rule = ctx.get_matrix(), ctx.get_fill_rule()
    ctx.identity_matrix()
    ctx.new_path()
    if outside:
        ctx.rectangle(0, 0, CANVAS_W, CANVAS_H)
        ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    ctx.rectangle(_VISUAL.x0, _VISUAL.y0, _VISUAL.x1 - _VISUAL.x0, _VISUAL.y1 - _VISUAL.y0)
    ctx.clip()
    ctx.set_fill_rule(rule)
    ctx.set_matrix(matrix)


@dataclass(frozen=True, slots=True)
class _Item:
    """One thing the picture draws, in still order: ``key`` sorts, ``kind`` dispatches."""

    key: tuple[int, int, int]
    kind: str  # "plane", "loop" or "actor"
    index: int


class _Loop:
    """A loop's frames, read from its memory-mapped ``.npy``; the last frame is kept."""

    def __init__(self, spec: LoopSprite) -> None:
        self.spec = spec
        self.frames = np.load(spec.path, mmap_mode="r", allow_pickle=False)
        self.cached: tuple[int, cairo.ImageSurface] | None = None

    def surface(self, local: float) -> cairo.ImageSurface:
        spec = self.spec
        phase = (local / spec.loop_seconds) % 1.0 if spec.loop_seconds > 0 else 0.0
        index = int(math.floor(phase * spec.frames + _PHASE_EPS)) % spec.frames
        if self.cached is None or self.cached[0] != index:
            self.cached = (index, surface_from_rgba(np.asarray(self.frames[index])))
        return self.cached[1]


class _Params:
    """A parameter cache: the drawing nearest the parameters' values at a time."""

    def __init__(self, cache: ParamCache, base: Mapping[str, float]) -> None:
        self.cache, self.base = cache, base
        values = np.asarray(cache.values, dtype=np.float64)
        spread = values.max(axis=0) - values.min(axis=0)
        self.values = values
        self.scale = np.where(spread > 0, spread, 1.0)
        self.surfaces: dict[int, cairo.ImageSurface] = {}

    def surface(self, values: Mapping[str, float]) -> cairo.ImageSurface:
        wanted = np.asarray([values[n] for n in self.cache.names], dtype=np.float64)
        index = int(np.argmin((np.abs(self.values - wanted) / self.scale).sum(axis=1)))
        if index not in self.surfaces:
            self.surfaces[index] = _float_surface(self.cache.paths[index])
        return self.surfaces[index]


class _Poses:
    """A character actor's pose drawings: the one shot frame ``t`` shows (the last is kept)."""

    def __init__(self, cache: PoseCache, start: float) -> None:
        self.cache, self.start = cache, start
        self.cached: tuple[int, cairo.ImageSurface] | None = None

    def surface(self, t: float) -> cairo.ImageSurface:
        frames = self.cache.frames
        i = min(max(round((t - self.start) * self.cache.fps), 0), len(frames) - 1)
        index = frames[i]
        if self.cached is None or self.cached[0] != index:
            self.cached = (index, _u8_surface(self.cache.paths[index]))
        return self.cached[1]


class ShotFrames:
    """Every frame of one baked shot; ``frame(t)`` is ``finish_frame(picture(t), t)``."""

    def __init__(
        self,
        baked: BakedShot,
        span: ShotSpan,
        theme: Theme,
        *,
        outgoing: ShotSpan | None = None,
        lead_text: Path | None = None,
    ) -> None:
        """``outgoing`` is the next shot when it joins this one (its transition and
        ``overlap_in``); ``lead_text`` the previous shot's last text, faded out at the start."""
        self.baked, self.span, self.theme = baked, span, theme
        self.spec = theme.animation
        self.fps = theme.video.fps
        self.actors = {a.id: a for a in span.shot.actors}
        self.planes = [_float_surface(p.path) for p in baked.background]
        self.loops = [_Loop(loop) for loop in baked.loops]
        self.sprites = {k: _float_surface(s.path) for k, s in baked.sprites.items()}
        self.items = self._items()
        self.params = self._params()
        self.poses = {k: _Poses(c, span.start) for k, c in baked.poses.items()}
        self.joins = self._joins(outgoing)
        self._finish_planes()
        self.lead = _u8_surface(lead_text) if lead_text is not None else None
        self._splits: dict[
            int, tuple[cairo.ImageSurface, cairo.ImageSurface, cairo.ImageSurface]
        ] = {}

    # -- setup ----------------------------------------------------------------------

    def _drawn_actors(self) -> list[ActorSpec]:
        return [a for a in self.span.shot.actors if a.id in self.baked.sprites]

    def _items(self) -> list[_Item]:
        """Planes, loops and actors in the still's order: by layer index; an actor drawn
        cut out of a layer (or split from its figures) comes right after that layer."""
        actors = self._drawn_actors()
        layers = expand(self.span.shot.scene, self.theme).layers if actors else ()
        items = [
            _Item((max(p.layer_indices, default=-1), 0, n), "plane", n)
            for n, p in enumerate(self.baked.background)
        ]
        items += [
            _Item((loop.layer_index, 0, n), "loop", n) for n, loop in enumerate(self.baked.loops)
        ]
        order = {a.id: n for n, a in enumerate(self.span.shot.actors)}
        self.actor_order = [a.id for a in actors]
        for actor in actors:
            n = self.actor_order.index(actor.id)
            items.append(_Item((actor_layer(layers, actor), 1, order[actor.id]), "actor", n))
        self._layers = layers
        return sorted(items, key=lambda item: item.key)

    def _params(self) -> dict[str, _Params]:
        found: dict[str, _Params] = {}
        for actor_id, cache in self.baked.params.items():
            actor = self.actors[actor_id]
            layer = self._layers[actor_layer(self._layers, actor)]
            found[actor_id] = _Params(cache, param_base(layer, cache.names))
        return found

    def _fill(self, actor_id: str | None, t: float) -> CameraView | None:
        """The view that fills the visual region with ``actor_id`` as posed at ``t``."""
        actor = self.actors.get(actor_id or "")
        placed = self.baked.sprites.get(actor_id or "")
        if actor is None or placed is None:
            return None
        pose = actor_at(self.span, actor, t, self.spec)
        s = pose.scale / placed.drawn_scale
        flip = pose.mirror * placed.drawn_mirror
        (h, w), (ax, ay) = placed.size, placed.anchor
        centre = (pose.x + flip * s * (w / 2 - ax), pose.y + s * (h / 2 - ay))
        factor = self.theme.living.zoom_factor[actor.depth]
        own = camera_at(self.span, t, self.spec, self.actors)
        return fill_view(centre, (w * s, h * s), factor, self.spec.match_fill, own)

    def _joins(self, outgoing: ShotSpan | None) -> tuple[CameraJoin, ...]:
        """The automatic camera of ``match`` joins (ruling R16). Entering: hold the entering
        actor's fill view until the cross-fade ends (``match_fade_to`` of ``overlap_in``),
        then pull back to the shot's camera by the end of the overlap. Leaving: push in on the
        leaving actor over this shot's last ``overlap_in`` and hold it while the shot runs on
        into the next."""
        joins: list[CameraJoin] = []
        entry, start, ov_in = self.span.shot.transition, self.span.start, self.span.overlap_in
        if entry.kind == "match" and ov_in > 0:
            view = self._fill(entry.to_actor, start)
            if view is not None:
                hold = start + self.spec.match_fade_to * ov_in
                joins.append(CameraJoin(hold, start + ov_in, view, into=False))
        if outgoing is not None and outgoing.shot.transition.kind == "match":
            end, ov = self.span.end, outgoing.overlap_in
            view = self._fill(outgoing.shot.transition.from_actor, end)
            if view is not None and ov > 0:
                joins.append(CameraJoin(end - ov, end, view, into=True))
        return tuple(joins)

    def camera(self, t: float) -> CameraView:
        """The camera at ``t``, with the automatic ``match`` camera."""
        return camera_at(self.span, t, self.spec, self.actors, self.joins)

    def _finish_planes(self) -> None:
        """Screen-fixed planes as four BGRA lanes, like the surfaces' bytes, so the finish
        runs on contiguous arrays. The alpha lane carries 255 through (grain 1/255, sheen 0,
        frame 1); the frame planes include the final scaling to 8 bits."""
        sheen = np.load(self.baked.sheen, allow_pickle=False).astype(np.float32)
        grain = np.load(self.baked.grain, allow_pickle=False).astype(np.float32)[..., None]
        frame = np.load(self.baked.frame, allow_pickle=False).astype(np.float32) / 255
        waves = np.load(self.baked.waves, allow_pickle=False).astype(np.float32)
        rows = np.nonzero(waves[..., 3].max(axis=1) > 0)[0]
        r0, r1 = (int(rows[0]), int(rows[-1]) + 1) if len(rows) else (0, 0)
        self.wave_rows = (r0, r1)
        band = waves[r0:r1]
        wave_ones = np.ones((r1 - r0, CANVAS_W, 1), dtype=np.float32)
        self.wave_keep = _lanes(np.repeat(1 - band[..., 3:] / 255, 3, axis=-1), wave_ones)
        self.wave_add = _lanes(band[..., 2::-1], 0 * wave_ones)  # 8-bit, like the picture
        ones = np.ones((CANVAS_H, CANVAS_W, 1), dtype=np.float32)
        self.grain4 = _lanes(np.repeat(grain, 3, axis=-1) / 255, ones / 255)
        self.sheen4 = _lanes((sheen * grain)[..., ::-1], 0 * ones)
        keep = 1 - frame[..., 3:]
        self.keep4 = _lanes(np.repeat(keep, 3, axis=-1) * 255, 0 * ones)
        self.frame4 = _lanes(frame[..., 2::-1] * 255 + 0.5, (keep + frame[..., 3:]) * 255)
        self.scratch = np.empty((CANVAS_H, CANVAS_W, 4), dtype=np.float32)
        self.graded = np.empty_like(self.scratch)
        self._tones: dict[str, F32] = {}
        self.chrome = _u8_surface(self.baked.chrome)
        self.texts = [_u8_surface(p) for p in self.baked.texts]

    def tone4(self, name: str) -> F32:
        """``tone_matrix`` of tone ``name`` on BGRA lanes (alpha kept), transposed for
        ``pixels @ matrix``."""
        if name not in self._tones:
            m = tone_matrix(self.theme.tones[name])
            lane = (2, 1, 0)  # BGRA lane -> RGB channel
            out = np.eye(4, dtype=np.float32)
            for i in range(3):
                for j in range(3):
                    out[i, j] = m[lane[i]][lane[j]]
            self._tones[name] = np.ascontiguousarray(out.T)
        return self._tones[name]

    # -- picture --------------------------------------------------------------------

    def picture(self, t: float) -> cairo.ImageSurface:
        """The scene at ``t`` over the whole canvas, before any finish: inside the picture
        window everything under the camera (with the automatic ``match`` camera); outside it
        the ground plane alone, unmoved. What a transition cross-fades."""
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, CANVAS_W, CANVAS_H)
        ctx = cairo.Context(surface)
        ctx.save()
        clip_visual(ctx)
        self._draw_scene(ctx, self.camera(t), t)
        ctx.restore()
        self._draw_outside(ctx)
        surface.flush()
        return surface

    def paint_outside(self, surface: cairo.ImageSurface, t: float) -> None:
        """Draw onto ``surface``, outside the picture window only, what ``picture(t)`` shows
        there: the ground plane, unmoved (the same at every ``t``)."""
        del t  # nothing outside the window moves
        ctx = cairo.Context(surface)
        self._draw_outside(ctx)
        surface.flush()

    def _draw_outside(self, ctx: cairo.Context[cairo.ImageSurface]) -> None:
        ctx.save()
        clip_visual(ctx, outside=True)
        ctx.set_operator(cairo.OPERATOR_SOURCE)  # replaces whatever is there
        _paint(ctx, self.planes[0], cairo.Matrix(), extend=cairo.EXTEND_PAD)
        ctx.restore()

    def _draw_scene(
        self,
        ctx: cairo.Context[cairo.ImageSurface],
        view: CameraView,
        t: float,
        actors: bool = True,
    ) -> None:
        local = t - self.span.start
        for item in self.items:
            if item.kind == "plane":
                depth = self.baked.background[item.index].depth
                matrix = view_matrix(depth_view(view, depth, self.theme.living))
                _paint(ctx, self.planes[item.index], matrix, extend=cairo.EXTEND_PAD)
            elif item.kind == "loop":
                self._draw_loop(ctx, self.loops[item.index], view, local)
            elif actors:
                self._draw_actor(ctx, self.actors[self.actor_order[item.index]], t)

    def _draw_loop(
        self, ctx: cairo.Context[cairo.ImageSurface], loop: _Loop, view: CameraView, local: float
    ) -> None:
        spec = loop.spec
        matrix = view_matrix(depth_view(view, spec.depth, self.theme.living))
        vx, vy = spec.velocity
        drift = cairo.Matrix(x0=spec.origin[0] + vx * local, y0=spec.origin[1] + vy * local)
        matrix = drift.multiply(matrix)
        full = spec.size == (CANVAS_H, CANVAS_W)
        extend = cairo.EXTEND_PAD if full else cairo.EXTEND_NONE
        _paint(ctx, loop.surface(local), matrix, extend=extend)

    def _actor_source(
        self, actor: ActorSpec, t: float
    ) -> tuple[cairo.ImageSurface, Sprite | ParamCache | PoseCache]:
        poses = self.poses.get(actor.id)
        if poses is not None:
            return poses.surface(t), poses.cache
        params = self.params.get(actor.id)
        if params is None:
            return self.sprites[actor.id], self.baked.sprites[actor.id]
        values = param_at(self.span, actor.id, t, self.spec, params.base)
        return params.surface(values), params.cache

    def _actor_matrix(
        self, actor: ActorSpec, placed: Sprite | ParamCache | PoseCache, t: float
    ) -> tuple[cairo.Matrix, float]:
        """Sprite pixels -> screen at ``t``, and the opacity. The anchor sits at the rest
        position, so the sprite moves by (position - rest); it scales and mirrors relative to
        the scale and mirror it was drawn with, narrowed by a turn's ``squash`` (mirroring
        is only ever a negative x scale); rotation and opacity are absolute (a drawing is
        never rotated or faded). A walking character bobs by its height."""
        pose, rest = actor_at(self.span, actor, t, self.spec), actor.rest
        view = self.camera(t)
        ax, ay = placed.anchor
        scale = pose.scale / placed.drawn_scale
        flip = pose.mirror * placed.drawn_mirror * pose.squash
        local = cairo.Matrix(x0=-ax, y0=-ay)
        local = local.multiply(cairo.Matrix(xx=scale * flip, yy=scale))
        local = local.multiply(cairo.Matrix.init_rotate(math.radians(pose.rotate)))
        height = drawn_height(placed.height, pose.scale, placed.drawn_scale)
        bob = walk_bob_at(self.span, actor, t, self.spec, height) if height > 0 else 0.0
        x = placed.origin[0] + ax + pose.x - rest.x
        y = placed.origin[1] + ay + pose.y - rest.y + bob
        local = local.multiply(cairo.Matrix(x0=x, y0=y))
        screen = view_matrix(depth_view(view, actor.depth, self.theme.living))
        return local.multiply(screen), pose.opacity

    def _draw_actor(
        self, ctx: cairo.Context[cairo.ImageSurface], actor: ActorSpec, t: float
    ) -> None:
        surface, placed = self._actor_source(actor, t)
        ctx.save()
        clip_visual(ctx)
        samples = self.spec.blur_samples
        speed = screen_speed(self.span, actor, t, self.spec, self.fps, self.joins)
        if samples <= 1 or speed <= self.spec.blur_speed_px:
            matrix, opacity = self._actor_matrix(actor, placed, t)
            _paint_drawn(ctx, surface, matrix, opacity)
        else:  # average sub-frame transforms over one frame, centred on t
            ctx.push_group()
            ctx.set_operator(cairo.OPERATOR_ADD)
            for i in range(samples):
                at = t + (i / (samples - 1) - 0.5) / self.fps
                matrix, opacity = self._actor_matrix(actor, placed, at)
                _paint_drawn(ctx, surface, matrix, opacity / samples)
            ctx.pop_group_to_source()
            ctx.set_operator(cairo.OPERATOR_OVER)
            ctx.paint()
        ctx.restore()

    # -- finish ---------------------------------------------------------------------

    def slide_at(self, t: float) -> int:
        """Position in the shot of the slide showing at ``t``."""
        return max(bisect.bisect_right(self.span.slide_starts, t + _AT_SLIDE) - 1, 0)

    def finish_frame(self, picture: cairo.ImageSurface, t: float) -> bytes:
        """``picture`` finished for ``t``: waves, sheen and grain, frame, tone, chrome, text; RGB24
        bytes, 1080x1920, row-major."""
        img = self.scratch
        np.copyto(img, _pixels(picture), casting="unsafe")  # opaque: its colour is final
        band = img[self.wave_rows[0] : self.wave_rows[1]]  # the waves, under the finish
        band *= self.wave_keep
        band += self.wave_add
        img *= self.grain4
        img += self.sheen4
        np.minimum(img, 1, out=img)  # nothing is negative: the upper clip is enough
        img *= self.keep4
        img += self.frame4  # now 8-bit values + 0.5: the cast below rounds
        n = self.slide_at(t)
        tone = self.baked.tones[n] if n < len(self.baked.tones) else "none"
        if tone != "none":  # tone_grade: linear, then clipped (here on 8-bit values)
            img -= 0.5
            graded = self.graded
            np.matmul(img.reshape(-1, 4), self.tone4(tone), out=graded.reshape(-1, 4))
            np.clip(graded, 0, 255, out=graded)
            graded += 0.5
            img = graded
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, CANVAS_W, CANVAS_H)
        pixels = _pixels(out)
        np.copyto(pixels, img, casting="unsafe")
        out.mark_dirty()
        ctx = cairo.Context(out)
        _paint(ctx, self.chrome, cairo.Matrix())
        self._draw_text(ctx, n, t)
        out.flush()
        size, stride = (CANVAS_W, CANVAS_H), out.get_stride()
        data = np.frombuffer(out.get_data(), dtype=np.uint8)
        rgb = Image.frombuffer("RGB", size, data, "raw", "BGRX", stride, 1)
        return rgb.tobytes()

    def _draw_text(self, ctx: cairo.Context[cairo.ImageSurface], n: int, t: float) -> None:
        """Slide ``n``'s text. For ``text_fade_s`` after a slide start the change is
        sequential: what only the previous text has (the previous slide's, or ``lead``, the
        previous shot's last text) fades out over the first half, what only this text has
        fades in over the second half, and what both share stays, so two different titles
        never overlap."""
        if not self.texts:
            return
        since = t - self.span.slide_starts[n]
        fade = self.spec.text_fade_s
        before = self.texts[n - 1] if n > 0 else self.lead
        if before is None or fade <= 0 or since >= fade:
            _paint(ctx, self.texts[n], cairo.Matrix())
            return
        w = max(since, 0.0) / fade
        shared, old, new = self._text_split(n, before)
        _paint(ctx, shared, cairo.Matrix())
        if w < 0.5:
            _paint(ctx, old, cairo.Matrix(), 1 - 2 * w)
        else:
            _paint(ctx, new, cairo.Matrix(), 2 * w - 1)

    def _text_split(
        self, n: int, before: cairo.ImageSurface
    ) -> tuple[cairo.ImageSurface, cairo.ImageSurface, cairo.ImageSurface]:
        """(shared, only before, only now) of slide ``n``'s text and ``before``, cached."""
        if n not in self._splits:
            a, b = _pixels(before), _pixels(self.texts[n])
            differ = np.any(a != b, axis=-1)
            # near a change counts as changed: glyphs of two titles that happen to overlap
            # are not "shared"; a tag or bar that is the same on both slides is
            near = ndimage.binary_dilation(differ, iterations=TEXT_SHARED_MARGIN)
            same = ~near[..., None]
            parts = (np.where(same, b, 0), np.where(same, 0, a), np.where(same, 0, b))
            shared, old, new = (
                surface_from_rgba(np.ascontiguousarray(p[..., [2, 1, 0, 3]])) for p in parts
            )
            self._splits[n] = (shared, old, new)
        return self._splits[n]

    def frame(self, t: float) -> bytes:
        """The finished frame at ``t``: RGB24, 1080x1920, row-major (FFmpeg ``rgb24``)."""
        return self.finish_frame(self.picture(t), t)


__all__ = ["ShotFrames", "clip_visual", "depth_view", "surface_from_rgba", "view_matrix"]
