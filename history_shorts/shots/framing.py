"""Heads kept in the picture (M14): no character's head above the top of the picture window.

A shot's camera zooms about its centre, so a tall figure under a zoom whose centre sits low
(at the figure's waist or feet) has its head pushed above the window and cut off by the
frame. ``head_issues`` follows every figure of every shot (character actors along their
moves, the others where they stand) through the shot's camera, one sample per video frame,
and reports the worst frame of each figure as an error.

Only the top edge is checked: a figure may walk out through a side on purpose, but a head
cut off at the top is never staging.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final

from history_shorts.characters import resolve_style
from history_shorts.characters.figure import Placement, figure_boxes
from history_shorts.characters.formations import PlacedCharacter
from history_shorts.config import Script, Theme
from history_shorts.errors import Issue
from history_shorts.layout import PICTURE_WINDOW
from history_shorts.living.depth import artwork_planes, effective_depths
from history_shorts.scene.boat import crew_placements
from history_shorts.scene.people import placed_characters
from history_shorts.scene.templates import expand
from history_shorts.scene_config import BoatLayer, CharactersLayer, Depth, LayerScene
from history_shorts.shots.composite import depth_view
from history_shorts.shots.model import CAMERA, CameraView
from history_shorts.shots.timeline import ShotSpan
from history_shorts.shots.tracks import actor_at, camera_at, drawn_height, to_screen

# A head may touch the window's top edge by this much (anti-aliasing, a hat's tip).
SLACK_PX: Final = 4.0


def _figures(layers: Sequence[object]) -> Iterator[tuple[int, str, PlacedCharacter]]:
    """(layer index, name for messages, placed figure) for every character of the scene."""
    for k, layer in enumerate(layers):
        try:
            if isinstance(layer, CharactersLayer):
                placed = placed_characters(layer)
            elif isinstance(layer, BoatLayer):
                placed = crew_placements(layer)
            else:
                continue
        except ValueError:  # reported by the scene checks
            continue
        for n, item in enumerate(placed):
            yield k, item.spec.id or f"layers[{k}] figure {n}", item


def _camera_path(script: Script, span: ShotSpan, t: float) -> str:
    """The camera move in effect at ``t`` (the last one started), else the shot's scene."""
    numbered = [(i, j) for i in span.slides for j in range(len(script.slides[i].moves))]
    found = f"shots.{span.shot.id}.scene"
    for (i, j), m in zip(numbered, span.moves, strict=True):
        if m.move.actor == CAMERA and m.start <= t + 1e-9:
            found = f"slides[{i}].moves[{j}]"
    return found


def _span_issues(span: ShotSpan, script: Script, theme: Theme) -> Iterator[Issue]:
    scene = span.shot.scene
    layers = expand(scene, theme).layers
    overrides = scene.depths if isinstance(scene, LayerScene) else ()
    script_dir: Path = script.path.resolve().parent
    depths = effective_depths(layers, artwork_planes(layers, overrides, theme, script_dir))[0]
    actors = {a.id: a for a in span.shot.actors}
    spec, fps = theme.animation, theme.video.fps
    frames = [span.start + i / fps for i in range(round((span.end - span.start) * fps) + 1)]
    cameras = [camera_at(span, t, spec, actors) for t in frames]
    views: dict[str, list[CameraView]] = {}

    def view_at(depth: Depth, i: int) -> CameraView:
        if depth not in views:
            views[depth] = [depth_view(c, depth, theme.living) for c in cameras]
        return views[depth][i]

    window = PICTURE_WINDOW
    for k, name, placed in _figures(layers):
        try:
            style = resolve_style(placed.spec, theme.palette)
        except KeyError:  # reported by the palette checks
            continue
        actor = actors.get(placed.spec.id) if placed.spec.id else None
        if actor is not None and actor.kind != "character":
            actor = None
        depth = actor.depth if actor is not None else depths[k]
        worst: tuple[float, float] | None = None  # (screen top, time)
        for i, t in enumerate(frames):
            if actor is None:
                placement = placed.placement
            else:
                at = actor_at(span, actor, t, spec)
                h = drawn_height(placed.placement.height, at.scale, actor.rest.scale)
                if h <= 0:
                    continue
                placement = Placement(at.x, at.y, h, at.mirror)
            head = figure_boxes(style, placement).head
            view = view_at(depth, i)
            x0, top = to_screen(view, (head.x0, head.y0))
            x1, _ = to_screen(view, (head.x1, head.y1))
            if x1 < window.x0 or x0 > window.x1:
                continue  # out through a side: not a cut head
            if top < window.y0 - SLACK_PX and (worst is None or top < worst[0]):
                worst = (top, t)
        if worst is None:
            continue
        top, t = worst
        yield Issue(
            script.path.name,
            _camera_path(script, span, t),
            f'character "{name}" has its head cut off at the top of the picture in shot '
            f'"{span.shot.id}" (head top at screen y {round(top)}, the picture starts at '
            f"{round(window.y0)}, {t - span.start:.1f} s into the shot): lower the camera "
            '"y", zoom in less, or make the figure shorter',
            "error",
        )


def head_issues(spans: Sequence[ShotSpan], script: Script, theme: Theme) -> list[Issue]:
    """Errors for figures whose head goes above the picture window in a shot."""
    return [issue for span in spans for issue in _span_issues(span, script, theme)]
