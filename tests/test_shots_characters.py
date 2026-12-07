"""M14 Task 10: character actors in shots: actions, walk, pose caches, FR-48 and AC-07."""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from history_shorts.characters.kits import kit_for
from history_shorts.characters.kits.ancient_female import HAND_CENTER, shaft_segment
from history_shorts.characters.pose import Pose
from history_shorts.characters.timeline import timeline
from history_shorts.config import load_script
from history_shorts.scene.templates import expand
from history_shorts.script_config import SlideAction
from history_shorts.shots.bake import bake_shot
from history_shorts.shots.characters import character_issues, idle_for, person_for, pose_frames
from history_shorts.shots.composite import ShotFrames
from history_shorts.shots.timeline import ShotSpan, build_timeline

ScriptFactory = Callable[..., Path]
FPS = 10
DURATIONS = [2.0, 1.0]


def _people(prop: str = "spear", **item: Any) -> dict[str, Any]:
    spec = {"role": "general", "x": 300, "height": 300, "id": "gen", "prop": prop, **item}
    return {"type": "characters", "baseline": 1100, "items": [spec]}


def _load(
    tmp_script: ScriptFactory,
    moves: list[dict[str, Any]],
    layers: list[dict[str, Any]] | None = None,
    scene: dict[str, Any] | None = None,
    **shot: Any,
) -> Any:
    shots = {"s": {"scene": scene or {"layers": layers or [_people()]}, **shot}}
    slides = [{"title": "Mở đầu", "shot": "s", "moves": moves}, {"title": "Sau", "shot": "s"}]
    script, _ = load_script(
        tmp_script(slides=slides, extra={"schema_version": "2.6", "shots": shots})
    )
    return script


def _span(script: Any, theme: Any) -> ShotSpan:
    spans, issues = build_timeline(script, DURATIONS, theme.animation, FPS)
    assert not [i for i in issues if i.severity == "error"]
    return spans[0]


def _person(script: Any, theme: Any, span: ShotSpan) -> Any:
    layers = expand(span.shot.scene, theme).layers
    actor = next(a for a in span.shot.actors if a.id == "gen")
    person = person_for(layers, actor, theme.palette)
    assert person is not None
    return person


def test_action_in_shot_matches_m10_pose(tmp_script: ScriptFactory, theme: Any) -> None:
    script = _load(tmp_script, [{"actor": "gen", "action": "bow", "at": 0.2}])
    span = _span(script, theme)
    person = _person(script, theme, span)
    poses = pose_frames(span, person, theme, FPS)
    assert poses is not None and len(poses) == round(sum(DURATIONS) * FPS) + 1
    m10 = timeline(
        "standing", person.style.prop, [SlideAction("gen", "bow", 0.2)], None, theme.living
    )
    for i, pose in enumerate(poses):
        assert pose == m10(i / FPS), i
    assert len(set(poses)) > 5  # the bow moves
    assert poses[0] == poses[-1] == Pose()


def test_no_pose_frames_without_action_or_life(tmp_script: ScriptFactory, theme: Any) -> None:
    script = _load(tmp_script, [{"actor": "gen", "walk_to": [500, 1100], "at": 0.2, "for": 1}])
    span = _span(script, theme)
    assert pose_frames(span, _person(script, theme, span), theme, FPS) is None


def _hand_to_shaft(pose: Pose, style: Any, prop: str) -> float:
    joints = kit_for(style).rig.joints(style, pose)  # type: ignore[union-attr]
    hand = joints["hand"].apply(HAND_CENTER)
    segment = shaft_segment(prop)
    assert segment is not None
    (x0, y0), (x1, y1) = (joints["prop"].apply(p) for p in segment)
    dist = abs((y1 - y0) * hand[0] - (x1 - x0) * hand[1] + x1 * y0 - y1 * x0)
    return dist / math.hypot(x1 - x0, y1 - y0)


@pytest.mark.parametrize(("prop", "action"), [("spear", "rally"), ("flag", "raise_flag")])
def test_hand_on_shaft_every_walk_frame(
    tmp_script: ScriptFactory, theme: Any, prop: str, action: str
) -> None:  # AC-07
    moves = [
        {"actor": "gen", "walk_to": [600, 1100], "at": 0.0, "for": 1.0},
        {"actor": "gen", "action": action, "at": 1.0},
        {"actor": "gen", "action": "bow", "at": 0.1, "for": 0.8},
    ]
    script = _load(tmp_script, moves, [_people(prop)], living=True)
    span = _span(script, theme)
    person = _person(script, theme, span)
    idle = idle_for(person, theme.seed, 0)
    assert idle is not None
    poses = pose_frames(span, person, theme, FPS, idle=idle)
    assert poses is not None and len(set(poses)) > 10  # idle, walk and actions all move
    for pose in poses:
        style = dataclasses.replace(person.style, pose=pose)
        assert _hand_to_shaft(pose, style, prop) <= 0.5


def test_walk_union_box_overlap_with_text_is_error(tmp_script: ScriptFactory, theme: Any) -> None:
    into_title = [{"actor": "gen", "walk_to": [540, 1450], "at": 0.2, "for": 1.0}]
    script = _load(tmp_script, into_title)
    spans, _ = build_timeline(script, DURATIONS, theme.animation, FPS)
    found = character_issues(spans, script, theme)
    assert found and all(i.severity == "error" for i in found)
    assert any('"gen"' in i.message and "title" in i.message for i in found)
    assert found[0].path.startswith("slides[0].moves[0]")
    fine = _load(tmp_script, [{"actor": "gen", "walk_to": [500, 1100], "at": 0.2, "for": 1.0}])
    spans, _ = build_timeline(fine, DURATIONS, theme.animation, FPS)
    assert character_issues(spans, fine, theme) == []


def test_walk_onto_another_head_is_error(tmp_script: ScriptFactory, theme: Any) -> None:
    people = _people()
    people["items"].append({"role": "general", "x": 800, "height": 300, "id": "other"})
    moves = [{"actor": "gen", "walk_to": [780, 1100], "at": 0.2, "for": 1.0}]
    script = _load(tmp_script, moves, [people])
    spans, _ = build_timeline(script, DURATIONS, theme.animation, FPS)
    found = character_issues(spans, script, theme)
    assert any('"gen"' in i.message and "head" in i.message for i in found)


def test_formation_actor_that_moves_is_error(tmp_script: ScriptFactory, theme: Any) -> None:
    scene = {
        "template": "group",
        "characters": [
            {"role": "leader", "id": "lead"},
            {"role": "general"},
        ],
    }
    moves = [{"actor": "lead", "action": "bow", "at": 0.2}]
    script = _load(tmp_script, moves, scene=scene)
    spans, _ = build_timeline(script, DURATIONS, theme.animation, FPS)
    found = character_issues(spans, script, theme)
    assert len(found) == 1 and found[0].severity == "error"
    assert '"lead"' in found[0].message and "formation" in found[0].message


def test_bake_caches_one_drawing_per_pose(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    script = _load(tmp_script, [{"actor": "gen", "action": "bow", "at": 0.2}])
    span = _span(script, theme)
    baked = bake_shot(span, script, theme, tmp_path / "bake", FPS)
    cache = baked.poses["gen"]
    poses = pose_frames(span, _person(script, theme, span), theme, FPS)
    assert poses is not None
    assert len(cache.paths) == len(set(poses)) < len(poses)
    assert len(cache.frames) == len(poses) and cache.fps == FPS
    first = np.load(cache.paths[0], allow_pickle=False)
    assert first.dtype == np.uint8 and first.shape == (*cache.size, 4)
    frames = ShotFrames(baked, span, theme)
    rest, bowed = frames.picture(0.0), frames.picture(0.2 + 0.7)

    def pixels(surface: Any) -> Any:
        surface.flush()
        data = np.frombuffer(surface.get_data(), dtype=np.uint8)
        return data.reshape(surface.get_height(), surface.get_stride() // 4, 4).astype(int)

    assert np.abs(pixels(rest) - pixels(bowed)).max() > 50  # the figure bends over


def test_walk_moves_and_bobs_sprite(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    moves = [{"actor": "gen", "walk_to": [600, 1100], "at": 0.0, "for": 1.8}]
    script = _load(tmp_script, moves)
    span = _span(script, theme)
    baked = bake_shot(span, script, theme, tmp_path / "bake", FPS)
    assert "gen" not in baked.poses and baked.sprites["gen"].height == pytest.approx(300)
    frames = ShotFrames(baked, span, theme)
    actor = frames.actors["gen"]
    sprite = baked.sprites["gen"]
    at_rest, _ = frames._actor_matrix(actor, sprite, 0.0)  # noqa: SLF001
    bobbing, _ = frames._actor_matrix(actor, sprite, 0.225)  # noqa: SLF001 (first step peak)
    ax, ay = sprite.anchor
    x0, y0 = at_rest.transform_point(ax, ay)
    x1, y1 = bobbing.transform_point(ax, ay)
    assert x1 > x0  # walking right
    progress = (x1 - x0) / 300
    from history_shorts.characters.walk import walk_offset

    assert progress == pytest.approx(walk_offset(0.125, 1.0, theme.animation)[0], abs=1e-6)
    assert y1 - y0 == pytest.approx(-theme.animation.walk_bob * 300, abs=1e-6)


def test_timeline_issues_include_character_errors(tmp_script: ScriptFactory, theme: Any) -> None:
    from history_shorts.shots.encode import timeline_issues

    moves = [{"actor": "gen", "walk_to": [540, 1450], "at": 0.2, "for": 1.0}]
    script = _load(tmp_script, moves)
    _, found = timeline_issues(script, theme, DURATIONS)
    assert any('"gen"' in i.message and i.severity == "error" for i in found)


def test_turn_midpoint_frame_draws(tmp_script: ScriptFactory, theme: Any, tmp_path: Path) -> None:
    script = _load(tmp_script, [{"actor": "gen", "to": {"mirror": -1}, "at": 0.0, "for": 1.0}])
    span = _span(script, theme)
    frames = ShotFrames(bake_shot(span, script, theme, tmp_path / "bake", FPS), span, theme)
    for t in (0.25, 0.5, 0.75):  # zero width at 0.5: nothing to draw, but no crash
        assert len(frames.frame(t)) == 1080 * 1920 * 3


@pytest.mark.parametrize(
    ("prop", "action", "words"),
    [("spear", "raise_flag", "holding a flag"), ("spear", "stand_up", "kneeling or seated")],
)
def test_shot_actions_follow_m10_rules(
    tmp_script: ScriptFactory, theme: Any, prop: str, action: str, words: str
) -> None:
    moves = [
        {"actor": "gen", "walk_to": [400, 1100], "at": 0.0, "for": 0.2},
        {"actor": "gen", "action": action, "at": 0.3},
    ]
    script = _load(tmp_script, moves, [_people(prop)])
    spans, _ = build_timeline(script, DURATIONS, theme.animation, FPS)
    found = [i for i in character_issues(spans, script, theme) if words in i.message]
    assert len(found) == 1 and found[0].severity == "error"
    assert '"gen"' in found[0].message
    assert found[0].path == "slides[0].moves[1].action"


def test_shot_actions_valid_sequence_passes(tmp_script: ScriptFactory, theme: Any) -> None:
    moves = [
        {"actor": "gen", "action": "kneel", "at": 0.0},
        {"actor": "gen", "action": "stand_up", "at": 1.3},
    ]
    script = _load(tmp_script, moves, [_people("flag")])
    spans, _ = build_timeline(script, DURATIONS, theme.animation, FPS)
    assert character_issues(spans, script, theme) == []


def _alpha_box(rgba: Any) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(rgba[..., 3] > 0)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def test_pose_cache_placed_like_sprite(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    # extra ``actors`` layers make no character actors: a character's declared rest is its
    # own x and baseline, here apart from the layer's baseline (1100)
    band = _people(baseline=1150)
    band["items"].append({"role": "general", "x": 800, "height": 300})
    script = _load(tmp_script, [{"actor": "gen", "action": "bow", "at": 0.5}], [band])
    span = _span(script, theme)
    baked = bake_shot(span, script, theme, tmp_path / "bake", FPS)
    sprite, cache = baked.sprites["gen"], baked.poses["gen"]
    canvas = (cache.origin[0] + cache.anchor[0], cache.origin[1] + cache.anchor[1])
    assert canvas == pytest.approx((300, 1150))
    assert canvas == pytest.approx(
        (sprite.origin[0] + sprite.anchor[0], sprite.origin[1] + sprite.anchor[1])
    )
    still = np.load(sprite.path, allow_pickle=False)
    rest = np.load(cache.paths[cache.frames[0]], allow_pickle=False)
    sx0, sy0, sx1, sy1 = _alpha_box(still)
    px0, py0, px1, py1 = _alpha_box(rest)
    so, po = sprite.origin, cache.origin
    for a, b in (
        (sx0 + so[0], px0 + po[0]),
        (sy1 + so[1], py1 + po[1]),
        (sx1 + so[0], px1 + po[0]),
    ):
        assert abs(a - b) <= 2  # the jointed rest pose lands where the still figure does


def test_pose_drawings_hold_only_the_actor(
    tmp_script: ScriptFactory, theme: Any, tmp_path: Path
) -> None:
    people = _people()
    people["items"].append({"role": "general", "x": 800, "height": 300})
    script = _load(tmp_script, [{"actor": "gen", "action": "bow", "at": 0.2}], [people])
    span = _span(script, theme)
    baked = bake_shot(span, script, theme, tmp_path / "bake", FPS)
    cache = baked.poses["gen"]
    for path in cache.paths:
        x0, _, x1, _ = _alpha_box(np.load(path, allow_pickle=False))
        assert cache.origin[0] + x1 < 700  # the other general (x 800) is never in a pose
    assert any(0 in plane.layer_indices for plane in baked.background)  # it stays behind


def test_rotation_widens_union_box(tmp_script: ScriptFactory, theme: Any) -> None:
    from history_shorts.shots.characters import shot_boxes

    still = _load(tmp_script, [{"actor": "gen", "to": {"x": 320}, "at": 0.2, "for": 1.0}])
    tilted = _load(
        tmp_script, [{"actor": "gen", "to": {"x": 320, "rotate": 30}, "at": 0.2, "for": 1.0}]
    )
    boxes = []
    for script in (still, tilted):
        span = _span(script, theme)
        boxes.append(shot_boxes(span, _person(script, theme, span), theme))
    assert boxes[1].head.x1 > boxes[0].head.x1 + 30  # the head swings out when tilted
