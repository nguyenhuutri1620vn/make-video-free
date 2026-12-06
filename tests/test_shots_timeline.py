"""M14: absolute shot timeline from fitted slide durations."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from history_shorts.config import AnimationSpec, Script, load_script
from history_shorts.shots.timeline import build_timeline

ScriptFactory = Callable[..., Path]
FPS = 30
SPEC = AnimationSpec()
ART = {"type": "artwork", "name": "turtle", "x": 540, "y": 900, "id": "turtle"}


def _shot(transition: str = "cut", **extra: Any) -> dict[str, Any]:
    return {"scene": {"layers": [dict(ART)]}, "transition": {"kind": transition}, **extra}


def _move(at: float, dur: float, actor: str = "turtle", **to: float) -> dict[str, Any]:
    return {"actor": actor, "at": at, "for": dur, "to": to or {"x": 100}}


def _script(tmp_script: ScriptFactory, slides: list[dict[str, Any]], shots: Any) -> Script:
    path = tmp_script(slides=slides, extra={"schema_version": "2.6", "shots": shots})
    return load_script(path)[0]


def test_shot_span_is_sum_of_slide_durations(tmp_script: ScriptFactory) -> None:
    slides = [
        {"title": "A", "shot": "a"},
        {"title": "B", "shot": "a"},
        {"title": "C", "shot": "b"},
    ]
    script = _script(tmp_script, slides, {"a": _shot(), "b": _shot()})
    spans, issues = build_timeline(script, [2.0, 3.0, 4.0], SPEC, FPS)
    assert issues == []
    assert [(s.start, s.end) for s in spans] == [(0.0, 5.0), (5.0, 9.0)]
    assert spans[0].slides == (0, 1) and spans[0].slide_starts == (0.0, 2.0)
    assert spans[1].slides == (2,) and spans[1].slide_starts == (5.0,)


def test_move_times_are_relative_to_their_slide_start(tmp_script: ScriptFactory) -> None:
    slides = [
        {"title": "A", "shot": "a"},
        {"title": "B", "shot": "a", "moves": [_move(0.5, 1.0)]},
    ]
    script = _script(tmp_script, slides, {"a": _shot()})
    spans, _ = build_timeline(script, [2.0, 3.0], SPEC, FPS)
    (move,) = spans[0].moves
    assert (move.start, move.end) == (2.5, 3.5)


def test_move_may_run_into_next_slide_of_same_shot(tmp_script: ScriptFactory) -> None:
    slides = [
        {"title": "A", "shot": "a", "moves": [_move(1.5, 2.0)]},
        {"title": "B", "shot": "a"},
    ]
    script = _script(tmp_script, slides, {"a": _shot()})
    spans, issues = build_timeline(script, [2.0, 3.0], SPEC, FPS)
    assert issues == []
    assert (spans[0].moves[0].start, spans[0].moves[0].end) == (1.5, 3.5)


def test_move_past_shot_end_is_clamped_with_warning(tmp_script: ScriptFactory) -> None:
    slides = [{"title": "A", "shot": "a", "moves": [_move(1.0, 5.0)]}]
    script = _script(tmp_script, slides, {"a": _shot()})
    spans, issues = build_timeline(script, [2.0], SPEC, FPS)
    assert spans[0].moves[0].end == spans[0].end == 2.0
    assert [i.severity for i in issues] == ["warning"]
    assert "turtle" in issues[0].message


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("dissolve", SPEC.dissolve_s), ("match", SPEC.match_s), ("follow", SPEC.follow_s)],
)
def test_transition_overlap_does_not_change_total(
    tmp_script: ScriptFactory, kind: str, expected: float
) -> None:
    slides = [{"title": "A", "shot": "a"}, {"title": "B", "shot": "b"}]
    shots = {"a": _shot(), "b": _shot(kind)}
    if kind == "match":
        shots["b"]["transition"] = {"kind": "match", "from": "turtle", "to": "turtle"}
    if kind == "follow":
        shots["b"]["transition"] = {"kind": "follow", "direction": "left"}
    script = _script(tmp_script, slides, shots)
    spans, _ = build_timeline(script, [6.0, 8.0], SPEC, FPS)
    assert spans[-1].end == 14.0
    assert spans[0].overlap_in == 0.0
    assert spans[1].start == 6.0
    assert spans[1].overlap_in == pytest.approx(expected, abs=1 / FPS)


def test_overlap_is_capped_by_half_the_shorter_slide(tmp_script: ScriptFactory) -> None:
    slides = [{"title": "A", "shot": "a"}, {"title": "B", "shot": "b"}]
    script = _script(tmp_script, slides, {"a": _shot(), "b": _shot("dissolve")})
    spans, _ = build_timeline(script, [6.0, 0.6], SPEC, FPS)
    assert spans[1].overlap_in == pytest.approx(0.3)


def test_cut_has_zero_overlap(tmp_script: ScriptFactory) -> None:
    slides = [{"title": "A", "shot": "a"}, {"title": "B", "shot": "b"}]
    script = _script(tmp_script, slides, {"a": _shot(), "b": _shot("cut")})
    spans, _ = build_timeline(script, [4.0, 4.0], SPEC, FPS)
    assert [s.overlap_in for s in spans] == [0.0, 0.0]


def test_cross_slide_overlap_same_property_is_error(tmp_script: ScriptFactory) -> None:
    slides = [
        {"title": "A", "shot": "a", "moves": [_move(1.0, 3.0, x=100)]},
        {"title": "B", "shot": "a", "moves": [_move(0.5, 1.0, x=200)]},
    ]
    script = _script(tmp_script, slides, {"a": _shot()})
    _, issues = build_timeline(script, [2.0, 4.0], SPEC, FPS)
    errors = [i for i in issues if i.severity == "error"]
    assert len(errors) == 1
    text = errors[0].message
    assert "turtle" in text and "x" in text and "1" in text and "2.5" in text
