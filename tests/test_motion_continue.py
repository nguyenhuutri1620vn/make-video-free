"""M13: the ``continue`` and ``push_in`` camera motions and their easing."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import pytest

from history_shorts.config import LivingSpec, load_script
from history_shorts.errors import ValidationFailed
from history_shorts.layout import CANVAS_H, CANVAS_W
from history_shorts.living.motion import camera, eased, group_graph, resolve_motions
from history_shorts.living.types import PlaneFile

SPEC = LivingSpec()


def _load(tmp_path: Path, slides: list[dict[str, Any]], version: str = "2.5") -> Any:
    body = [{"title": "T", "duration": 2, **slide} for slide in slides]
    data = {"schema_version": version, "title": "T", "sources": ["S"], "slides": body}
    path = tmp_path / "script.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return load_script(path)


def _errors(tmp_path: Path, slides: list[dict[str, Any]], version: str = "2.5") -> list[str]:
    try:
        _load(tmp_path, slides, version)
    except ValidationFailed as failure:
        return [i.message for i in failure.issues.errors]
    return []


def test_continue_needs_moving_previous(tmp_path: Path) -> None:
    live = {"living": True}
    assert any(
        "continue needs a previous slide" in m
        for m in _errors(tmp_path, [{**live, "motion": "continue"}])
    )
    assert any(
        "continue needs a moving previous slide" in m
        for m in _errors(tmp_path, [{**live, "motion": "none"}, {**live, "motion": "continue"}])
    )
    assert any(
        "continue and push_in need living: true" in m
        for m in _errors(tmp_path, [{"motion": "pan_left"}, {"motion": "continue"}])
    )
    assert any(
        "continue and push_in need living: true" in m
        for m in _errors(tmp_path, [{"motion": "push_in"}])
    )
    assert any(
        'requires schema_version "2.5"' in m
        for m in _errors(tmp_path, [{**live, "motion": "push_in"}], version="2.4")
    )
    assert _errors(tmp_path, [{**live, "motion": "pan_left"}, {**live, "motion": "continue"}]) == []


def test_resolve_chain(tmp_path: Path) -> None:
    live = {"living": True}
    names = ["pan_left", "continue", "continue", "zoom_in"]
    script, _ = _load(tmp_path, [{**live, "motion": n} for n in names])
    assert resolve_motions(script.slides) == [
        ("pan_left", "in"),
        ("pan_left", "none"),
        ("pan_left", "out"),
        ("zoom_in", "both"),
    ]


def test_resolve_continue_after_push_in(tmp_path: Path) -> None:
    live = {"living": True}
    script, _ = _load(tmp_path, [{**live, "motion": "push_in"}, {**live, "motion": "continue"}])
    assert resolve_motions(script.slides) == [("push_in", "in"), ("push_in", "out")]


def test_eased_strings() -> None:
    assert eased(30) == "(1-cos(PI*min(on/30,1)))/2"
    assert eased(30, "both") == eased(30)
    assert "cos(PI*min(on/30,1)/2)" in eased(30, "in")
    assert "sin(PI*min(on/30,1)/2)" in eased(30, "out")
    assert eased(30, "none") == "min(on/30,1)"


def _eval(expr: str, **names: float) -> float:
    py = expr
    for name, value in names.items():
        py = re.sub(rf"\b{name}\b", f"({value})", py)
    py = py.replace("PI", "math.pi")
    env = {"math": math, "cos": math.cos, "sin": math.sin, "exp": math.exp, "min": min}
    return float(eval(py, env))  # noqa: S307 - test-only evaluation of our own expressions


def test_eased_chain_is_continuous_in_speed() -> None:
    # slope of "in" at its end equals slope of "out" at its start (both linear, same rate)
    n = 100
    end_in = _eval(eased(n, "in"), on=n) - _eval(eased(n, "in"), on=n - 1e-3)
    start_out = _eval(eased(n, "out"), on=1e-3) - _eval(eased(n, "out"), on=0)
    assert end_in > 0
    assert end_in / start_out == pytest.approx(1.0, rel=1e-2)


def test_push_in_is_double_zoom() -> None:
    _, _, zoom = camera("push_in", "near", SPEC)
    assert zoom == pytest.approx(2 * camera("zoom_in", "near", SPEC)[2])


def _plane() -> PlaneFile:
    return PlaneFile("static", "near", Path("/t/p.png"), 1, (0, 0), (0.0, 0.0), (54, 96), (2, 2))


def _window_centre(focus: tuple[float, float] | None) -> tuple[float, float]:
    frames = 60
    graph = group_graph([0], [_plane()], "push_in", 2.0, 30, SPEC, (), "p", focus=focus)
    x_expr = re.search(r":x='([^']+)'", graph)
    y_expr = re.search(r":y='([^']+)'", graph)
    z_expr = re.search(r"zoompan=z='([^']+)'", graph)
    assert x_expr and y_expr and z_expr
    zoom = _eval(z_expr.group(1), on=frames)
    iw, ih = CANVAS_W + 192, CANVAS_H + 108
    iw, ih = iw * SPEC.prescale, ih * SPEC.prescale
    env = {"on": frames, "zoom": zoom, "iw": iw, "ih": ih}
    x = _eval(x_expr.group(1), **env)
    y = _eval(y_expr.group(1), **env)
    # window centre in canvas fractions
    return (x + iw / zoom / 2) / iw, (y + ih / zoom / 2) / ih


def test_push_in_zooms_to_focus() -> None:
    cx, cy = _window_centre((0.25, 0.5))
    assert cx < 0.5 - 0.005
    assert cy == pytest.approx(0.5, abs=1e-3)
    cx2, _ = _window_centre(None)
    assert cx2 == pytest.approx(0.5, abs=1e-3)
