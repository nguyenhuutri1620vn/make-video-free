"""Picture-only joins between animated shots (M14, spec Goal 7, "Calls" 3 and 4).

A join never adds time (A.2.3): shot B starts at its fitted time and shot A runs on past that
start by ``B.overlap_in``. Over that window [B.start, B.start + overlap_in] the picture is
joined inside the visual region only (``cairo.clip``); everything outside it, and the whole
finish (waves, sheen, grain, frame, tone, chrome, text), is shot B's from B.start on. Before
B.start a frame is shot A's own.

- ``cut``: B only.
- ``dissolve``: A cross-fades into B over the whole overlap.
- ``match``: A has pushed in on ``from_actor`` by the join and B opens on ``to_actor`` and
  holds it until the cross-fade ends, then pulls back (``ShotFrames`` adds that camera); the
  pictures cross-fade between ``match_fade_from`` and ``match_fade_to`` of the overlap
  (0.3 to 0.7 by default), while both actors fill the view.
- ``follow``: A slides out and B slides in along ``direction`` (the way the picture moves:
  ``left`` sends A out to the left), eased with ``camera_ease``, motion-blurred by averaging
  ``blur_samples`` sub-frame offsets of the two pictures.
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from pathlib import Path
from typing import Final, cast, overload

import cairo

from history_shorts.artwork.load import artwork_library
from history_shorts.artwork.path import path_bounds
from history_shorts.config import AnimationSpec, Theme
from history_shorts.errors import Issue
from history_shorts.layout import PICTURE_WINDOW
from history_shorts.scene_config import ArtworkLayer, LayerScene
from history_shorts.shots.bake import BakedShot
from history_shorts.shots.composite import ShotFrames, clip_visual, depth_view
from history_shorts.shots.easing import Ease, ease
from history_shorts.shots.model import ActorSpec, Direction, ShotTransition
from history_shorts.shots.timeline import EPS, ShotSpan
from history_shorts.shots.tracks import actor_at, camera_at, to_screen

_VISUAL: Final = PICTURE_WINDOW
_STEP: Final[dict[str, tuple[int, int]]] = {
    "left": (-1, 0),
    "right": (1, 0),
    "up": (0, -1),
    "down": (0, 1),
}
_AT_START: Final = 1e-9  # a time this close after a shot start belongs to that shot


def _progress(b: ShotFrames, t: float) -> float:
    overlap = b.span.overlap_in
    return min(max((t - b.span.start) / overlap, 0.0), 1.0)


def _paint_shifted(
    ctx: cairo.Context[cairo.ImageSurface],
    picture: cairo.ImageSurface,
    shift: tuple[float, float],
    alpha: float,
) -> None:
    """The visual region of ``picture`` moved by ``shift``, at ``alpha``."""
    dx, dy = shift
    ctx.save()
    ctx.rectangle(
        _VISUAL.x0 + dx, _VISUAL.y0 + dy, _VISUAL.x1 - _VISUAL.x0, _VISUAL.y1 - _VISUAL.y0
    )
    ctx.clip()
    ctx.set_source_surface(picture, dx, dy)
    ctx.get_source().set_filter(cairo.FILTER_BILINEAR)
    ctx.paint_with_alpha(alpha)
    ctx.restore()


def _follow(
    a: ShotFrames, b: ShotFrames, t: float, direction: Direction, spec: AnimationSpec
) -> cairo.ImageSurface:
    pa, pb = a.picture(t), b.picture(t)
    out = pb  # drawn onto: the moved pictures are gathered in a group first
    sx, sy = _STEP[direction]
    length = (_VISUAL.x1 - _VISUAL.x0) if sx else (_VISUAL.y1 - _VISUAL.y0)
    n = max(spec.blur_samples, 1)
    ctx = cairo.Context(out)
    clip_visual(ctx)
    ctx.push_group()
    ctx.set_operator(cairo.OPERATOR_ADD)
    for i in range(n):
        at = t if n == 1 else t + (i / (n - 1) - 0.5) / b.fps
        e = ease(cast(Ease, spec.camera_ease), _progress(b, at), spec)
        _paint_shifted(ctx, pa, (sx * e * length, sy * e * length), 1 / n)
        _paint_shifted(ctx, pb, (sx * (e - 1) * length, sy * (e - 1) * length), 1 / n)
    ctx.pop_group_to_source()
    ctx.set_operator(cairo.OPERATOR_OVER)
    ctx.paint()
    out.flush()
    return out


def join_picture(
    a: ShotFrames, b: ShotFrames, t: float, kind: ShotTransition, spec: AnimationSpec
) -> cairo.ImageSurface:
    """The full-canvas picture at ``t`` (B.start <= t <= B.start + B.overlap_in) of shot ``a``
    joining shot ``b`` through ``kind``; outside the visual region it is ``b``'s picture."""
    if kind.kind == "cut" or b.span.overlap_in <= 0:
        return b.picture(t)
    if kind.kind == "follow":
        if kind.direction is None:  # parse reports it; never guess a direction
            raise ValueError(f'follow into shot "{b.span.shot.id}" has no direction')
        return _follow(a, b, t, kind.direction, spec)
    u = _progress(b, t)
    if kind.kind == "dissolve":
        w = u
    else:
        span = max(spec.match_fade_to - spec.match_fade_from, 1e-9)
        w = (u - spec.match_fade_from) / span
    w = min(max(w, 0.0), 1.0)
    if w >= 1:  # A is gone
        return b.picture(t)
    if w <= 0:  # B shows only outside the visual region
        out = a.picture(t)
        b.paint_outside(out, t)
        return out
    out = b.picture(t)
    ctx = cairo.Context(out)
    clip_visual(ctx)
    ctx.set_source_surface(a.picture(t), 0, 0)
    ctx.paint_with_alpha(1 - w)  # both pictures are opaque: A (1 - w) + B w
    out.flush()
    return out


def _joined(spans: Sequence[ShotSpan], index: int) -> bool:
    """Whether shot ``index`` enters from the shot right before it through a picture join."""
    if not 0 < index < len(spans):
        return False
    span = spans[index]
    return span.shot.transition.kind != "cut" and abs(spans[index - 1].end - span.start) < EPS


def open_shots(
    baked: Sequence[BakedShot], spans: Sequence[ShotSpan], theme: Theme
) -> list[ShotFrames]:
    """One ``ShotFrames`` per shot, each told its join neighbours: the next shot (for a
    ``match`` push-in) and the previous shot's last text (faded out as this shot starts)."""
    if len(baked) != len(spans):
        raise ValueError(f"{len(baked)} baked shots for {len(spans)} spans")
    return [open_shot(baked, spans, theme, index) for index in range(len(spans))]


def open_shot(
    baked: Sequence[BakedShot], spans: Sequence[ShotSpan], theme: Theme, index: int
) -> ShotFrames:
    """Shot ``index`` alone, as ``open_shots`` opens it (a worker opens only what it shows)."""
    outgoing = spans[index + 1] if _joined(spans, index + 1) else None
    before = baked[index - 1].texts if _joined(spans, index) else ()
    lead = before[-1] if before else None
    return ShotFrames(baked[index], spans[index], theme, outgoing=outgoing, lead_text=lead)


class LazyShots(Sequence[ShotFrames]):
    """Every shot of the script, each opened by ``open_shot`` when first shown. Frames are
    asked for forward in time (the video, the contact sheets), so only the shot asked for and
    the one before it (a join reads both) stay open: one ``ShotFrames`` holds several
    full-canvas buffers. A shot closed and asked for again is reopened, identically."""

    def __init__(self, baked: Sequence[BakedShot], spans: Sequence[ShotSpan], theme: Theme):
        if len(baked) != len(spans):
            raise ValueError(f"{len(baked)} baked shots for {len(spans)} spans")
        self.baked, self.spans, self.theme = baked, spans, theme
        self.open: dict[int, ShotFrames] = {}

    def __len__(self) -> int:
        return len(self.spans)

    @overload
    def __getitem__(self, index: int) -> ShotFrames: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[ShotFrames]: ...

    def __getitem__(self, index: int | slice) -> ShotFrames | Sequence[ShotFrames]:
        if isinstance(index, slice):
            return [self[i] for i in range(len(self))[index]]
        index = range(len(self))[index]  # negative indices and bounds as a list
        if index not in self.open:
            for stale in [k for k in self.open if k not in (index, index - 1)]:
                del self.open[stale]
            self.open[index] = open_shot(self.baked, self.spans, self.theme, index)
        return self.open[index]


def frame_count(spans: Sequence[ShotSpan], fps: int) -> int:
    """Frames of the whole video: joins overlap, so this is the fitted length in frames."""
    return round(spans[-1].end * fps) if spans else 0


def frame_at(shots: Sequence[ShotFrames], spans: Sequence[ShotSpan], t: float) -> bytes:
    """The finished frame at absolute time ``t`` (RGB24, 1080x1920): the shot showing at
    ``t``, joined with the previous one inside its overlap, finished by that shot."""
    starts = [span.start for span in spans]
    index = max(bisect.bisect_right(starts, t + _AT_START) - 1, 0)
    b, span = shots[index], spans[index]
    if _joined(spans, index) and span.overlap_in > 0 and t < span.start + span.overlap_in:
        picture = join_picture(shots[index - 1], b, t, span.shot.transition, b.spec)
        return b.finish_frame(picture, t)
    return b.frame(t)


def _drawn_at(
    span: ShotSpan, actor: ActorSpec, theme: Theme, script_dir: Path | None
) -> tuple[float, float]:
    """The canvas point an actor at rest is drawn about, as the compositor places it: a
    layer or character at its rest position; a part (whose rest is an offset, 0, 0) at the
    middle of its own box in its artwork layer."""
    scene = span.shot.scene
    if actor.kind != "part" or not isinstance(scene, LayerScene):
        return (actor.rest.x, actor.rest.y)
    layer = scene.layers[actor.layer_index]
    if not isinstance(layer, ArtworkLayer):
        return (actor.rest.x, actor.rest.y)
    art = artwork_library(theme, script_dir).get(layer.name, theme.palette)
    part = next((p for p in art.parts if p.id == actor.part), None)
    if part is None:  # the part check reports it
        return (actor.rest.x, actor.rest.y)
    x0, y0, x1, y1 = path_bounds(part.ops)
    return (
        layer.x + layer.flip * layer.scale * (x0 + x1) / 2,
        layer.y + layer.scale * (y0 + y1) / 2,
    )


def _off_screen(
    span: ShotSpan, actor_id: str | None, t: float, theme: Theme, script_dir: Path | None
) -> tuple[float, float] | None:
    """Where actor ``actor_id`` of ``span`` is on screen at ``t`` when that is outside the
    visual region (the shot's own camera, without the match camera); ``None`` when inside."""
    actors = {a.id: a for a in span.shot.actors}
    actor = actors[actor_id or ""]
    spec = theme.animation
    pose = actor_at(span, actor, t, spec)
    cx, cy = _drawn_at(span, actor, theme, script_dir)
    view = depth_view(camera_at(span, t, spec, actors), actor.depth, theme.living)
    x, y = to_screen(view, (cx + pose.x - actor.rest.x, cy + pose.y - actor.rest.y))
    if _VISUAL.x0 <= x <= _VISUAL.x1 and _VISUAL.y0 <= y <= _VISUAL.y1:
        return None
    return (x, y)


def match_issues(
    spans: Sequence[ShotSpan], theme: Theme, file: str, script_dir: Path | None = None
) -> list[Issue]:
    """Errors for ``match`` joins whose actors are missing or off screen at the join.
    ``script_dir`` is where the script's own ``artwork/`` folder is looked up."""
    issues: list[Issue] = []
    for index in range(1, len(spans)):
        b = spans[index]
        transition = b.shot.transition
        if transition.kind != "match" or not _joined(spans, index):
            continue
        where = f"shots.{b.shot.id}.transition"
        for key, span, actor_id in (
            ("from", spans[index - 1], transition.from_actor),
            ("to", b, transition.to_actor),
        ):
            if actor_id not in {a.id for a in span.shot.actors}:
                issues.append(
                    Issue(
                        file,
                        f"{where}.{key}",
                        f'unknown match actor "{actor_id}" in shot "{span.shot.id}"',
                        "error",
                    )
                )
                continue
            point = _off_screen(span, actor_id, b.start, theme, script_dir)
            if point is None:
                continue
            issues.append(
                Issue(
                    file,
                    f"{where}.{key}",
                    f'match actor "{actor_id}" of shot "{span.shot.id}" is off screen at the '
                    f"join ({point[0]:.0f}, {point[1]:.0f} at {b.start:g}s)",
                    "error",
                )
            )
    return issues


__all__ = [
    "LazyShots", "frame_at", "frame_count", "join_picture",
    "match_issues", "open_shot", "open_shots",
]  # fmt: skip
