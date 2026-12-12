"""M14 (schema 2.6): shots, actor ids and moves parse and validate."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from history_shorts.config import load_script
from history_shorts.errors import ValidationFailed
from history_shorts.shots.model import Move, Shot

ScriptFactory = Callable[..., Path]

ART = {"type": "artwork", "name": "turtle", "x": 540, "y": 900, "id": "turtle"}
CREW = {"type": "characters", "items": [{"role": "general", "x": 300, "height": 400, "id": "gen"}]}


def _shot(**extra: Any) -> dict[str, Any]:
    return {"scene": {"layers": [dict(ART), dict(CREW)]}, **extra}


def _load(tmp_script: ScriptFactory, slides: list[dict[str, Any]], shots: Any = None) -> Any:
    extra: dict[str, Any] = {"schema_version": "2.6"}
    if shots is not None:
        extra["shots"] = shots
    return load_script(tmp_script(slides=slides, extra=extra))


def _errors(tmp_script: ScriptFactory, slides: list[dict[str, Any]], shots: Any = None) -> str:
    with pytest.raises(ValidationFailed) as info:
        _load(tmp_script, slides, shots)
    return "\n".join(str(i) for i in info.value.issues.errors)


def test_shot_groups_consecutive_slides(tmp_script: ScriptFactory) -> None:
    slides = [
        {"title": "A", "shot": "dig"},
        {"title": "B", "shot": "dig"},
        {"title": "C", "shot": "next"},
    ]
    script, _ = _load(tmp_script, slides, {"dig": _shot(), "next": _shot()})
    assert [s.shot for s in script.slides] == ["dig", "dig", "next"]
    assert isinstance(script.shots["dig"], Shot)
    assert {a.id for a in script.shots["dig"].actors} == {"turtle", "gen"}
    assert all(s.scene is None for s in script.slides)


def test_shot_id_reused_after_other_shot_is_error(tmp_script: ScriptFactory) -> None:
    slides = [
        {"title": "A", "shot": "dig"},
        {"title": "B", "shot": "next"},
        {"title": "C", "shot": "dig"},
    ]
    text = _errors(tmp_script, slides, {"dig": _shot(), "next": _shot()})
    assert "slides[2].shot" in text and "dig" in text


def test_slide_in_shot_rejects_scene_living_motion_transition(tmp_script: ScriptFactory) -> None:
    slide = {
        "title": "A",
        "shot": "dig",
        "scene": {"template": "group"},
        "living": True,
        "motion": "zoom_in",
        "transition": "fade",
    }
    text = _errors(tmp_script, [slide], {"dig": _shot()})
    for key in ("scene", "living", "motion", "transition"):
        assert f"slides[0].{key}" in text


def test_plain_slide_is_its_own_shot(tmp_script: ScriptFactory) -> None:
    slide = {
        "id": "intro",
        "title": "A",
        "scene": {"layers": [dict(ART)]},
        "living": True,
        "transition": "dissolve",
    }
    script, _ = _load(
        tmp_script, [{"id": "first", "title": "F", "scene": {"layers": [dict(ART)]}}, slide]
    )
    assert script.slides[1].shot == "_intro"
    shot = script.shots["_intro"]
    assert shot.living and shot.transition.kind == "dissolve"
    assert [a.id for a in shot.actors] == ["turtle"]
    assert script.shots["_first"].transition.kind == "cut"


def test_plain_slide_legacy_transition_becomes_dissolve(tmp_script: ScriptFactory) -> None:
    slides = [
        {"title": "A", "scene": {"layers": [dict(ART)]}},
        {"title": "B", "scene": {"layers": [dict(ART)]}, "transition": "slideleft"},
    ]
    script, warnings = _load(tmp_script, slides)
    assert script.shots["_s02"].transition.kind == "dissolve"
    assert any("transition" in w.path and "dissolve" in w.message for w in warnings)


def test_unknown_actor_in_move_is_error(tmp_script: ScriptFactory) -> None:
    slides = [{"title": "A", "shot": "dig", "moves": [{"actor": "ghost", "to": {"x": 1}}]}]
    text = _errors(tmp_script, slides, {"dig": _shot()})
    assert "slides[0].moves[0].actor" in text and "ghost" in text


def test_part_actor_needs_artwork_layer(tmp_script: ScriptFactory) -> None:
    ok = [{"title": "A", "shot": "dig", "moves": [{"actor": "turtle.p3", "to": {"x": 1}}]}]
    script, _ = _load(tmp_script, ok, {"dig": _shot()})
    parts = [a for a in script.shots["dig"].actors if a.kind == "part"]
    assert [(a.id, a.part) for a in parts] == [("turtle.p3", "p3")]
    bad = [{"title": "A", "shot": "dig", "moves": [{"actor": "gen.p3", "to": {"x": 1}}]}]
    assert "slides[0].moves[0].actor" in _errors(tmp_script, bad, {"dig": _shot()})


def test_part_actor_must_exist_in_artwork(tmp_script: ScriptFactory, theme: Any) -> None:
    from history_shorts.checks import check_all

    def issues(part: str) -> list[Any]:
        slides = [
            {"title": "A", "shot": "dig", "moves": [{"actor": f"turtle.{part}", "to": {"x": 1}}]}
        ]
        script, _ = _load(tmp_script, slides, {"dig": _shot()})
        return [i for i in check_all(script, theme) if i.severity == "error" and "moves" in i.path]

    assert issues("p3") == []
    found = issues("nope")
    assert len(found) == 1 and "nope" in found[0].message and "turtle" in found[0].message


def test_overlapping_moves_same_actor_property_is_error(tmp_script: ScriptFactory) -> None:
    def moves(second: dict[str, Any]) -> list[dict[str, Any]]:
        first = {"actor": "gen", "at": 0.5, "for": 1.0, "to": {"x": 100}}
        return [{"title": "A", "shot": "dig", "moves": [first, second]}]

    clash = {"actor": "gen", "at": 1.0, "for": 1.0, "to": {"x": 200, "y": 5}}
    text = _errors(tmp_script, moves(clash), {"dig": _shot()})
    assert "gen" in text and "0.5" in text and "1" in text and "x" in text
    other_property = {"actor": "gen", "at": 1.0, "for": 1.0, "to": {"y": 5}}
    _load(tmp_script, moves(other_property), {"dig": _shot()})
    after = {"actor": "gen", "at": 1.5, "for": 1.0, "to": {"x": 200}}
    _load(tmp_script, moves(after), {"dig": _shot()})


def test_moves_require_schema_2_6(tmp_script: ScriptFactory) -> None:
    slide = {"title": "A", "moves": [{"actor": "camera", "to": {"scale": 1.2}}], "shot": "x"}
    path = tmp_script(slides=[slide], extra={"schema_version": "2.5", "shots": {}})
    with pytest.raises(ValidationFailed) as info:
        load_script(path)
    text = "\n".join(str(i) for i in info.value.issues.errors)
    for key in ("moves", "shot", "shots"):
        assert key in text
    assert "2.6" in text


def test_match_needs_from_and_to(tmp_script: ScriptFactory) -> None:
    slides = [{"title": "A", "shot": "a"}, {"title": "B", "shot": "b"}]
    shots = {"a": _shot(), "b": _shot(transition={"kind": "match", "from": "turtle"})}
    text = _errors(tmp_script, slides, shots)
    assert "shots.b.transition" in text and "to" in text
    shots["b"] = _shot(transition={"kind": "match", "from": "turtle", "to": "gen"})
    script, _ = _load(tmp_script, slides, shots)
    t = script.shots["b"].transition
    assert (t.kind, t.from_actor, t.to_actor) == ("match", "turtle", "gen")
    shots["b"] = _shot(transition={"kind": "match", "from": "ghost", "to": "gen"})
    assert "ghost" in _errors(tmp_script, slides, shots)
    shots["b"] = _shot(transition={"kind": "match", "to": "gen"})
    text = _errors(tmp_script, slides, shots)
    assert "shots.b.transition.from" in text and "None" not in text


@pytest.mark.parametrize("raw", ["follow", {"kind": "follow"}])
def test_follow_needs_a_direction(tmp_script: ScriptFactory, raw: object) -> None:
    slides = [{"title": "A", "shot": "a"}, {"title": "B", "shot": "b"}]
    shots = {"a": _shot(), "b": _shot(transition=raw)}
    text = _errors(tmp_script, slides, shots)
    assert "shots.b.transition.direction" in text and "None" not in text


def test_move_fields(tmp_script: ScriptFactory) -> None:
    move = {
        "actor": "river",
        "at": 0.3,
        "for": 1.2,
        "ease": "back",
        "to": {"x": 600, "scale": 1.1, "param": {"height": 200}},
        "path": "arc",
        "bend": 0.2,
    }
    slides = [{"title": "A", "shot": "dig", "moves": [move]}]
    river = {"type": "river", "y": 900, "id": "river"}
    script, _ = _load(tmp_script, slides, {"dig": {"scene": {"layers": [river]}}})
    (got,) = script.slides[0].moves
    assert isinstance(got, Move)
    assert (got.actor, got.at, got.dur, got.ease, got.path, got.bend) == (
        "river", 0.3, 1.2, "back", "arc", 0.2,
    )  # fmt: skip
    assert dict(got.to) == {"x": 600.0, "scale": 1.1} and dict(got.param) == {"height": 200}


@pytest.mark.parametrize(
    ("move", "where"),
    [
        ({"actor": "gen", "at": -1, "to": {"x": 1}}, "moves[0].at"),
        ({"actor": "gen", "for": -1, "to": {"x": 1}}, "moves[0].for"),
        ({"actor": "gen", "ease": "bouncy", "to": {"x": 1}}, "moves[0].ease"),
        ({"actor": "gen"}, "moves[0]"),
        ({"actor": "gen", "action": "bow", "to": {"x": 1}}, "moves[0]"),
        ({"actor": "gen", "action": "dance"}, "moves[0].action"),
        ({"actor": "turtle", "action": "bow"}, "moves[0].actor"),
        ({"actor": "gen", "follow": "turtle"}, "moves[0].follow"),
        ({"actor": "gen", "walk_to": [1, 2]}, "moves[0].for"),
        ({"actor": "gen", "to": {"opacity": 2}}, "moves[0].to.opacity"),
        ({"actor": "gen", "to": {"color": 1}}, "moves[0].to"),
    ],
)
def test_bad_moves(tmp_script: ScriptFactory, move: dict[str, Any], where: str) -> None:
    slides = [{"title": "A", "shot": "dig", "moves": [move]}]
    assert f"slides[0].{where}" in _errors(tmp_script, slides, {"dig": _shot()})


def test_camera_follow_and_character_moves(tmp_script: ScriptFactory) -> None:
    moves = [
        {"actor": "camera", "follow": "gen", "at": 0, "for": 2},
        {"actor": "gen", "action": "bow", "at": 1},
        {"actor": "gen", "walk_to": [500, 1000], "at": 2, "for": 1},
    ]
    slides = [{"title": "A", "shot": "dig", "moves": moves}]
    script, _ = _load(tmp_script, slides, {"dig": _shot()})
    a, b, c = script.slides[0].moves
    assert a.follow == "gen" and b.action == "bow" and c.walk_to == (500.0, 1000.0)


def test_extra_actors_and_camera(tmp_script: ScriptFactory) -> None:
    shot = _shot(
        actors=[
            {
                "id": "claw",
                "layer": {"type": "artwork", "name": "crossbow_claw", "x": 1, "y": 2},
                "x": 10,
                "y": 20,
                "depth": "near",
            }
        ],
        camera={"zoom": 1.5, "center": [500, 600]},
    )
    script, _ = _load(tmp_script, [{"title": "A", "shot": "dig"}], {"dig": shot})
    got = script.shots["dig"]
    claw = next(a for a in got.actors if a.id == "claw")
    assert (claw.layer_index, claw.depth, claw.rest.x, claw.rest.y) == (2, "near", 10.0, 20.0)
    assert len(got.scene.layers) == 3  # type: ignore[union-attr]
    layer = got.scene.layers[2]  # type: ignore[union-attr]
    assert (layer.x, layer.y, layer.scale) == (10.0, 20.0, 1.0)  # drawn at its declared rest
    assert got.camera.zoom == 1.5 and got.camera.center == (500.0, 600.0)


def test_actor_ids_unique_and_reserved(tmp_script: ScriptFactory) -> None:
    dup = _shot()
    dup["scene"]["layers"][0]["id"] = "gen"
    assert "gen" in _errors(tmp_script, [{"title": "A", "shot": "dig"}], {"dig": dup})
    reserved = _shot()
    reserved["scene"]["layers"][0]["id"] = "camera"
    assert "camera" in _errors(tmp_script, [{"title": "A", "shot": "dig"}], {"dig": reserved})


def test_unknown_shot_and_unused_shot(tmp_script: ScriptFactory) -> None:
    assert "nope" in _errors(tmp_script, [{"title": "A", "shot": "nope"}], {"dig": _shot()})
    _, warnings = _load(
        tmp_script, [{"title": "A", "scene": {"layers": [dict(ART)]}}], {"dig": _shot()}
    )
    assert any("dig" in w.path for w in warnings)


def test_part_actor_on_non_artwork_layer_is_error(tmp_script: ScriptFactory) -> None:
    shot = {"scene": {"layers": [{"type": "sun", "id": "sky"}]}}
    slides = [{"title": "A", "shot": "dig", "moves": [{"actor": "sky.p1", "to": {"x": 1}}]}]
    text = _errors(tmp_script, slides, {"dig": shot})
    assert "slides[0].moves[0].actor" in text and "sky" in text


def _checked(tmp_script: ScriptFactory, theme: Any, shot: dict[str, Any]) -> list[Any]:
    from history_shorts.checks import check_all

    script, _ = _load(tmp_script, [{"title": "A", "shot": "dig"}], {"dig": shot})
    return [i for i in check_all(script, theme) if i.severity == "error"]


def test_unknown_artwork_in_shot_scene_is_error(tmp_script: ScriptFactory, theme: Any) -> None:
    shot = {"scene": {"layers": [{"type": "artwork", "name": "no_such_art", "x": 1, "y": 2}]}}
    found = _checked(tmp_script, theme, shot)
    assert [i.path for i in found] == ["shots.dig.scene.layers[0].name"]
    assert "no_such_art" in found[0].message


def test_overlapping_figures_in_shot_scene_are_error(tmp_script: ScriptFactory, theme: Any) -> None:
    back = {"role": "general", "x": 540, "baseline": 1100, "height": 475}
    front = {"role": "leader", "x": 540, "baseline": 1106, "height": 700}
    shot = {"scene": {"template": "group", "characters": [back, front]}}
    found = [i for i in _checked(tmp_script, theme, shot) if "covers the head" in i.message]
    assert [i.path for i in found] == ["shots.dig.scene.characters[1]"]


def test_character_rest_falls_back_to_layer_baseline(tmp_script: ScriptFactory) -> None:
    people = {
        "type": "characters",
        "baseline": 1150,
        "items": [
            {"role": "general", "x": 300, "height": 300, "id": "low"},
            {"role": "general", "x": 800, "baseline": 1000, "height": 300, "id": "own"},
        ],
    }
    default = {"type": "characters", "items": [{"role": "general", "x": 540, "id": "dflt"}]}
    shots = {"s": {"scene": {"layers": [people, default]}}}
    script, _ = _load(tmp_script, [{"title": "A", "shot": "s"}], shots)
    rest = {a.id: (a.rest.x, a.rest.y) for a in script.shots["s"].actors}
    assert rest == {"low": (300, 1150), "own": (800, 1000), "dflt": (540, 1100)}


def test_text_in_inside_a_shot_warns_with_the_slide_path(tmp_script: ScriptFactory) -> None:
    slides = [
        {"title": "A", "shot": "dig", "text_in": "fade"},
        {"title": "B", "shot": "dig", "text_in": "none"},
        {"title": "C", "scene": {"layers": [dict(ART)]}, "text_in": "fade"},
    ]
    _, warnings = _load(tmp_script, slides, {"dig": _shot()})
    found = [w for w in warnings if w.path.endswith("text_in")]
    assert [w.path for w in found] == ["slides[0].text_in"]
    assert "not supported inside a shot" in found[0].message
