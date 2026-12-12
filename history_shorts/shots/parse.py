"""Schema 2.6 shots (M14): parse ``shots`` and slide ``moves``, and check them against slides.

``script_config`` imports this module, so it must not import ``script_config`` or ``config``
while loading; the few constants it needs from there are imported inside the functions.
Nothing here reads files: the check that a part actor names a part of its artwork needs the
theme's artwork library and lives in ``check_part_actors`` (called from ``checks``).
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, cast

from history_shorts.errors import Issue, Issues, ValidationFailed
from history_shorts.scene_config import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    DEPTH_NAMES,
    ArtworkLayer,
    BoatLayer,
    CharactersLayer,
    CharacterSpec,
    Depth,
    ImageLayer,
    Layer,
    LayerScene,
    TemplateScene,
    parse_scene,
)
from history_shorts.shots.model import (
    CAMERA,
    CAMERA_HOME,
    TEMPLATE_LAYER,
    ActorSpec,
    CameraView,
    Direction,
    Move,
    PathKind,
    Shot,
    ShotTransition,
    Transform,
    TransitionKind,
)
from history_shorts.validation import Ctx, is_number

if TYPE_CHECKING:
    from history_shorts.artwork.load import ArtworkLibrary, ArtworkLookup
    from history_shorts.config import Palette
    from history_shorts.script_config import Script

SHOT_ID_RE: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
ACTOR_ID_RE: Final = re.compile(r"[a-z0-9_]{1,32}")
SHOT_KEYS: Final = ("scene", "actors", "camera", "transition", "living", "particles", "auto_sfx")
ACTOR_KEYS: Final = ("id", "layer", "x", "y", "rotate", "scale", "opacity", "mirror", "depth")
MOVE_KEYS: Final = (
    "actor", "at", "for", "ease", "to", "param", "path", "bend", "action", "walk_to", "follow",
)  # fmt: skip
TRANSITION_KINDS: Final = ("cut", "dissolve", "match", "follow")
DIRECTIONS: Final = ("left", "right", "up", "down")
PATH_KINDS: Final = ("line", "arc")
TRANSFORM_PROPS: Final = ("x", "y", "rotate", "scale", "opacity", "mirror")
DEFAULT_EASE: Final = "in_out"
DEFAULT_DEPTH: Final[Depth] = "mid"
MAX_MOVES = 64
POSITION_RANGE: Final = (-10000.0, 10000.0)
ZOOM_RANGE: Final = (0.25, 8.0)
MAX_ROTATE = 3600.0
MAX_SECONDS = 600.0
PLAIN_PREFIX: Final = "_"  # shot id of a 2.6 slide without ``shot`` is ``_<slide id>``
PLAIN_TRANSITIONS: Final = ("cut", "dissolve")


def plain_shot_id(slide_id: str) -> str:
    return f"{PLAIN_PREFIX}{slide_id}"


# --------------------------------------------------------------------------------------
# Scenes and actors
# --------------------------------------------------------------------------------------


def split_layer_ids(ctx: Ctx, raw_scene: object) -> tuple[object, dict[int, str]]:
    """The scene without its layers' ``id`` keys, and ``{layer index: id}``.

    ``ctx`` is the scene's path. Ids are checked here; the existing layer parser never
    sees them, so it does not warn about an unknown key.
    """
    layers = raw_scene.get("layers") if isinstance(raw_scene, dict) else None
    if not isinstance(layers, list):
        return raw_scene, {}
    ids: dict[int, str] = {}
    cleaned: list[Any] = []
    for k, layer in enumerate(layers):
        if isinstance(layer, dict) and "id" in layer:
            layer = dict(layer)
            where = ctx.at("layers").idx(k)
            value = layer.pop("id")
            if not isinstance(value, str) or not ACTOR_ID_RE.fullmatch(value):
                where.at("id").error("must match [a-z0-9_]{1,32}")
            else:
                ids[k] = value
        cleaned.append(layer)
    return {**cast("dict[str, Any]", raw_scene), "layers": cleaned}, ids


def layer_rest(layer: object) -> Transform:
    """Where a layer draws itself: its own ``x``, ``y``, ``scale`` and ``flip`` (defaults
    0, 0, 1, 1 for the fields it lacks)."""

    def number(name: str, default: float) -> float:
        value = getattr(layer, name, default)
        return float(value) if is_number(value) else default

    flip = getattr(layer, "flip", 1)
    return Transform(
        x=number("x", 0.0),
        y=number("y", 0.0),
        scale=number("scale", 1.0),
        mirror=flip if flip in (1, -1) else 1,
    )


def _character_rest(spec: CharacterSpec, baseline: float | None = None) -> Transform:
    """A character's own ``x`` and ``baseline``; without its own baseline, the layer's
    (``baseline``), as the still drawing places it."""
    y = spec.baseline if spec.baseline is not None else baseline
    return Transform(spec.x or 0.0, y or 0.0, mirror=spec.facing or 1)


def _crew(layer: object) -> tuple[CharacterSpec, ...]:
    if isinstance(layer, CharactersLayer):
        return layer.items
    if isinstance(layer, BoatLayer):
        return layer.crew
    return ()


def _character_actors(
    crew_ctx: Ctx,
    index: int,
    crew: Sequence[CharacterSpec],
    depth: Depth,
    baseline: float | None = None,
) -> list[tuple[Ctx, ActorSpec]]:
    """Character actors of one crew list; ``crew_ctx`` is that list's path and ``baseline``
    the layer baseline of characters without their own."""
    return [
        (
            crew_ctx.idx(n).at("id"),
            ActorSpec(spec.id, "character", index, None, _character_rest(spec, baseline), depth),
        )
        for n, spec in enumerate(crew)
        if spec.id
    ]


def build_actors(
    ctx: Ctx, scene: LayerScene | TemplateScene, ids: Mapping[int, str]
) -> list[ActorSpec]:
    """Actors of a scene: layers with an ``id``, and characters with a ``CharacterSpec.id``.

    ``ctx`` is the scene's path. Records an error for an id used twice, the reserved id
    ``camera`` and an id on an image layer.
    """
    pairs: list[tuple[Ctx, ActorSpec]] = []
    if isinstance(scene, TemplateScene):
        pairs += _character_actors(
            ctx.at("characters"), TEMPLATE_LAYER, scene.characters or (), DEFAULT_DEPTH
        )
        for b, boat in enumerate(scene.boats or ()):
            crew_ctx = ctx.at("boats").idx(b).at("crew")
            pairs += _character_actors(crew_ctx, TEMPLATE_LAYER, boat.crew, DEFAULT_DEPTH)
        return _unique(pairs)
    for k, layer in enumerate(scene.layers):
        depth = (scene.depths[k] if k < len(scene.depths) else None) or DEFAULT_DEPTH
        layer_ctx = ctx.at("layers").idx(k)
        if k in ids and isinstance(layer, ImageLayer):
            layer_ctx.at("id").error("image layers cannot be actors")
        elif k in ids:
            spec = ActorSpec(ids[k], "layer", k, None, layer_rest(layer), depth)
            pairs.append((layer_ctx.at("id"), spec))
        tag = "items" if isinstance(layer, CharactersLayer) else "crew"
        baseline = layer.baseline if isinstance(layer, CharactersLayer) else None
        pairs += _character_actors(layer_ctx.at(tag), k, _crew(layer), depth, baseline)
    return _unique(pairs)


def _unique(pairs: list[tuple[Ctx, ActorSpec]]) -> list[ActorSpec]:
    seen: set[str] = set()
    actors: list[ActorSpec] = []
    for where, actor in pairs:
        if actor.id == CAMERA:
            where.error(f'"{CAMERA}" is reserved for the camera')
        elif actor.id in seen:
            where.error(f'duplicate actor id "{actor.id}"')
        else:
            seen.add(actor.id)
            actors.append(actor)
    return actors


def _expanded_count(layer: object) -> int:
    if isinstance(layer, ImageLayer):
        return 1 if layer.planes is None else len(DEPTH_NAMES)
    return 1


def shift_actors(
    actors: Sequence[ActorSpec], before: LayerScene, after: LayerScene
) -> list[ActorSpec]:
    """Re-index layer actors after ``resolve_images`` expanded image layers into planes."""
    if len(before.layers) == len(after.layers):
        return list(actors)
    offsets: list[int] = []
    total = 0
    for layer in before.layers:
        offsets.append(total)
        total += _expanded_count(layer)
    return [
        a
        if a.layer_index < 0 or a.layer_index >= len(offsets)
        else _moved(a, offsets[a.layer_index])
        for a in actors
    ]


def _moved(actor: ActorSpec, index: int) -> ActorSpec:
    return ActorSpec(actor.id, actor.kind, index, actor.part, actor.rest, actor.depth)


# --------------------------------------------------------------------------------------
# Shots
# --------------------------------------------------------------------------------------


def _extra_actors(
    ctx: Ctx, obj: Mapping[str, Any], scene: LayerScene | TemplateScene
) -> tuple[LayerScene | TemplateScene, list[tuple[Ctx, ActorSpec]]]:
    """``actors``: extra layers that are not part of the scene, each addressable by id."""
    if "actors" not in obj:
        return scene, []
    here = ctx.at("actors")
    pairs = here.items(obj["actors"])
    if pairs and not isinstance(scene, LayerScene):
        here.error("extra actors need a layer scene (not a template)")
        return scene, []
    layers = list(scene.layers) if isinstance(scene, LayerScene) else []
    depths = list(scene.depths) if isinstance(scene, LayerScene) else []
    depths += [None] * (len(layers) - len(depths))
    found: list[tuple[Ctx, ActorSpec]] = []
    for child, raw in pairs:
        item = child.mapping(raw, ACTOR_KEYS)
        wrapped = parse_scene(child, {"layers": [item["layer"]]}) if "layer" in item else None
        if "layer" not in item:
            child.at("layer").missing()
        actor_id = child.str_(item, "id")
        if actor_id and not ACTOR_ID_RE.fullmatch(actor_id):
            child.at("id").error("must match [a-z0-9_]{1,32}")
        if not isinstance(wrapped, LayerScene) or not wrapped.layers:
            continue
        if isinstance(wrapped.layers[0], ImageLayer):
            child.at("layer").error("image layers are not supported inside shots yet")
            continue
        depth = cast(Depth, child.choice(item, "depth", DEPTH_NAMES, default=DEFAULT_DEPTH))
        rest = _actor_rest(child, item, wrapped.layers[0])
        found.append((child.at("id"), ActorSpec(actor_id, "layer", len(layers), None, rest, depth)))
        layers.append(with_rest(wrapped.layers[0], rest))
        depths.append(depth)
    return LayerScene(tuple(layers), tuple(depths)), found


def with_rest(layer: Layer, rest: Transform) -> Layer:
    """``layer`` drawn at ``rest``: its own ``x``, ``y``, ``scale`` and ``flip`` fields (those
    it has) set from the declared rest; an int field keeps an int."""
    values: dict[str, float] = {"x": rest.x, "y": rest.y, "scale": rest.scale, "flip": rest.mirror}
    names = {f.name for f in dataclasses.fields(layer)}
    changes: dict[str, Any] = {}
    for name, value in values.items():
        own = getattr(layer, name, None)
        if name in names and is_number(own) and own != value:
            changes[name] = round(value) if isinstance(own, int) else float(value)
    if not changes:
        return layer
    out: Layer = dataclasses.replace(layer, **changes)
    return out


def _actor_rest(ctx: Ctx, item: Mapping[str, Any], layer: object) -> Transform:
    base = layer_rest(layer)
    lo, hi = POSITION_RANGE
    mirror = ctx.int_(item, "mirror", default=base.mirror, lo=-1, hi=1)
    if mirror == 0:
        ctx.at("mirror").error("must be 1 or -1")
        mirror = base.mirror
    return Transform(
        x=ctx.num(item, "x", default=base.x, lo=lo, hi=hi),
        y=ctx.num(item, "y", default=base.y, lo=lo, hi=hi),
        rotate=ctx.num(item, "rotate", default=0.0, lo=-MAX_ROTATE, hi=MAX_ROTATE),
        scale=ctx.num(item, "scale", default=base.scale, positive=True),
        opacity=ctx.num(item, "opacity", default=1.0, lo=0.0, hi=1.0),
        mirror=mirror,
    )


def _parse_camera(ctx: Ctx, obj: Mapping[str, Any]) -> CameraView:
    if "camera" not in obj:
        return CameraView()
    here = ctx.at("camera")
    raw = here.mapping(obj["camera"], ("zoom", "center"))
    zoom = here.num(raw, "zoom", default=1.0, lo=ZOOM_RANGE[0], hi=ZOOM_RANGE[1])
    center = CAMERA_HOME
    if "center" in raw:
        pairs = here.at("center")
        value = raw["center"]
        ok = isinstance(value, list) and len(value) == 2 and all(is_number(v) for v in value)
        if not ok:
            pairs.error("must be [x, y]")
        else:
            x, y = float(value[0]), float(value[1])
            if not (0 <= x <= CANVAS_WIDTH and 0 <= y <= CANVAS_HEIGHT):
                pairs.error(f"must be within 0–{CANVAS_WIDTH}, 0–{CANVAS_HEIGHT}")
            center = (x, y)
    return CameraView(zoom, center)


def _transition_names(ctx: Ctx, raw: object) -> tuple[Mapping[str, Any], str]:
    if isinstance(raw, str):
        return {}, raw
    obj = ctx.mapping(raw, ("kind", "from", "to", "direction"))
    return obj, ctx.str_(obj, "kind", default="cut")


def _parse_transition(ctx: Ctx, obj: Mapping[str, Any]) -> ShotTransition:
    if "transition" not in obj:
        return ShotTransition()
    here = ctx.at("transition")
    detail, kind = _transition_names(here, obj["transition"])
    if kind not in TRANSITION_KINDS:
        here.error(f"must be one of {', '.join(TRANSITION_KINDS)}")
        return ShotTransition()
    for key in ("from", "to"):
        if key in detail and kind != "match":
            here.at(key).error("only a match transition takes it")
        elif kind == "match" and key not in detail:
            here.at(key).missing()
    if "direction" in detail and kind != "follow":
        here.at("direction").error("only a follow transition takes it")
    if kind == "follow" and "direction" not in detail:
        here.at("direction").missing()
    from_actor = here.str_(detail, "from") if "from" in detail and kind == "match" else None
    to_actor = here.str_(detail, "to") if "to" in detail and kind == "match" else None
    direction = (
        here.choice(detail, "direction", DIRECTIONS)
        if kind == "follow" and "direction" in detail
        else None
    )
    return ShotTransition(
        cast(TransitionKind, kind),
        from_actor,
        to_actor,
        cast("Direction | None", direction or None),
    )


def _parse_shot(ctx: Ctx, shot_id: str, raw: object) -> Shot | None:
    from history_shorts.script_config import parse_particles

    obj = ctx.mapping(raw, SHOT_KEYS)
    if "scene" not in obj:
        ctx.at("scene").missing()
        return None
    scene_ctx = ctx.at("scene")
    cleaned, ids = split_layer_ids(scene_ctx, obj["scene"])
    scene = parse_scene(scene_ctx, cleaned)
    if scene is None:
        return None
    if isinstance(scene, LayerScene):
        for k, layer in enumerate(scene.layers):
            if isinstance(layer, ImageLayer):
                scene_ctx.at("layers").idx(k).error(
                    "image layers are not supported inside shots yet"
                )
    pairs = [(scene_ctx, a) for a in build_actors(scene_ctx, scene, ids)]
    scene, extra = _extra_actors(ctx, obj, scene)
    actors = _unique([*pairs, *extra])
    transition = _parse_transition(ctx, obj)
    names = {a.id for a in actors}
    if transition.kind == "match" and transition.to_actor and transition.to_actor not in names:
        ctx.at("transition").at("to").error(
            f'unknown actor "{transition.to_actor}" in shot "{shot_id}"'
        )
    return Shot(
        id=shot_id,
        scene=scene,
        actors=tuple(actors),
        camera=_parse_camera(ctx, obj),
        transition=transition,
        living=ctx.bool_(obj, "living", default=False),
        particles=parse_particles(ctx, obj),
        auto_sfx=ctx.bool_(obj, "auto_sfx", default=True),
    )


def parse_shots(
    ctx: Ctx, data: Mapping[str, Any], palette: Palette | None = None
) -> dict[str, Shot]:
    """The script's ``shots`` object. ``ctx`` is the script's; ``palette`` is reserved (part
    names are checked later against the artwork library, see ``check_part_actors``)."""
    del palette
    if "shots" not in data:
        return {}
    here = ctx.at("shots")
    raw = data["shots"]
    if not isinstance(raw, dict):
        here.error("must be an object")
        return {}
    shots: dict[str, Shot] = {}
    for shot_id, value in raw.items():
        child = here.at(str(shot_id))
        if not SHOT_ID_RE.fullmatch(str(shot_id)):
            child.error("shot id must match ^[a-z0-9][a-z0-9_-]{0,31}$")
            continue
        shot = _parse_shot(child, str(shot_id), value)
        if shot is not None:
            shots[str(shot_id)] = shot
    return shots


# --------------------------------------------------------------------------------------
# Moves
# --------------------------------------------------------------------------------------


def _parse_to(ctx: Ctx, raw: Mapping[str, Any]) -> tuple[dict[str, float], dict[str, float]]:
    """``to`` (transform targets) and the ``param`` map found in ``to`` or beside it."""
    here = ctx.at("to")
    obj = here.mapping(raw.get("to", {}), (*TRANSFORM_PROPS, "param")) if "to" in raw else {}
    lo, hi = POSITION_RANGE
    ranges: dict[str, dict[str, Any]] = {
        "x": {"lo": lo, "hi": hi},
        "y": {"lo": lo, "hi": hi},
        "rotate": {"lo": -MAX_ROTATE, "hi": MAX_ROTATE},
        "scale": {"positive": True},
        "opacity": {"lo": 0.0, "hi": 1.0},
    }
    to: dict[str, float] = {}
    for name in TRANSFORM_PROPS:
        if name in obj and name == "mirror":
            to[name] = float(here.int_(obj, name, lo=-1, hi=1) or _bad_mirror(here))
        elif name in obj:
            to[name] = here.num(obj, name, **ranges[name])
    param: dict[str, float] = {}
    for where, source in (
        (here.at("param"), obj.get("param")),
        (ctx.at("param"), raw.get("param")),
    ):
        if source is None:
            continue
        for name, value in where.mapping(source).items():
            if not is_number(value):
                where.at(str(name)).error("must be a number")
            elif str(name) in param:
                where.at(str(name)).error("given twice (in 'to' and beside it)")
            else:
                param[str(name)] = float(value)
    return to, param


def _bad_mirror(ctx: Ctx) -> int:
    ctx.at("mirror").error("must be 1 or -1")
    return 1


def _walk_to(ctx: Ctx, raw: Mapping[str, Any]) -> tuple[float, float] | None:
    here = ctx.at("walk_to")
    value = raw["walk_to"]
    if not (isinstance(value, list) and len(value) == 2 and all(is_number(v) for v in value)):
        here.error("must be [x, y]")
        return None
    return float(value[0]), float(value[1])


def _parse_move(ctx: Ctx, raw: object) -> Move | None:
    from history_shorts.script_config import ACTION_NAMES
    from history_shorts.shots.easing import EASE_NAMES

    if not isinstance(raw, dict):
        ctx.error("must be an object")
        return None
    obj = ctx.mapping(raw, MOVE_KEYS)
    errors = len(ctx.issues.errors)
    actor = ctx.str_(obj, "actor")
    at = ctx.num(obj, "at", default=0.0, lo=0.0, hi=MAX_SECONDS)
    dur = ctx.num(obj, "for", default=0.0, lo=0.0, hi=MAX_SECONDS)
    ease = ctx.choice(obj, "ease", EASE_NAMES, default=DEFAULT_EASE)
    path = ctx.choice(obj, "path", PATH_KINDS, default="line")
    bend = ctx.num(obj, "bend", default=0.0, lo=-1.0, hi=1.0)
    if bend and path != "arc" and "bend" in obj:
        ctx.at("bend").warning("only an arc path bends (ignored)")
    to, param = _parse_to(ctx, obj)
    if ("to" in obj or "param" in obj) and not (to or param):
        ctx.at("to" if "to" in obj else "param").error("must set at least one property")
    kinds: list[str] = [k for k in ("action", "walk_to", "follow") if k in obj]
    if to or param or "to" in obj or "param" in obj:
        kinds.append("to")
    if len(kinds) != 1:
        ctx.error(
            "give exactly one of to, action, walk_to or follow"
            + (f" (got {', '.join(kinds)})" if kinds else "")
        )
    action = ctx.choice(obj, "action", ACTION_NAMES) if "action" in obj else None
    walk_to = _walk_to(ctx, obj) if "walk_to" in obj else None
    if walk_to is not None and dur <= 0:
        ctx.at("for").error("must be > 0 for walk_to")
    follow = ctx.str_(obj, "follow") if "follow" in obj else None
    if follow is not None and actor != CAMERA:
        ctx.at("follow").error("only the camera can follow an actor")
    if len(ctx.issues.errors) > errors:
        return None
    return Move(
        actor, at, dur, cast("Any", ease), MappingProxyType(to), MappingProxyType(param),
        cast(PathKind, path), bend, action or None, walk_to, follow or None,
    )  # fmt: skip


def parse_moves(ctx: Ctx, obj: Mapping[str, Any]) -> tuple[Move, ...]:
    """``moves`` of a raw slide (``ctx`` is the slide's path); times are slide-relative."""
    if "moves" not in obj:
        return ()
    here = ctx.at("moves")
    pairs = here.items(obj["moves"])
    if len(pairs) > MAX_MOVES:
        here.error(f"must contain at most {MAX_MOVES} moves")
    parsed = (_parse_move(child, raw) for child, raw in pairs)
    return tuple(m for m in parsed if m is not None)


# --------------------------------------------------------------------------------------
# Checks against slides
# --------------------------------------------------------------------------------------


def with_part_actors(shots: Mapping[str, Shot], slides: Sequence[Any]) -> dict[str, Shot]:
    """``shots`` with an ``ActorSpec(kind="part")`` for every ``layer.part`` a move names."""
    out = dict(shots)
    for slide in slides:
        shot = out.get(slide.shot)
        if shot is None:
            continue
        have = {a.id: a for a in shot.actors}
        extra: list[ActorSpec] = []
        for move in slide.moves:
            layer_id, _, part = move.actor.partition(".")
            owner = have.get(layer_id)
            if (
                part
                and owner is not None
                and owner.kind == "layer"
                and _is_artwork(shot, owner)
                and move.actor not in have
            ):
                spec = ActorSpec(
                    move.actor, "part", owner.layer_index, part, Transform(0.0, 0.0), owner.depth
                )
                have[move.actor] = spec
                extra.append(spec)
        if extra:
            out[slide.shot] = Shot(
                shot.id, shot.scene, (*shot.actors, *extra), shot.camera, shot.transition,
                shot.living, shot.particles, shot.auto_sfx,
            )  # fmt: skip
    return out


def _move_properties(move: Move) -> set[str]:
    props = set(move.to) | {f"param.{name}" for name in move.param}
    if move.walk_to is not None or move.follow is not None:
        props |= {"x", "y"}
    if move.action is not None:
        props.add("action")
    return props


def _check_overlaps(issues: Issues, file: str, where: str, moves: Sequence[Move]) -> None:
    for j, later in enumerate(moves):
        for earlier in moves[:j]:
            if earlier.actor != later.actor:
                continue
            shared = _move_properties(earlier) & _move_properties(later)
            if shared and earlier.at < later.at + later.dur and later.at < earlier.at + earlier.dur:
                issues.error(
                    file,
                    f"{where}.moves[{j}]",
                    f'moves of "{later.actor}" overlap on {", ".join(sorted(shared))}: '
                    f"at {earlier.at:g} (for {earlier.dur:g}) and "
                    f"at {later.at:g} (for {later.dur:g})",
                )


def _check_actor(issues: Issues, file: str, where: str, move: Move, shot: Shot) -> None:
    actors = {a.id: a for a in shot.actors}
    here = f"{where}.actor"
    if move.actor == CAMERA:
        if move.action or move.walk_to:
            issues.error(file, here, "the camera has no action or walk_to")
    elif move.actor not in actors:
        layer_id, _, part = move.actor.partition(".")
        owner = actors.get(layer_id)
        if not part:
            issues.error(file, here, f'unknown actor "{move.actor}" in shot "{shot.id}"')
        elif owner is None or owner.kind != "layer" or not _is_artwork(shot, owner):
            issues.error(file, here, f'"{layer_id}" is not an artwork layer of shot "{shot.id}"')
    elif (move.action or move.walk_to) and actors[move.actor].kind != "character":
        issues.error(file, here, f'"{move.actor}" is not a character')
    if move.follow and move.follow not in actors:
        issues.error(file, f"{where}.follow", f'unknown actor "{move.follow}" in shot "{shot.id}"')


def _is_artwork(shot: Shot, actor: ActorSpec) -> bool:
    scene = shot.scene
    return isinstance(scene, LayerScene) and isinstance(
        scene.layers[actor.layer_index], ArtworkLayer
    )


def check_shot_slides(script: Script) -> list[Issue]:
    """Slide-to-shot rules of a 2.6 script: shot names, grouping, actors, overlapping moves."""
    issues = Issues()
    file = script.path.name
    order: list[str] = []
    first: dict[str, int] = {}
    current = ""
    for index, slide in enumerate(script.slides):
        shot = script.shots.get(slide.shot)
        if shot is None:
            issues.error(file, f"slides[{index}].shot", f'unknown shot "{slide.shot}"')
            continue
        if slide.shot != current:
            if slide.shot in first:
                issues.error(
                    file,
                    f"slides[{index}].shot",
                    f'shot "{slide.shot}" appears again after another shot '
                    f"(first on slide {first[slide.shot]})",
                )
            else:
                order.append(slide.shot)
            first.setdefault(slide.shot, index)
            current = slide.shot
        for j, move in enumerate(slide.moves):
            _check_actor(issues, file, f"slides[{index}].moves[{j}]", move, shot)
        _check_overlaps(issues, file, f"slides[{index}]", slide.moves)
    _check_transitions(issues, file, script, order)
    issues.items.extend(check_param_fields(script))
    for shot_id in script.shots:
        if shot_id not in first and not shot_id.startswith(PLAIN_PREFIX):
            issues.warning(file, f"shots.{shot_id}", "no slide uses this shot")
    return issues.items


def _is_numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_param_fields(script: Script) -> list[Issue]:
    """A move's ``param`` names numeric fields of a layer actor's dataclass; anything else
    (an unknown or non-numeric field, a param on a part or character) is an error."""
    issues = Issues()
    file = script.path.name
    for index, slide in enumerate(script.slides):
        shot = script.shots.get(slide.shot)
        if shot is None:
            continue
        actors = {a.id: a for a in shot.actors}
        for j, move in enumerate(slide.moves):
            actor = actors.get(move.actor)
            if not move.param or actor is None:
                continue  # an unknown actor is reported by ``_check_actor``
            where = f"slides[{index}].moves[{j}].param"
            if actor.kind != "layer" or not isinstance(shot.scene, LayerScene):
                issues.error(file, where, f'actor "{actor.id}" is not a layer: it takes no param')
                continue
            layer = shot.scene.layers[actor.layer_index]
            fields = {f.name for f in dataclasses.fields(layer)}
            for name in move.param:
                if name in TRANSFORM_PROPS:
                    issues.error(
                        file,
                        f"{where}.{name}",
                        f'actor "{actor.id}": "{name}" is a transform property; move it with '
                        f'"to", not "param"',
                    )
                elif name not in fields or not _is_numeric(getattr(layer, name)):
                    issues.error(
                        file,
                        f"{where}.{name}",
                        f'actor "{actor.id}": {type(layer).__name__} has no numeric field "{name}"',
                    )
    return issues.items


def _check_transitions(issues: Issues, file: str, script: Script, order: Sequence[str]) -> None:
    for position, shot_id in enumerate(order):
        transition = script.shots[shot_id].transition
        where = f"shots.{shot_id}.transition"
        if position == 0:
            if transition.kind in ("match", "follow"):
                issues.warning(file, where, "the first shot has no previous shot (ignored)")
            continue
        previous = {a.id for a in script.shots[order[position - 1]].actors}
        if (
            transition.kind == "match"
            and transition.from_actor is not None  # a missing "from" is reported at parse
            and transition.from_actor not in previous
        ):
            issues.error(
                file,
                f"{where}.from",
                f'unknown actor "{transition.from_actor}" in the previous shot '
                f'"{order[position - 1]}"',
            )


def check_part_actors(
    script: Script, library: ArtworkLibrary | ArtworkLookup, palette: Palette
) -> list[Issue]:
    """Each ``layer.part`` actor names a part of that layer's artwork file."""
    issues = Issues()
    file = script.path.name
    for shot in script.shots.values():
        if not isinstance(shot.scene, LayerScene):
            continue
        for actor in shot.actors:
            if actor.kind != "part" or actor.part is None:
                continue
            layer = shot.scene.layers[actor.layer_index]
            if not isinstance(layer, ArtworkLayer):
                continue
            try:
                art = library.get(layer.name, palette)
            except (ValidationFailed, FileNotFoundError):
                continue  # the artwork check reports a missing or broken file
            if all(p.id != actor.part for p in art.parts):
                _report_part(issues, file, script, shot, actor, layer.name)
    return issues.items


def _report_part(
    issues: Issues, file: str, script: Script, shot: Shot, actor: ActorSpec, name: str
) -> None:
    message = f'artwork "{name}" has no part "{actor.part}"'
    for index, slide in enumerate(script.slides):
        if slide.shot != shot.id:
            continue
        for j, move in enumerate(slide.moves):
            if move.actor == actor.id:
                issues.error(file, f"slides[{index}].moves[{j}].actor", message)


__all__ = [
    "build_actors", "check_param_fields", "check_part_actors", "check_shot_slides",
    "parse_moves", "parse_shots", "plain_shot_id", "shift_actors", "split_layer_ids",
    "with_part_actors",
]  # fmt: skip
