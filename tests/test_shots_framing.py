"""Heads kept in the picture (M14): a zoom centred low must not cut off a head at the top."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from history_shorts.cli import DEFAULT_THEME
from history_shorts.config import load_script, load_theme
from history_shorts.shots.framing import head_issues
from history_shorts.shots.timeline import build_timeline

TALL = {"role": "leader", "id": "due", "x": 540, "baseline": 1100, "height": 760}
FITS = dict(TALL, height=600)


def _issues(tmp_path: Path, figure: dict[str, Any], moves: list[dict[str, Any]]) -> list[str]:
    data = {
        "schema_version": "2.6",
        "title": "Thử",
        "sources": ["Nguồn thử nghiệm"],
        "shots": {"s": {"scene": {"layers": [{"type": "characters", "items": [figure]}]}}},
        "slides": [{"title": "A", "duration": 3.0, "shot": "s", "moves": moves}],
    }
    path = tmp_path / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    script, _ = load_script(path)
    theme, _ = load_theme(DEFAULT_THEME)
    spans, _ = build_timeline(script, [3.0], theme.animation, theme.video.fps)
    return [f"{i.path} {i.message}" for i in head_issues(spans, script, theme)]


def _zoom(x: float, y: float, scale: float) -> dict[str, Any]:
    return {"actor": "camera", "at": 0, "for": 2.0, "to": {"x": x, "y": y, "scale": scale}}


def test_low_zoom_cuts_a_head(tmp_path: Path) -> None:
    found = _issues(tmp_path, FITS, [_zoom(540, 960, 1.3)])
    assert len(found) == 1
    assert found[0].startswith("slides[0].moves[0] ")
    assert 'character "due" has its head cut off at the top of the picture in shot "s"' in found[0]


def test_zoom_centred_on_the_figure_keeps_the_head(tmp_path: Path) -> None:
    assert _issues(tmp_path, FITS, [_zoom(540, 720, 1.3)]) == []


def test_a_figure_that_fits_without_camera_moves(tmp_path: Path) -> None:
    assert _issues(tmp_path, FITS, []) == []


def test_too_tall_for_the_picture_even_without_camera(tmp_path: Path) -> None:
    """760 px from a 1100 baseline: the headdress is above the window's top at rest."""
    found = _issues(tmp_path, TALL, [])
    assert len(found) == 1 and found[0].startswith("shots.s.scene ")


def test_a_figure_without_id_is_checked_too(tmp_path: Path) -> None:
    still = {k: v for k, v in FITS.items() if k != "id"}
    found = _issues(tmp_path, still, [_zoom(540, 980, 1.4)])
    assert len(found) == 1 and 'character "layers[0] figure 0"' in found[0]


def test_walking_out_through_a_side_is_not_a_cut_head(tmp_path: Path) -> None:
    short = dict(TALL, height=420)
    walk = {"actor": "due", "at": 0, "for": 2.5, "walk_to": [1500, 1100]}
    assert _issues(tmp_path, short, [walk, _zoom(540, 900, 1.2)]) == []
