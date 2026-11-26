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
    t = "min(on/30,1)"
    assert eased(30, "in") == f"({t}*{t}*(2-{t}))"
    assert eased(30, "out") == f"({t}*(1+{t}-{t}*{t}))"
    assert eased(30, "none") == f"({t})"


def _eval(expr: str, **names: float) -> float:
    py = expr
    for name, value in names.items():
        py = re.sub(rf"\b{name}\b", f"({value})", py)
    py = py.replace("PI", "math.pi")
    env = {"math": math, "cos": math.cos, "sin": math.sin, "exp": math.exp, "min": min}
    return float(eval(py, env))  # noqa: S307 - test-only evaluation of our own expressions


def test_eased_chain_is_continuous_in_speed() -> None:
    n, h = 100, 1e-4

    def slope(easing: Any, at: float) -> float:
        expr = eased(n, easing)
        return (_eval(expr, on=at + h) - _eval(expr, on=at - h)) / (2 * h) * n

    for easing in ("in", "out", "none"):
        assert _eval(eased(n, easing), on=0) == pytest.approx(0.0)
        assert _eval(eased(n, easing), on=n) == pytest.approx(1.0)
    assert slope("none", n / 2) == pytest.approx(1.0)
    assert slope("in", n - 2 * h) == pytest.approx(slope("none", n / 2), rel=1e-3)
    assert slope("out", 2 * h) == pytest.approx(slope("none", n / 2), rel=1e-3)
    assert slope("in", 2 * h) == pytest.approx(0.0, abs=1e-3)
    assert slope("out", n - 2 * h) == pytest.approx(0.0, abs=1e-3)


@pytest.mark.parametrize("motion", ["pan_left", "zoom_in", "zoom_out", "push_in"])
@pytest.mark.parametrize("easing", ["in", "out", "none"])
def test_graph_endpoints_match_both(motion: str, easing: Any) -> None:
    frames = 60
    focus = (0.25, 0.5)

    def ends(kind: Any) -> tuple[tuple[float, ...], tuple[float, ...]]:
        graph = group_graph([0], [_plane()], motion, 2.0, 30, SPEC, (), "p", kind, focus)
        expr = {k: re.search(rf"[:=]{k}='([^']+)'", graph) for k in "zxy"}
        assert all(expr.values())
        iw, ih = (CANVAS_W + 108) * SPEC.prescale, (CANVAS_H + 192) * SPEC.prescale
        out: list[tuple[float, ...]] = []
        for on in (0, frames):
            zoom = _eval(expr["z"].group(1), on=on)  # type: ignore[union-attr]
            env = {"on": on, "zoom": zoom, "iw": iw, "ih": ih}
            out.append(
                (
                    zoom,
                    _eval(expr["x"].group(1), **env),  # type: ignore[union-attr]
                    _eval(expr["y"].group(1), **env),  # type: ignore[union-attr]
                )
            )
        return out[0], out[1]

    start, end = ends(easing)
    assert [*start, *end] == pytest.approx([*ends("both")[0], *ends("both")[1]])
    base = (CANVAS_W + 108) / CANVAS_W
    dz = camera(motion, "near", SPEC, focus)[2]
    assert start[0] == pytest.approx(base * (1 + max(-dz, 0)))
    assert end[0] == pytest.approx(base * (1 + max(dz, 0)))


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
    iw, ih = CANVAS_W + 108, CANVAS_H + 192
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


def test_continue_needs_living_previous(tmp_path: Path) -> None:
    errors = _errors(tmp_path, [{"motion": "zoom_in"}, {"living": True, "motion": "continue"}])
    assert "continue needs a living previous slide" in errors, errors
