"""M14 pilot: Cổ Loa as an animated-shots script (schema 2.6).

Fast checks only (parse, validation, timeline): the render itself is reviewed by the owner.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from history_shorts.config import (
    ArrowheadsLayer,
    CharactersLayer,
    CrossbowLayer,
    DigSiteLayer,
    Layer,
    load_script,
)
from history_shorts.scene import LAYER_DRAWERS
from history_shorts.scene.arrowheads import draw_arrowheads
from history_shorts.scene.crossbow import draw_crossbow
from history_shorts.scene.dig_site import draw_dig_site
from history_shorts.scene_config import ArtworkLayer, LayerScene
from history_shorts.shots.encode import timeline_issues
from history_shorts.shots.timeline import ShotSpan
from history_shorts.shots.tracks import actor_at

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples" / "co_loa" / "script.json"
NARRATION = ROOT / "tests" / "data" / "co_loa_v23_narration.json"
# The slide durations voice fitting gave the published 2.3 render (final/co_loa report),
# whole frames at 30 fps: the timeline the pilot is cut to.
FITTED = (
    5.1, 6.133, 3.833, 9.833, 4.0, 4.4, 6.133, 3.5, 5.9, 4.633, 4.233, 4.533, 3.3, 2.833, 6.733,
)  # fmt: skip
ARROW_ARTWORK = "arrow"
MIN_ANGLE_DEG = 30.0


def _frames(seconds: float) -> float:
    return round(seconds * 30) / 30


def _pilot() -> Any:
    script, _ = load_script(SCRIPT)
    return script


def test_pilot_validates(capsys: pytest.CaptureFixture[str], theme: Any) -> None:
    from history_shorts.cli import main

    code = main(["validate", "--script", str(SCRIPT)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "ERROR" not in out
    script = _pilot()
    assert script.schema_version == "2.6"
    assert len(script.shots) >= 5
    assert all(slide.shot in script.shots for slide in script.slides)
    spans, issues = timeline_issues(script, theme, [_frames(d) for d in FITTED])
    assert [i.format() for i in issues] == []
    assert sum(len(s.slides) for s in spans) == len(script.slides)


def test_pilot_narration_unchanged() -> None:
    stored = json.loads(NARRATION.read_text(encoding="utf-8"))["slides"]
    current = json.loads(SCRIPT.read_text(encoding="utf-8"))["slides"]
    assert [s["id"] for s in current] == [s["id"] for s in stored]
    for now, before in zip(current, stored, strict=True):
        assert now["narration"] == before["narration"], now["id"]


def _arrow_ids(span: ShotSpan) -> list[str]:
    scene = span.shot.scene
    assert isinstance(scene, LayerScene)
    return [
        a.id
        for a in span.shot.actors
        if a.kind == "layer"
        and isinstance(scene.layers[a.layer_index], ArtworkLayer)
        and getattr(scene.layers[a.layer_index], "name", "") == ARROW_ARTWORK
    ]


def _people(span: ShotSpan) -> list[tuple[float, float]]:
    """Box centre of every character standing in the shot's scene."""
    scene = span.shot.scene
    if not isinstance(scene, LayerScene):
        return [(540.0, 900.0)]  # a template always has people: treat the centre as one
    centres = []
    for layer in scene.layers:
        if isinstance(layer, CharactersLayer):
            for c in layer.items:
                baseline = c.baseline if c.baseline is not None else layer.baseline
                height = c.height if c.height is not None else 300.0
                centres.append((float(c.x), float(baseline) - float(height) / 2))
    return centres


def test_pilot_no_arrow_towards_person(theme: Any) -> None:
    script = _pilot()
    spans, _ = timeline_issues(script, theme, [_frames(d) for d in FITTED])
    spec, fps = theme.animation, theme.video.fps
    checked = 0
    for span in spans:
        actors = {a.id: a for a in span.shot.actors}
        people = _people(span)
        for arrow_id in _arrow_ids(span):
            steps = round((span.end - span.start) * fps)
            for i in range(steps):
                t0, t1 = span.start + i / fps, span.start + (i + 1) / fps
                a, b = (actor_at(span, actors[arrow_id], t, spec) for t in (t0, t1))
                vx, vy = b.x - a.x, b.y - a.y
                if math.hypot(vx, vy) < 0.5:
                    continue
                checked += 1
                for px, py in people:
                    dx, dy = px - a.x, py - a.y
                    cos = (vx * dx + vy * dy) / (math.hypot(vx, vy) * math.hypot(dx, dy))
                    angle = math.degrees(math.acos(max(-1.0, min(1.0, cos))))
                    assert angle >= MIN_ANGLE_DEG, (span.shot.id, arrow_id, t0, angle)
    assert checked > 0, "the pilot has no flying arrow"


STILL_LAYERS: tuple[tuple[str, Layer, Callable[..., Any]], ...] = (
    *((f"dig_site_{m}", DigSiteLayer(540, 700, 1.0, m), draw_dig_site) for m in
      ("buried", "pit", "hoard", "covered")),
    *((f"arrowheads_{a}", ArrowheadsLayer(540, 1000, 1.2, a), draw_arrowheads) for a in
      ("single", "pair", "quarter", "heap")),
    *((f"crossbow_{m}", CrossbowLayer(540, 1100, 1.4, m), draw_crossbow) for m in
      ("claw", "volley", "rack", "missing")),
)  # fmt: skip


# The pilot's new animatable fields and the values that keep today's still look.
NEW_FIELDS: dict[type, dict[str, float]] = {
    DigSiteLayer: {"dug": 1.0, "finds": 0.0},
    ArrowheadsLayer: {"shown": 1.0},
    CrossbowLayer: {"draw": 1.0, "nocked": 1.0},
}
# Pixels (any channel off by more than 0.02) where the Python layer and its bundled artwork
# conversion (themes/son_mai/artwork/<name>.json) differ, measured before the pilot changed
# the layers: antialiasing of the converted paths. A changed default draws far more.
CONVERSION_DIFF: dict[str, int] = {
    "dig_site_buried": 6183, "dig_site_pit": 0, "dig_site_hoard": 4193, "dig_site_covered": 2966,
    "arrowheads_single": 15690, "arrowheads_pair": 1238, "arrowheads_quarter": 2202,
    "arrowheads_heap": 17011, "crossbow_claw": 0, "crossbow_volley": 200, "crossbow_rack": 154,
    "crossbow_missing": 0,
}  # fmt: skip
DIFF_SLACK = 50


@pytest.mark.parametrize(
    ("name", "layer", "draw"), STILL_LAYERS, ids=[n for n, _, _ in STILL_LAYERS]
)
def test_new_layer_params_default_to_still_look(
    name: str, layer: Layer, draw: Callable[..., Any], ctx: Any, flat_base: Callable[[], Any]
) -> None:
    """The pilot's new layer fields default to today's drawing (snapshots stay unchanged)."""
    wanted = NEW_FIELDS[type(layer)]
    defaults = {f.name: f.default for f in dataclasses.fields(layer) if f.name in wanted}
    assert defaults == wanted
    img = draw(flat_base(), layer, ctx, 1)
    explicit = dataclasses.replace(layer, **wanted)  # type: ignore[arg-type]
    assert np.array_equal(img, draw(flat_base(), explicit, ctx, 1))
    still = ArtworkLayer(name, layer.x, layer.y, layer.scale)  # type: ignore[union-attr]
    art = LAYER_DRAWERS[ArtworkLayer](flat_base(), still, ctx, 1)
    changed = int((np.abs(art - img).max(axis=-1) > 0.02).sum())
    assert changed <= CONVERSION_DIFF[name] + DIFF_SLACK
