"""Bake an animated shot (M14) into the surfaces the frame compositor reads.

Layers no move touches are drawn once into background planes, one per run of still layers
of one depth (as living planes are). Each moved actor becomes a sprite drawn at its rest
state with a transparent margin for rotation; a parametric actor also gets one drawing per
quantised parameter value. On a living shot, the layers that move today (phase drawers, M9
sprites, drift, the characters' idle, particles) become loops. Sheen and grain are fixed to
the screen; the waves, the gold frame and the chrome are one layer each per shot, text one
layer per slide.

Storage, all ``.npy`` (read them with ``allow_pickle=False``):

- background planes, actor sprites, parameter drawings: premultiplied float32 RGBA, no grain;
- loops: premultiplied uint8 RGBA stacked as (frames, h, w, 4), 8-bit like the living PNGs
  (a particle loop is hundreds of full-width frames; read it with ``mmap_mode="r"``);
- waves, frame, chrome and text: premultiplied uint8 RGBA over the whole canvas;
- sheen: float32 (h, w, 3), added; grain: float32 (h, w), multiplied. The still's finish
  is ``clip((scene + sheen) * grain)``.

Per frame, as on the still (``compose.SLIDE_STEPS``): scene, then ``waves``, then the
finish ``clip((img + sheen) * grain)``, then ``frame`` (the gold frame), then the slide's
tone, then ``chrome`` (seal, footer), then the slide's text.

A character actor with ``action`` moves, or any character actor on a living shot, also gets
a ``PoseCache``: one drawing per distinct pose of its shot frames (M10 timeline plus idle,
``shots.characters.pose_frames``), premultiplied uint8 RGBA in one box, and the index of the
drawing each frame shows.

A living layer that is also a moved actor, or has a part actor cut out of it, is baked at
rest and loses its loop (logged at debug level): the sprite moves it instead.

The RNG slide index of a shot is its first slide; layers keep their index in the scene list
(as ``draw_indexed`` does), so textures match the still slide.
"""

from __future__ import annotations

import dataclasses
import logging
import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import numpy as np
from numpy.lib.format import open_memmap
from PIL import Image

from history_shorts import chrome
from history_shorts.artwork.load import artwork_library
from history_shorts.characters.figure import figure_boxes
from history_shorts.characters.pose import Pose
from history_shorts.compose import (
    FINISH_LAYER,
    GROUND_LAYER,
    DrawContext,
    EggshellCache,
    SlideContext,
    rng_for,
)
from history_shorts.config import AnimationSpec, Script, Theme
from history_shorts.layout import CANVAS_H, CANVAS_W, REGIONS
from history_shorts.living.animate import alpha_bbox
from history_shorts.living.characters import BOX_SLACK
from history_shorts.living.depth import artwork_planes, effective_depths
from history_shorts.living.particles import particle_sprite
from history_shorts.living.planes import (
    PARTICLE_KEY,
    _Animator,
    _canvas_rgba,
    _Finish,
    _frame_plane,
    _is_moving,
    _pillow_matte,
    draw_indexed,
    matte,
    union_frames,
)
from history_shorts.living.types import AnyPlane, DriftPlane, FloatRGBA, SpritePlane
from history_shorts.primitives import Box, FloatImage, FloatMask
from history_shorts.scene.artwork import draw_parts
from history_shorts.scene.image import photo_cover
from history_shorts.scene.people import draw_characters_posed
from history_shorts.scene.templates import expand
from history_shorts.scene_config import (
    ArtworkLayer,
    BoatLayer,
    CharactersLayer,
    Depth,
    Layer,
    LayerScene,
)
from history_shorts.shots.characters import Person, idle_for, person_for, pose_frames
from history_shorts.shots.model import CAMERA, ActorSpec
from history_shorts.shots.parse import layer_rest
from history_shorts.shots.timeline import ShotSpan
from history_shorts.shots.tracks import param_at
from history_shorts.text import draw_text, plan_text
from history_shorts.textures import grain_field, lacquer_ground, sheen_field, unlit

log = logging.getLogger(__name__)

PARAM_STEPS: Final = 64  # levels a parameter move is quantised to across its range
ROTATE_MARGIN: Final = 0.15  # sprite margin, as a fraction of the crop's diagonal


@dataclass(frozen=True, slots=True)
class DepthImage:
    """A full-canvas plane of still layers of one depth; the first (ground) is opaque."""

    path: Path
    depth: Depth
    layer_indices: tuple[int, ...]
    opaque: bool = False


@dataclass(frozen=True, slots=True)
class Sprite:
    """An actor at rest: ``origin`` (x, y) is its top-left on the canvas, ``size`` (h, w),
    ``anchor`` (x, y) the actor's rest position in sprite pixels. The compositor rotates and
    scales about the anchor and moves it by (position - rest)."""

    path: Path
    anchor: tuple[float, float]
    size: tuple[int, int]
    origin: tuple[int, int]
    drawn_scale: float = 1.0  # the scale and mirror the drawing has, in the actor's terms
    drawn_mirror: int = 1
    height: float = 0.0  # a character's drawn height (px, its walk bob scales with it)


@dataclass(frozen=True, slots=True)
class PoseCache:
    """A character actor's pose drawings (uint8), all in one box placed like a ``Sprite``;
    shot frame ``i`` (shot start + ``i / fps``) shows ``paths[frames[i]]``."""

    frames: tuple[int, ...]
    paths: tuple[Path, ...]
    anchor: tuple[float, float]
    size: tuple[int, int]
    origin: tuple[int, int]
    fps: int
    drawn_scale: float = 1.0
    drawn_mirror: int = 1
    height: float = 0.0


@dataclass(frozen=True, slots=True)
class ParamCache:
    """One drawing per quantised value tuple of ``names`` (sorted), all in one box placed
    like a ``Sprite``; ``values`` are sorted and include each move's endpoints."""

    names: tuple[str, ...]
    values: tuple[tuple[float, ...], ...]
    paths: tuple[Path, ...]
    anchor: tuple[float, float]
    size: tuple[int, int]
    origin: tuple[int, int]
    drawn_scale: float = 1.0
    drawn_mirror: int = 1
    height: float = 0.0  # 0: not a character (no walk bob)


@dataclass(frozen=True, slots=True)
class LoopSprite:
    """A looping crop at ``origin`` (x, y); frame ``i`` shows phase ``i / frames``.
    ``layer_index`` orders it among the layers (particles come after every layer); a drift
    plane is one full-canvas frame that slides by ``velocity`` px/s."""

    path: Path
    depth: Depth
    layer_index: int
    origin: tuple[int, int]
    size: tuple[int, int]
    frames: int
    loop_seconds: float
    velocity: tuple[float, float] = (0.0, 0.0)


@dataclass(frozen=True, slots=True)
class BakedShot:
    background: tuple[DepthImage, ...]
    sprites: Mapping[str, Sprite]
    params: Mapping[str, ParamCache]
    loops: tuple[LoopSprite, ...]
    waves: Path  # drawn over the scene, under the sheen and grain
    frame: Path  # the gold frame: drawn after the sheen and grain, before the tone
    chrome: Path  # seal and footer: drawn after the tone
    sheen: Path
    grain: Path
    texts: tuple[Path, ...]  # one per slide of the shot
    tones: tuple[str, ...] = ()  # each slide's tone name ("none": no grade), as ``texts``
    poses: Mapping[str, PoseCache] = dataclasses.field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Piece:
    """What one drawing holds: layer ``k`` (maybe reduced), only some artwork parts, or
    all but ``skip``."""

    k: int
    layer: Layer
    only: frozenset[str] | None = None
    skip: frozenset[str] = frozenset()


class _Plain(_Finish):
    """No grain on baked planes: the compositor grains the whole frame once."""

    def __init__(self) -> None:
        self.grain = np.ones((1, 1, 1), dtype=np.float32)
        self.tone = None

    def plane(self, rgba: FloatRGBA) -> FloatRGBA:
        return rgba


def _u8(rgba: FloatRGBA) -> np.ndarray[Any, np.dtype[np.uint8]]:
    return np.asarray(np.clip(rgba * 255 + 0.5, 0, 255), dtype=np.uint8)


def _crop(rgba: FloatRGBA) -> tuple[FloatRGBA, tuple[int, int]]:
    """The visible box of ``rgba`` (alpha > 0) and its (x, y) origin; 1x1 when empty."""
    ys, xs = np.nonzero(rgba[..., 3] > 0)
    if not len(ys):
        return np.zeros((1, 1, 4), dtype=np.float32), (0, 0)
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    return np.ascontiguousarray(rgba[y0:y1, x0:x1]), (x0, y0)


def _with_margin(crop: FloatRGBA, origin: tuple[int, int]) -> tuple[FloatRGBA, tuple[int, int]]:
    m = math.ceil(math.hypot(crop.shape[0], crop.shape[1]) * ROTATE_MARGIN)
    return np.pad(crop, ((m, m), (m, m), (0, 0))), (origin[0] - m, origin[1] - m)


def _quantise(value: float, lo: float, hi: float) -> float:
    if hi - lo < 1e-9:
        return lo
    step = round((value - lo) / (hi - lo) * (PARAM_STEPS - 1))
    return hi if step >= PARAM_STEPS - 1 else lo + step * (hi - lo) / (PARAM_STEPS - 1)


def param_values(
    span: ShotSpan,
    actor: ActorSpec,
    base: Mapping[str, float],
    spec: AnimationSpec,
    fps: int,
    integers: Collection[str] = (),
) -> list[tuple[float, ...]]:
    """Every value tuple (``sorted(base)`` order) the actor's parameters take at the shot's
    frames: values during a move quantised to ``PARAM_STEPS`` levels of its range, held
    values exact; ``integers`` are rounded to whole numbers."""
    names = sorted(base)
    moves = sorted((m for m in span.moves if m.move.actor == actor.id), key=lambda m: m.start)
    count = round((span.end - span.start) * fps)
    times = [span.start + i / fps for i in range(count + 1)]
    ranges: dict[int, dict[str, tuple[float, float]]] = {}
    for n, m in enumerate(moves):
        inside = [t for t in times if m.start <= t <= m.end] + [m.start, m.end]
        samples = [param_at(span, actor.id, t, spec, base) for t in inside]
        ranges[n] = {
            name: (min(s[name] for s in samples), max(s[name] for s in samples))
            for name in m.move.param
        }
    found: set[tuple[float, ...]] = set()
    for t in times:
        values = dict(param_at(span, actor.id, t, spec, base))
        for name in names:
            values.setdefault(name, base[name])
            active = [n for n, m in enumerate(moves) if name in m.move.param and m.start <= t]
            if active and t < moves[active[-1]].end:
                values[name] = _quantise(values[name], *ranges[active[-1]][name])
            if name in integers:
                values[name] = float(round(values[name]))
        found.add(tuple(values[name] for name in names))
    return sorted(found)


def _replaced(layer: Layer, values: Mapping[str, float]) -> Layer:
    """``layer`` with numeric fields set; an int field keeps an int."""
    typed = {
        name: round(v) if isinstance(getattr(layer, name), int) else v for name, v in values.items()
    }
    out: Layer = dataclasses.replace(layer, **typed)  # type: ignore[arg-type]
    return out


def _person_layer(layers: Sequence[Layer], actor_id: str) -> int:
    for k, layer in enumerate(layers):
        if isinstance(layer, CharactersLayer) and any(c.id == actor_id for c in layer.items):
            if layer.formation is not None:
                break
            return k
        if isinstance(layer, BoatLayer) and any(c.id == actor_id for c in layer.crew):
            break
    # validation (``shots.characters.character_issues``) rejects these before a bake
    raise NotImplementedError(f'character actor "{actor_id}" stands in a formation or crew')


def actor_layer(layers: Sequence[Layer], actor: ActorSpec) -> int:
    """The scene layer an actor is drawn with: its own, or a character's figures layer."""
    return _person_layer(layers, actor.id) if actor.kind == "character" else actor.layer_index


def param_base(layer: Layer, names: Iterable[str]) -> dict[str, float]:
    """The layer's own values of ``names``: where a parameter move starts."""
    return {n: float(getattr(layer, n)) for n in names}


class _Baker:
    def __init__(
        self,
        span: ShotSpan,
        script: Script,
        theme: Theme,
        root: Path,
        fps: int,
        outgoing: ShotSpan | None = None,
    ):
        self.span, self.script, self.theme, self.root, self.fps = span, script, theme, root, fps
        self.outgoing = outgoing
        shot = span.shot
        expanded = expand(shot.scene, theme)
        self.layers = expanded.layers
        overrides = shot.scene.depths if isinstance(shot.scene, LayerScene) else ()
        # M14: the script's own artwork/ folder is looked up before the theme library.
        self.script_dir: Path = script.path.resolve().parent
        planes = artwork_planes(self.layers, overrides, theme, self.script_dir)
        self.depths = effective_depths(self.layers, planes)[0]
        self.first = span.slides[0]
        self.style = expanded.style
        cache = EggshellCache()  # one per shot: parameter drawings reuse the eggshell
        self.ctx = SlideContext(script, theme, self.first, self.style, None, False, cache)
        self.dctx = DrawContext(
            theme, theme.palette, self.style.seed, self.first, cache, self.script_dir
        )

    def save(self, name: str, array: np.ndarray[Any, Any]) -> Path:
        path = self.root / name
        np.save(path, np.ascontiguousarray(array), allow_pickle=False)
        return path

    def draw(self, img: FloatImage, pieces: Iterable[_Piece]) -> FloatImage:
        for piece in pieces:
            layer = piece.layer
            if isinstance(layer, ArtworkLayer) and (piece.only is not None or piece.skip):
                art = artwork_library(self.theme, self.script_dir).get(
                    layer.name, self.theme.palette
                )
                only = piece.only
                if only is None:
                    only = frozenset(p.id for p in art.parts) - piece.skip
                index = piece.k + GROUND_LAYER + 1
                img = draw_parts(img, art, layer, self.dctx, index, art.parts, only)
            else:
                img = draw_indexed(img, [(piece.k, layer)], self.dctx)
        return img

    def matte(self, pieces: Sequence[_Piece]) -> FloatRGBA:
        return matte(lambda img: self.draw(img, pieces), CANVAS_H, CANVAS_W)

    # -- splitting ------------------------------------------------------------------

    def split(self) -> tuple[list[_Piece | None], dict[str, tuple[ActorSpec, _Piece]]]:
        """Still pieces per layer (None: drawn as a sprite) and each moved actor's piece; the
        actors a ``match`` join pushes into or pulls back from count as moved (the camera
        needs their box)."""
        moved = {m.move.actor for m in self.span.moves} - {CAMERA}
        entry = self.span.shot.transition
        if entry.kind == "match" and entry.to_actor:
            moved.add(entry.to_actor)
        if self.outgoing is not None:
            leave = self.outgoing.shot.transition
            if leave.kind == "match" and leave.from_actor:
                moved.add(leave.from_actor)
        actors = [a for a in self.span.shot.actors if a.id in moved]
        layers = list(self.layers)
        people: dict[str, int] = {}
        for a in actors:
            if a.kind == "character":
                people[a.id] = _person_layer(layers, a.id)
        reduced: list[Layer | None] = list(layers)
        for k in sorted(set(people.values())):
            layer = layers[k]
            assert isinstance(layer, CharactersLayer)
            keep = tuple(c for c in layer.items if c.id not in people)
            reduced[k] = dataclasses.replace(layer, items=keep) if keep else None
        skips: dict[int, frozenset[str]] = {}
        for a in actors:
            if a.kind == "part" and a.part is not None:
                skips[a.layer_index] = skips.get(a.layer_index, frozenset()) | {a.part}
        pieces: dict[str, tuple[ActorSpec, _Piece]] = {}
        for a in actors:
            if a.kind == "layer":
                k = a.layer_index
                rest = reduced[k]
                if rest is None:  # every character moves on its own: the rest is empty
                    base = layers[k]
                    assert isinstance(base, CharactersLayer)
                    rest = dataclasses.replace(base, items=())
                pieces[a.id] = (a, _Piece(k, rest, skip=skips.get(k, frozenset())))
                reduced[k] = None
            elif a.kind == "part" and a.part is not None:
                k = a.layer_index
                pieces[a.id] = (a, _Piece(k, layers[k], only=frozenset({a.part})))
            else:
                k = people[a.id]
                layer = layers[k]
                assert isinstance(layer, CharactersLayer)
                items = tuple(c for c in layer.items if c.id == a.id)
                pieces[a.id] = (a, _Piece(k, dataclasses.replace(layer, items=items)))
        still = [
            None if layer is None else _Piece(k, layer, skip=skips.get(k, frozenset()))
            for k, layer in enumerate(reduced)
        ]
        self.log_lost_loops(still, pieces)
        return still, pieces

    def log_lost_loops(
        self, still: Sequence[_Piece | None], pieces: Mapping[str, tuple[ActorSpec, _Piece]]
    ) -> None:
        if not self.span.shot.living:
            return
        for actor, piece in pieces.values():
            if actor.kind == "layer" and _is_moving(
                self.layers[piece.k], True, True, self.theme, self.script_dir
            ):
                log.debug(
                    "shot %s: layer actor %s is baked at rest (no loop)",
                    self.span.shot.id,
                    actor.id,
                )
        for maybe in still:
            if (
                maybe is not None
                and maybe.skip
                and _is_moving(maybe.layer, True, True, self.theme, self.script_dir)
            ):
                log.debug(
                    "shot %s: layer %d has parts cut out, baked at rest (no loop)",
                    self.span.shot.id,
                    maybe.k,
                )

    # -- background and loops -------------------------------------------------------

    def runs(
        self, still: Sequence[_Piece | None], cut: Collection[int]
    ) -> list[tuple[Depth, list[_Piece], bool]]:
        """Runs of still pieces of one depth, broken by sprites, loops and layers with cut
        pieces (they draw above their layer); a loop is a run of its own."""
        living = self.span.shot.living
        runs: list[tuple[Depth, list[_Piece], bool]] = []
        joinable = False
        for k, piece in enumerate(still):
            if piece is None:
                joinable = False
                continue
            loop = (
                living
                and not piece.skip
                and _is_moving(piece.layer, True, True, self.theme, self.script_dir)
            )
            depth = self.depths[k]
            if loop:
                runs.append((depth, [piece], True))
            elif joinable and runs[-1][0] == depth:
                runs[-1][1].append(piece)
            else:
                runs.append((depth, [piece], False))
            joinable = not loop and k not in cut
        return runs

    def background(
        self, runs: list[tuple[Depth, list[_Piece], bool]]
    ) -> tuple[list[DepthImage], list[LoopSprite]]:
        top, mid, bottom = self.style.ground
        rng = rng_for(self.style.seed, self.first, GROUND_LAYER)
        ground = lacquer_ground(
            rng, self.theme.palette, top, mid, bottom, width=CANVAS_W, height=CANVAS_H
        )
        first: list[_Piece] = []
        if runs and runs[0][0] == "far" and not runs[0][2] and runs[0][1][0].k == 0:
            first = runs.pop(0)[1]
        opaque = np.ones((CANVAS_H, CANVAS_W, 1), dtype=np.float32)
        back = np.concatenate([self.draw(ground, first), opaque], axis=-1)
        images = [DepthImage(self.save("bg_00.npy", back), "far", _ks(first), opaque=True)]
        loops: list[LoopSprite] = []
        animator = _Animator(self.ctx, _Plain(), True, self.layers, self.span.end - self.span.start)
        for depth, pieces, loop in runs:
            if loop:
                for plane in animator.planes(pieces[0].k, pieces[0].layer, depth):
                    loops.append(self.loop(plane, pieces[0].k, len(loops)))
                continue
            name = f"bg_{len(images):02d}.npy"
            images.append(DepthImage(self.save(name, self.matte(pieces)), depth, _ks(pieces)))
        if self.span.shot.living:
            for n, kind in enumerate(self.span.shot.particles):
                rng = rng_for(self.style.seed, self.first, PARTICLE_KEY + n)
                visual = REGIONS["visual"]
                plane = particle_sprite(
                    kind, self.theme.living, self.theme.palette, rng, animator.frames, visual
                )
                loops.append(self.loop(plane, len(self.layers) + n, len(loops)))
        return images, loops

    def loop(self, plane: AnyPlane, k: int, n: int) -> LoopSprite:
        path = self.root / f"loop_{n:02d}.npy"
        fps = self.theme.video.fps
        if isinstance(plane, SpritePlane):
            h, w = plane.size
            out = open_memmap(path, mode="w+", dtype=np.uint8, shape=(plane.frames, h, w, 4))
            for i in range(plane.frames):
                out[i] = _u8(plane.frame(i / plane.frames))
            out.flush()
            del out
            return LoopSprite(
                path, plane.depth, k, plane.origin, (h, w), plane.frames, plane.frames / fps
            )
        velocity = plane.velocity if isinstance(plane, DriftPlane) else (0.0, 0.0)
        self.save(path.name, _u8(plane.rgba)[None])
        return LoopSprite(path, plane.depth, k, (0, 0), (CANVAS_H, CANVAS_W), 1, 1 / fps, velocity)

    # -- actors ---------------------------------------------------------------------

    def pivot(
        self, actor: ActorSpec, size: tuple[int, int], origin: tuple[int, int]
    ) -> tuple[float, float]:
        """The point a drawing of ``size`` (h, w) at ``origin`` turns and scales about."""
        if actor.kind == "part":  # a part turns about its own centre
            return origin[0] + size[1] / 2, origin[1] + size[0] / 2
        return actor.rest.x, actor.rest.y

    def place(
        self, actor: ActorSpec, piece: _Piece, size: tuple[int, int], at: tuple[int, int], m: int
    ) -> tuple[tuple[float, float], tuple[int, int], float, int]:
        """(anchor, origin, drawn scale, drawn mirror) of a drawing of ``size`` (h, w) cut at
        canvas point ``at`` with margin ``m``: shared by sprites and pose caches."""
        pivot = self.pivot(actor, size, at)
        scale, mirror, (dx, dy) = self.drawn(actor, piece)
        origin = (at[0] + dx - m, at[1] + dy - m)
        return (pivot[0] - origin[0], pivot[1] - origin[1]), origin, scale, mirror

    def drawn(self, actor: ActorSpec, piece: _Piece) -> tuple[float, int, tuple[int, int]]:
        """Scale, mirror and (dx, dy) placement of the drawing relative to its layer. A layer
        actor is drawn by its layer (which parse set to the declared rest where it has the
        fields): what the layer cannot hold, the sprite's placement or the compositor does."""
        if actor.kind != "layer":
            return actor.rest.scale, actor.rest.mirror, (0, 0)
        own, rest = layer_rest(piece.layer), actor.rest
        return own.scale, own.mirror, (round(rest.x - own.x), round(rest.y - own.y))

    def sprite(self, actor: ActorSpec, piece: _Piece) -> Sprite:
        crop, at = _crop(self.matte([piece]))
        padded, _ = _with_margin(crop, at)
        m = (padded.shape[0] - crop.shape[0]) // 2
        anchor, origin, scale, mirror = self.place(actor, piece, crop.shape[:2], at, m)
        path = self.save(f"sprite_{actor.id}.npy", padded)
        size = (padded.shape[0], padded.shape[1])
        person = self.person(actor)
        height = person.placed.placement.height if person is not None else 0.0
        return Sprite(path, anchor, size, origin, scale, mirror, height)

    def person(self, actor: ActorSpec) -> Person | None:
        if actor.kind != "character":
            return None
        return person_for(self.layers, actor, self.theme.palette)

    def poses(self, actor: ActorSpec, piece: _Piece) -> PoseCache | None:
        """One drawing per distinct pose of the actor's frames; ``None`` without any."""
        person = self.person(actor)
        if person is None:
            return None
        idle = idle_for(person, self.style.seed, self.first)
        extra = self.outgoing.overlap_in if self.outgoing is not None else 0.0
        poses = pose_frames(self.span, person, self.theme, self.fps, idle=idle, extra=extra)
        if poses is None:
            return None
        layer = piece.layer
        assert isinstance(layer, CharactersLayer)
        distinct = list(dict.fromkeys(poses))
        index = {pose: n for n, pose in enumerate(distinct)}
        box = self.pose_box(person, piece, distinct)
        m = math.ceil(math.hypot(box.height, box.width) * ROTATE_MARGIN)
        at = (int(box.x0), int(box.y0))
        anchor, origin, scale, mirror = self.place(
            actor, piece, (int(box.height), int(box.width)), at, m
        )
        paths = []
        for n, pose in enumerate(distinct):

            def draw(img: FloatImage, pose: Pose = pose) -> FloatImage:
                return draw_characters_posed(img, layer, self.dctx, [pose])

            crop = _box_crop(matte(draw, CANVAS_H, CANVAS_W), box)
            padded = np.pad(crop, ((m, m), (m, m), (0, 0)))
            paths.append(self.save(f"pose_{actor.id}_{n:03d}.npy", _u8(padded)))
        size = (int(box.height) + 2 * m, int(box.width) + 2 * m)
        frames = tuple(index[pose] for pose in poses)
        height = person.placed.placement.height
        return PoseCache(
            frames, tuple(paths), anchor, size, origin, self.fps, scale, mirror, height
        )

    def pose_box(self, person: Person, piece: _Piece, poses: Sequence[Pose]) -> Box:
        """Whole-pixel canvas box holding the figure at rest and in every pose."""
        rest = alpha_bbox(self.matte([piece]))
        box = Box(*rest) if rest is not None else None
        for pose in poses:
            boxes = figure_boxes(
                dataclasses.replace(person.style, pose=pose), person.placed.placement
            )
            for part in (boxes.head, boxes.body, boxes.prop):
                if part is not None:
                    box = part if box is None else box.union(part)
        assert box is not None
        return Box(
            math.floor(box.x0) - BOX_SLACK,
            math.floor(box.y0) - BOX_SLACK,
            math.ceil(box.x1) + BOX_SLACK,
            math.ceil(box.y1) + BOX_SLACK,
        )

    def params(self, actor: ActorSpec, piece: _Piece) -> ParamCache | None:
        names = sorted(
            {n for m in self.span.moves if m.move.actor == actor.id for n in m.move.param}
        )
        if not names:
            return None
        layer = piece.layer
        base = param_base(layer, names)
        ints = [n for n in names if isinstance(getattr(layer, n), int)]
        values = param_values(self.span, actor, base, self.theme.animation, self.fps, ints)
        crops = []
        for vals in values:
            drawn = _replaced(layer, dict(zip(names, vals, strict=True)))
            crops.append(_crop(self.matte([dataclasses.replace(piece, layer=drawn)])))
        frames, at = union_frames(crops)
        m = math.ceil(math.hypot(frames[0].shape[0], frames[0].shape[1]) * ROTATE_MARGIN)
        scale, mirror, (dx, dy) = self.drawn(actor, piece)
        origin = (at[0] + dx - m, at[1] + dy - m)
        paths = tuple(
            self.save(f"param_{actor.id}_{i:03d}.npy", np.pad(f, ((m, m), (m, m), (0, 0))))
            for i, f in enumerate(frames)
        )
        size = (frames[0].shape[0] + 2 * m, frames[0].shape[1] + 2 * m)
        anchor = (actor.rest.x - origin[0], actor.rest.y - origin[1])
        return ParamCache(tuple(names), tuple(values), paths, anchor, size, origin, scale, mirror)

    # -- screen-fixed layers --------------------------------------------------------

    def photos(self) -> FloatMask | None:
        """Where the shot's photos cover the canvas: the sheen skips them, as on the still
        (only what they always cover on a living shot, as on a living slide)."""
        scene = self.span.shot.scene
        if not isinstance(scene, LayerScene):
            return None
        slide = dataclasses.replace(self.script.slides[self.first], scene=scene)
        return photo_cover(slide, self.theme, moving=self.span.shot.living)

    def finish(self) -> tuple[FloatImage, np.ndarray[Any, np.dtype[np.float32]]]:
        glow = sheen_field(CANVAS_H, CANVAS_W, self.theme.palette, self.style.sheen)
        sheen = unlit(glow, self.photos())
        rng = rng_for(self.style.seed, self.first, FINISH_LAYER)
        grain = grain_field(CANVAS_H, CANVAS_W, rng, self.theme.textures.grain)
        return np.asarray(sheen, dtype=np.float32), np.asarray(grain, dtype=np.float32)

    def waves(self) -> FloatRGBA:
        """The waves, unfinished: the compositor draws them over the scene and then adds the
        sheen and grain, as the still does."""
        theme = self.theme
        return _canvas_rgba(lambda cv: chrome.draw_waves(cv, theme.palette, theme.chrome.waves))

    def chrome(self) -> FloatRGBA:
        """The seal and the footer, drawn after the tone."""
        theme = self.theme

        def pillow(image: Image.Image) -> None:
            chrome.draw_seal(image, theme)
            if theme.chrome.footer.enabled:
                chrome.draw_footer(image, theme)

        return _pillow_matte(np.zeros((CANVAS_H, CANVAS_W, 4), dtype=np.float32), pillow)

    def text(self, index: int) -> FloatRGBA:
        """Slide ``index``'s own layer: tag, title and subtitle, caption, progress bar."""
        theme, slide = self.theme, self.script.slides[index]
        plan = plan_text(slide, theme)

        def pillow(image: Image.Image) -> None:
            chrome.draw_tag(image, slide.tag, theme)
            draw_text(image, plan, theme)
            chrome.draw_slide_image_caption(image, slide, theme)
            if theme.chrome.progress_bar:
                chrome.draw_progress_bar(image, theme, index, len(self.script.slides))

        return _pillow_matte(np.zeros((CANVAS_H, CANVAS_W, 4), dtype=np.float32), pillow)


def _box_crop(full: FloatRGBA, box: Box) -> FloatRGBA:
    """``full`` (the canvas) cut to whole-pixel ``box``, transparent where it leaves the canvas."""
    x0, y0, x1, y1 = int(box.x0), int(box.y0), int(box.x1), int(box.y1)
    out = np.zeros((y1 - y0, x1 - x0, 4), dtype=np.float32)
    sx0, sy0 = max(x0, 0), max(y0, 0)
    sx1, sy1 = min(x1, CANVAS_W), min(y1, CANVAS_H)
    if sx1 > sx0 and sy1 > sy0:
        out[sy0 - y0 : sy1 - y0, sx0 - x0 : sx1 - x0] = full[sy0:sy1, sx0:sx1]
    return out


def _ks(pieces: Sequence[_Piece]) -> tuple[int, ...]:
    return tuple(p.k for p in pieces)


def bake_shot(
    span: ShotSpan,
    script: Script,
    theme: Theme,
    root: Path,
    fps: int,
    *,
    outgoing: ShotSpan | None = None,
) -> BakedShot:
    """Bake ``span`` into ``.npy`` files directly under ``root`` (the shot's own directory,
    created if needed); ``fps`` is the video rate the parameter caches are sampled at.
    ``outgoing`` is the next shot, whose ``match`` transition names an actor of this one."""
    root.mkdir(parents=True, exist_ok=True)
    baker = _Baker(span, script, theme, root, fps, outgoing)
    still, pieces = baker.split()
    cut = {piece.k for _, piece in pieces.values()}
    images, loops = baker.background(baker.runs(still, cut))
    sprites: dict[str, Sprite] = {}
    params: dict[str, ParamCache] = {}
    poses: dict[str, PoseCache] = {}
    for actor_id, (actor, piece) in pieces.items():
        sprites[actor_id] = baker.sprite(actor, piece)
        cache = baker.params(actor, piece)
        if cache is not None:
            params[actor_id] = cache
        posed = baker.poses(actor, piece)
        if posed is not None:
            poses[actor_id] = posed
    sheen, grain = baker.finish()
    waves_path = baker.save("waves.npy", _u8(baker.waves()))
    frame_path = baker.save("frame.npy", _u8(_frame_plane(baker.ctx)))
    chrome_path = baker.save("chrome.npy", _u8(baker.chrome()))
    texts = tuple(
        baker.save(f"text_{n:02d}.npy", _u8(baker.text(index)))
        for n, index in enumerate(span.slides)
    )
    return BakedShot(
        tuple(images),
        MappingProxyType(sprites),
        MappingProxyType(params),
        tuple(loops),
        waves_path,
        frame_path,
        chrome_path,
        baker.save("sheen.npy", sheen),
        baker.save("grain.npy", grain),
        texts,
        tuple(script.slides[index].tone for index in span.slides),
        MappingProxyType(poses),
    )


__all__ = [
    "PARAM_STEPS", "BakedShot", "DepthImage", "LoopSprite", "ParamCache", "PoseCache", "Sprite",
    "actor_layer", "bake_shot", "param_base", "param_values",
]  # fmt: skip
