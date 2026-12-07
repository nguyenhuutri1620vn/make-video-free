"""Character actors of an animated shot (M14): their poses over the shot and FR-48.

A character actor stands in a characters layer with its own ``x`` (a ``Person``). Its
``action`` moves run through the M10 ``timeline`` exactly as a living slide's actions do,
with shot-local times; on a living shot its idle breathing is added on top, as the M10
living path does. Poses are sampled once per video frame (``pose_frames``), so the baker
draws at most one sprite per distinct frame.

A character in a formation or a boat crew is placed by its group; it cannot be cut out
and moved on its own. ``character_issues`` reports such an actor as a validation error,
and checks FR-48 on the union of the boxes a moving character takes over its shot (walk
path, bob, turns, scale and action poses) against the seal, tag, text and other heads.
"""

from __future__ import annotations

import dataclasses
import math
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from history_shorts.characters import resolve_style
from history_shorts.characters.figure import FigureBoxes, Placement, figure_boxes
from history_shorts.characters.formations import PlacedCharacter
from history_shorts.characters.idle import IdleParams, idle_params, idle_pose
from history_shorts.characters.pose import Pose, add
from history_shorts.characters.roles import CharacterStyle
from history_shorts.characters.timeline import timeline
from history_shorts.chrome import seal_box, tag_box
from history_shorts.compose import GROUND_LAYER, rng_for
from history_shorts.config import Palette, Script, Theme
from history_shorts.errors import Issue, Issues
from history_shorts.primitives import Box
from history_shorts.scene.boat import crew_placements
from history_shorts.scene.people import CHAR_KEY, CHAR_STRIDE, placed_characters
from history_shorts.scene.templates import expand
from history_shorts.scene_config import BoatLayer, CharactersLayer, Layer
from history_shorts.script_config import SlideAction
from history_shorts.shots.model import CAMERA, ActorSpec
from history_shorts.shots.timeline import ShotSpan
from history_shorts.shots.tracks import actor_at, drawn_height, walk_bob_at
from history_shorts.text import TextFitError, plan_text

Group = Literal["free", "formation", "crew"]
GROUP_NAMES: Final = {"formation": "a formation", "crew": "a boat crew"}


@dataclass(frozen=True, slots=True)
class Person:
    """A character actor placed by its own ``x``: layer ``k`` of the expanded scene, ``n``
    its draw-order position there (the M10 idle RNG key)."""

    actor: ActorSpec
    k: int
    n: int
    placed: PlacedCharacter
    style: CharacterStyle


def group_of(layers: Sequence[Layer], actor_id: str) -> tuple[Group, int] | None:
    """Where character ``actor_id`` stands: ("free" | "formation" | "crew", layer index)."""
    for k, layer in enumerate(layers):
        if isinstance(layer, CharactersLayer) and any(c.id == actor_id for c in layer.items):
            return ("formation" if layer.formation is not None else "free"), k
        if isinstance(layer, BoatLayer) and any(c.id == actor_id for c in layer.crew):
            return "crew", k
    return None


def person_for(layers: Sequence[Layer], actor: ActorSpec, palette: Palette) -> Person | None:
    """``actor`` as a free-standing figure; ``None`` in a formation, a crew or not found."""
    found = group_of(layers, actor.id)
    if found is None or found[0] != "free":
        return None
    k = found[1]
    layer = layers[k]
    assert isinstance(layer, CharactersLayer)
    try:
        placed = placed_characters(layer)
        style_of = [resolve_style(p.spec, palette) for p in placed]
    except (ValueError, KeyError):  # reported by the scene checks
        return None
    n = next(i for i, p in enumerate(placed) if p.spec.id == actor.id)
    return Person(actor, k, n, placed[n], style_of[n])


def shot_actions(span: ShotSpan, actor_id: str) -> list[SlideAction]:
    """The actor's ``action`` moves as M10 actions in shot-local seconds."""
    return [
        SlideAction(
            actor_id,
            m.move.action,
            m.start - span.start,
            m.end - m.start if m.move.dur > 0 else None,
        )
        for m in span.moves
        if m.move.actor == actor_id and m.move.action is not None
    ]


def idle_for(person: Person, seed: int, slide_index: int) -> IdleParams | None:
    """The person's idle phases, keyed as the M10 living path keys them; ``None`` when its
    spec turns idle life off."""
    if not person.placed.spec.idle:
        return None
    index = person.k + GROUND_LAYER + 1
    return idle_params(rng_for(seed, slide_index, CHAR_KEY + index * CHAR_STRIDE + person.n))


def pose_frames(
    span: ShotSpan,
    person: Person,
    theme: Theme,
    fps: int,
    *,
    idle: IdleParams | None = None,
    extra: float = 0.0,
) -> list[Pose] | None:
    """The pose at every frame ``i`` (shot-local time ``i / fps``) up to the shot end plus
    ``extra`` seconds; ``None`` when the figure never leaves its still drawing (no action
    on a shot that is not living). Idle life (``idle``) repeats every whole number of frames
    of ``idle_loop_seconds``, so its poses recur exactly."""
    actions = shot_actions(span, person.actor.id)
    if not actions and not span.shot.living:
        return None
    spec = theme.living
    at = timeline(person.placed.spec.pose, person.style.prop, actions, None, spec)
    period = spec.idle_loop_seconds
    loop = max(round(period * fps), 1)
    count = round((span.end - span.start + extra) * fps)
    poses: list[Pose] = []
    for i in range(count + 1):
        pose = at(i / fps)
        if idle is not None and span.shot.living:
            pose = add(pose, idle_pose(idle, (i % loop) / fps, period, spec))
        poses.append(pose)
    return poses


# --------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------


def _moved(spans: Sequence[ShotSpan], index: int) -> dict[str, str | None]:
    """Character ids that move in shot ``index`` -> the slide move first naming them
    (``None``: only a ``match`` join takes them)."""
    span = spans[index]
    kinds = {a.id: a.kind for a in span.shot.actors}
    out: dict[str, str | None] = {}
    for m in span.moves:
        if m.move.actor != CAMERA and kinds.get(m.move.actor) == "character":
            out.setdefault(m.move.actor, None)
    joins = [span.shot.transition.to_actor if span.shot.transition.kind == "match" else None]
    if index + 1 < len(spans) and spans[index + 1].shot.transition.kind == "match":
        joins.append(spans[index + 1].shot.transition.from_actor)
    for actor_id in joins:
        if actor_id is not None and kinds.get(actor_id) == "character":
            out.setdefault(actor_id, None)
    return out


def _move_path(script: Script, span: ShotSpan, actor_id: str) -> str:
    for index in span.slides:
        for j, move in enumerate(script.slides[index].moves):
            if move.actor == actor_id:
                return f"slides[{index}].moves[{j}]"
    return f"shots.{span.shot.id}.transition"


def _fmt(box: Box) -> str:
    return f"({round(box.x0)},{round(box.y0)},{round(box.x1)},{round(box.y1)})"


def _union(a: FigureBoxes, b: FigureBoxes) -> FigureBoxes:
    prop = a.prop if b.prop is None else (b.prop if a.prop is None else a.prop.union(b.prop))
    return FigureBoxes(a.head.union(b.head), a.body.union(b.body), prop)


def _turned(box: Box, pivot: tuple[float, float], degrees: float) -> Box:
    """Bounds of ``box`` turned by ``degrees`` about ``pivot`` (as Cairo rotates, y down)."""
    if not degrees:
        return box
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    px, py = pivot
    xs, ys = [], []
    for x in (box.x0, box.x1):
        for y in (box.y0, box.y1):
            dx, dy = x - px, y - py
            xs.append(px + dx * c - dy * s)
            ys.append(py + dx * s + dy * c)
    return Box(min(xs), min(ys), max(xs), max(ys))


def _turned_boxes(boxes: FigureBoxes, pivot: tuple[float, float], degrees: float) -> FigureBoxes:
    prop = None if boxes.prop is None else _turned(boxes.prop, pivot, degrees)
    return FigureBoxes(
        _turned(boxes.head, pivot, degrees), _turned(boxes.body, pivot, degrees), prop
    )


def _own(boxes: FigureBoxes) -> list[Box]:
    return [b for b in (boxes.head, boxes.body, boxes.prop) if b is not None]


def shot_boxes(span: ShotSpan, person: Person, theme: Theme) -> FigureBoxes:
    """FR-48 boxes holding the person in every frame of the shot: its walk (with the bob),
    moves, scale, rotation, turns and action poses (idle sway left out, as on living
    slides). A rotated frame adds the bounds of its rotated boxes."""
    spec, fps = theme.animation, theme.video.fps
    poses = pose_frames(span, person, theme, fps)
    height = person.placed.placement.height
    seen: set[tuple[float, float, float, float, int, Pose | None]] = set()
    total: FigureBoxes | None = None
    for i in range(round((span.end - span.start) * fps) + 1):
        t = span.start + i / fps
        at = actor_at(span, person.actor, t, spec)
        h = drawn_height(height, at.scale, person.actor.rest.scale)
        y = at.y + walk_bob_at(span, person.actor, t, spec, h)
        pose = poses[i] if poses is not None else None
        key = (at.x, y, h, at.rotate, at.mirror, pose)
        if key in seen or h <= 0:
            continue
        seen.add(key)
        style = person.style if pose is None else dataclasses.replace(person.style, pose=pose)
        boxes = figure_boxes(style, Placement(at.x, y, h, at.mirror))
        boxes = _turned_boxes(boxes, (at.x, y), at.rotate)
        total = boxes if total is None else _union(total, boxes)
    return total if total is not None else figure_boxes(person.style, person.placed.placement)


def _targets(span: ShotSpan, script: Script, theme: Theme) -> Iterator[tuple[str, Box]]:
    yield "seal", seal_box(theme)
    for index in span.slides:
        slide = script.slides[index]
        tag = tag_box(slide.tag, theme)
        if tag is not None:
            yield "tag", tag
        try:
            plan = plan_text(slide, theme)
        except TextFitError:
            continue  # reported by the text-fit check
        yield "title", plan.title_box
        if plan.subtitle_box is not None:
            yield "subtitle", plan.subtitle_box


def _others(layers: Sequence[Layer], palette: Palette) -> Iterator[tuple[str, PlacedCharacter]]:
    """Every placed character of the scene with a name for messages."""
    for k, layer in enumerate(layers):
        try:
            if isinstance(layer, CharactersLayer):
                placed = placed_characters(layer)
            elif isinstance(layer, BoatLayer):
                placed = crew_placements(layer)
            else:
                continue
        except ValueError:
            continue
        for n, item in enumerate(placed):
            yield item.spec.id or f"layers[{k}] figure {n}", item


def _span_issues(
    spans: Sequence[ShotSpan], index: int, script: Script, theme: Theme
) -> Iterator[Issue]:
    span = spans[index]
    moved = _moved(spans, index)
    if not moved:
        return
    file = script.path.name
    layers = expand(span.shot.scene, theme).layers
    actors = {a.id: a for a in span.shot.actors}
    people: dict[str, Person] = {}
    for actor_id in moved:
        found = group_of(layers, actor_id)
        path = _move_path(script, span, actor_id)
        if found is not None and found[0] != "free":
            yield Issue(
                file,
                path,
                f'character actor "{actor_id}" stands in {GROUP_NAMES[found[0]]}: it cannot '
                'move on its own in a shot; give it its own "x" in a characters layer '
                "without a formation",
                "error",
            )
            continue
        person = person_for(layers, actors[actor_id], theme.palette)
        if person is not None:
            people[actor_id] = person
    yield from _action_issues(file, span, script, people)
    reach = {actor_id: shot_boxes(span, p, theme) for actor_id, p in people.items()}
    targets = list(_targets(span, script, theme))
    for actor_id, boxes in reach.items():
        path = _move_path(script, span, actor_id)
        hit: set[str] = set()
        for label, target in targets:
            mine = next((b for b in _own(boxes) if b.intersects(target)), None)
            if mine is not None and label not in hit:
                hit.add(label)
                yield Issue(
                    file,
                    path,
                    f'character actor "{actor_id}" overlaps the {label} during shot '
                    f'"{span.shot.id}" (union box {_fmt(mine)}, {label} box {_fmt(target)})',
                    "error",
                )
        yield from _head_issues(file, path, actor_id, people, reach, layers, theme.palette)


_BASE: Final = "@"
_FIELDS: Final = {".do": ".action", ".who": ".actor"}  # SlideAction field -> Move field


def _action_issues(
    file: str, span: ShotSpan, script: Script, people: dict[str, Person]
) -> Iterator[Issue]:
    """The M10 action rules (``checks.check_action_list``) over the shot's ``action``
    moves of free-standing characters, in shot-local time; paths name the moves."""
    from history_shorts.checks import check_action_list

    numbered = [(index, j) for index in span.slides for j in range(len(script.slides[index].moves))]
    actions: list[SlideAction] = []
    paths: list[str] = []
    for (index, j), m in zip(numbered, span.moves, strict=True):
        if m.move.action is None or m.move.actor not in people:
            continue
        seconds = m.end - m.start if m.move.dur > 0 else None
        actions.append(SlideAction(m.move.actor, m.move.action, m.start - span.start, seconds))
        paths.append(f"slides[{index}].moves[{j}]")
    if not actions:
        return
    styles = {aid: (p.placed.spec, p.style) for aid, p in people.items()}
    ids = {aid: aid for aid in people}
    found = Issues()
    check_action_list(file, _BASE, actions, styles, ids, span.end - span.start, found)
    pattern = re.compile(rf"^{re.escape(_BASE)}\.actions\[(\d+)\](.*)$")
    for issue in found.items:
        match = pattern.match(issue.path)
        if match is None:
            yield issue
            continue
        k, field = int(match.group(1)), match.group(2)
        message = re.sub(r"actions\[(\d+)\]", lambda g: paths[int(g.group(1))], issue.message)
        yield dataclasses.replace(
            issue,
            path=paths[k] + _FIELDS.get(field, field),
            message=f'character actor "{actions[k].who}": {message}',
        )


def _head_issues(
    file: str,
    path: str,
    actor_id: str,
    people: dict[str, Person],
    reach: dict[str, FigureBoxes],
    layers: Sequence[Layer],
    palette: Palette,
) -> Iterator[Issue]:
    """The moving figure reaching another head it does not touch at rest."""
    me = people[actor_id]
    rest = figure_boxes(me.style, me.placed.placement)
    for name, other in _others(layers, palette):
        if other.spec.id == actor_id:
            continue
        try:
            style = resolve_style(other.spec, palette)
        except KeyError:
            continue
        still = figure_boxes(style, other.placement).head
        head = reach[name].head if name in reach else still
        if any(b.intersects(head) for b in _own(reach[actor_id])) and not any(
            b.intersects(still) for b in _own(rest)
        ):
            yield Issue(
                file,
                path,
                f'character actor "{actor_id}" reaches the head of "{name}" while it moves',
                "error",
            )


def character_issues(spans: Sequence[ShotSpan], script: Script, theme: Theme) -> list[Issue]:
    """Errors for moving character actors: in a formation or crew, or (FR-48) reaching the
    seal, a tag, title or subtitle of the shot's slides, or another head, over the shot."""
    issues: list[Issue] = []
    for index in range(len(spans)):
        issues.extend(_span_issues(spans, index, script, theme))
    return issues


__all__ = [
    "Person", "character_issues", "group_of", "idle_for", "person_for", "pose_frames",
    "shot_actions", "shot_boxes",
]  # fmt: skip
