"""M14: picture-only shot transitions (cut, dissolve, match, follow)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from history_shorts.config import load_script
from history_shorts.layout import CANVAS_H, CANVAS_W, PICTURE_WINDOW
from history_shorts.shots.bake import bake_shot
from history_shorts.shots.composite import ShotFrames, _pixels
from history_shorts.shots.timeline import ShotSpan, build_timeline
from history_shorts.shots.transitions import (
    frame_at,
    frame_count,
    join_picture,
    match_issues,
    open_shots,
)

FPS = 10
DURATIONS = [1.6, 1.6]
VISUAL = PICTURE_WINDOW  # where the picture shows and joins
TURTLE = {"type": "artwork", "name": "turtle", "x": 600, "y": 1000, "scale": 0.5, "id": "turtle"}
KAME = {**TURTLE, "x": 400, "y": 800, "id": "kame"}
RIVER = {"type": "river", "y": 900, "height": 120}
KINDS: dict[str, Any] = {
    "cut": "cut",
    "dissolve": "dissolve",
    "match": {"kind": "match", "from": "turtle", "to": "kame"},
    "follow": {"kind": "follow", "direction": "left"},
}

Built = tuple[Any, list[ShotSpan], list[ShotFrames]]


def _script(root: Path, transition: Any, kame: dict[str, Any] | None = None) -> Any:
    shots = {
        "a": {"scene": {"layers": [dict(TURTLE)]}},
        "b": {"scene": {"layers": [RIVER, kame or dict(KAME)]}, "transition": transition},
    }
    data = {
        "schema_version": "2.6",
        "title": "Thử chuyển cảnh",
        "sources": ["Nguồn thử nghiệm"],
        "shots": shots,
        "slides": [{"title": "Mở đầu", "shot": "a"}, {"title": "Tiếp theo", "shot": "b"}],
    }
    root.mkdir(parents=True, exist_ok=True)
    path = root / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    script, _ = load_script(path)
    return script


_CACHE: dict[str, Built] = {}


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory, theme: Any) -> Any:
    def build(kind: str) -> Built:
        if kind not in _CACHE:
            root = tmp_path_factory.mktemp(f"join_{kind}")
            script = _script(root, KINDS[kind])
            spans, issues = build_timeline(script, DURATIONS, theme.animation, FPS)
            assert not [i for i in issues if i.severity == "error"]
            baked = [
                bake_shot(span, script, theme, root / f"bake_{n}", FPS, outgoing=after)
                for n, (span, after) in enumerate(zip(spans, [*spans[1:], None], strict=True))
            ]
            _CACHE[kind] = (script, spans, open_shots(baked, spans, theme))
        return _CACHE[kind]

    yield build
    _CACHE.clear()


def _rgb(frame: bytes) -> np.ndarray[Any, np.dtype[np.uint8]]:
    assert len(frame) == CANVAS_W * CANVAS_H * 3
    return np.frombuffer(frame, dtype=np.uint8).reshape(CANVAS_H, CANVAS_W, 3)


def _bgr(surface: Any) -> np.ndarray[Any, np.dtype[np.int64]]:
    return _pixels(surface)[..., :3].astype(np.int64)


def _overlap_times(span: ShotSpan) -> list[float]:
    """Frame times from one frame before the join to the end of the overlap."""
    frames = max(round(span.overlap_in * FPS), 1)
    first = round(span.start * FPS) - 1
    return [(first + k) / FPS for k in range(frames + 2)]


@pytest.mark.parametrize("kind", list(KINDS))
def test_chrome_pixels_constant_through_every_transition(built: Any, kind: str) -> None:
    _, spans, shots = built(kind)
    a, b = shots
    chrome = np.load(a.baked.chrome, allow_pickle=False)
    assert np.array_equal(chrome, np.load(b.baked.chrome, allow_pickle=False))
    mask = chrome[..., 3] == 255
    assert mask.sum() > 10000
    times = _overlap_times(spans[1])
    frames = [_rgb(frame_at(shots, spans, t)) for t in times]
    for frame in frames[1:]:
        assert np.array_equal(frame[mask], frames[0][mask])
    # from the join on, nothing outside the visual region differs from shot B's own frame
    outside = np.ones((CANVAS_H, CANVAS_W), dtype=bool)
    outside[VISUAL.y0 : VISUAL.y1, VISUAL.x0 : VISUAL.x1] = False
    for t, frame in zip(times[1:], frames[1:], strict=True):
        assert np.array_equal(frame[outside], _rgb(b.frame(t))[outside])


def test_dissolve_midpoint_mixes_both(built: Any, theme: Any) -> None:
    _, spans, (a, b) = built("dissolve")
    span = spans[1]
    assert span.overlap_in == pytest.approx(0.5)
    t = span.start + span.overlap_in / 2
    mixed = _bgr(join_picture(a, b, t, span.shot.transition, theme.animation))
    pa, pb = _bgr(a.picture(t)), _bgr(b.picture(t))
    v = (slice(VISUAL.y0, VISUAL.y1), slice(VISUAL.x0, VISUAL.x1))
    assert np.abs(mixed[v] - (pa[v] + pb[v]) / 2).max() <= 1.5
    assert np.abs(pa[v] - pb[v]).max() > 50  # the two pictures differ, so this is a real mix
    assert np.array_equal(mixed[: VISUAL.y0], pb[: VISUAL.y0])
    assert np.array_equal(mixed[VISUAL.y1 :], pb[VISUAL.y1 :])
    # the ends: all A just after the join, all B at the end of the overlap
    end = span.start + span.overlap_in
    assert np.array_equal(_bgr(join_picture(a, b, end, span.shot.transition, theme.animation)), pb)


def test_match_requires_actors_on_screen_at_join(tmp_path: Path, theme: Any) -> None:
    transition = KINDS["match"]
    good = _script(tmp_path / "good", transition)
    spans, _ = build_timeline(good, DURATIONS, theme.animation, FPS)
    assert match_issues(spans, theme, "script.json") == []
    away = _script(tmp_path / "away", transition, {**KAME, "y": 1450})
    spans, _ = build_timeline(away, DURATIONS, theme.animation, FPS)
    issues = match_issues(spans, theme, "script.json")
    assert [i.severity for i in issues] == ["error"]
    assert '"kame"' in issues[0].message and "off screen" in issues[0].message
    assert issues[0].path == "shots.b.transition.to"


def test_match_part_actor_is_placed_where_it_is_drawn(tmp_path: Path, theme: Any) -> None:
    """A part actor's rest is an offset (0, 0), not a canvas point: the check places the part
    where it is drawn (its layer's place plus the part's own box), so an on-screen part passes
    and only a part really moved out of the picture is reported."""
    shots = {
        "a": {"scene": {"layers": [dict(TURTLE)]}},
        "b": {
            "scene": {"layers": [RIVER, dict(KAME)]},
            "transition": {"kind": "match", "from": "turtle.p6", "to": "kame"},
        },
    }
    data = {"schema_version": "2.6", "title": "Thử", "sources": ["Nguồn"], "shots": shots}
    for name, offset in (("on", {"x": 0}), ("off", {"y": 2000})):
        root = tmp_path / name
        root.mkdir()
        slides = [
            {"title": "Mở đầu", "shot": "a", "moves": [{"actor": "turtle.p6", "to": offset}]},
            {"title": "Tiếp theo", "shot": "b"},
        ]
        path = root / "script.json"
        path.write_text(json.dumps({**data, "slides": slides}, ensure_ascii=False), "utf-8")
        script, _ = load_script(path)
        spans, _ = build_timeline(script, DURATIONS, theme.animation, FPS)
        issues = match_issues(spans, theme, "script.json")
        expected = [] if name == "on" else ["shots.b.transition.from"]
        assert [i.path for i in issues] == expected, name


def test_match_pushes_in_then_cross_fades_while_filled(built: Any, theme: Any) -> None:
    _, spans, (a, b) = built("match")
    span = spans[1]
    ov = span.overlap_in
    assert ov == pytest.approx(0.8)
    home = a.camera(span.start - ov - 0.1)
    assert a.camera(span.start).zoom > home.zoom * 1.5  # A has pushed in by the join
    assert a.camera(span.start + ov).zoom == a.camera(span.start).zoom  # and holds there
    spec = theme.animation
    opening = b.camera(span.start)
    assert opening.zoom > 1.5  # B opens on its actor
    hold = span.start + spec.match_fade_to * ov
    assert b.camera(hold) == opening  # and holds it until the cross-fade ends (R16)
    assert b.camera(span.start + spec.match_fade_from * ov) == opening
    assert span.shot.camera.zoom < b.camera((hold + span.start + ov) / 2).zoom < opening.zoom
    assert b.camera(span.start + ov) == span.shot.camera  # then pulls back to its own view
    # the match camera acts inside the visual region only
    outside = np.ones((CANVAS_H, CANVAS_W), dtype=bool)
    outside[VISUAL.y0 : VISUAL.y1, VISUAL.x0 : VISUAL.x1] = False
    for shot, t0, t1 in ((a, span.start - ov - 0.1, span.start), (b, span.start, span.start + ov)):
        assert np.array_equal(_bgr(shot.picture(t0))[outside], _bgr(shot.picture(t1))[outside])
    trans = span.shot.transition
    early = span.start + 0.25 * ov  # before the cross-fade: A only
    v = (slice(VISUAL.y0, VISUAL.y1), slice(VISUAL.x0, VISUAL.x1))
    assert np.array_equal(
        _bgr(join_picture(a, b, early, trans, theme.animation))[v], _bgr(a.picture(early))[v]
    )
    late = span.start + 0.75 * ov
    assert np.array_equal(
        _bgr(join_picture(a, b, late, trans, theme.animation)), _bgr(b.picture(late))
    )


@pytest.mark.parametrize("direction", ["left", "up"])
def test_follow_moves_in_direction(built: Any, theme: Any, direction: str) -> None:
    _, spans, (a, b) = built("follow")
    span = spans[1]
    t = span.start + span.overlap_in / 2  # in_out at the middle: half way
    trans = replace(span.shot.transition, direction=direction)
    sharp = replace(theme.animation, blur_samples=1)
    joined = _bgr(join_picture(a, b, t, trans, sharp))
    pa, pb = _bgr(a.picture(t)), _bgr(b.picture(t))
    if direction == "left":
        s = (VISUAL.x1 - VISUAL.x0) // 2
        rows = slice(VISUAL.y0, VISUAL.y1)
        x0, x1 = VISUAL.x0, VISUAL.x1
        assert np.abs(joined[rows, x0 : x1 - s] - pa[rows, x0 + s : x1]).max() <= 1
        assert np.abs(joined[rows, x1 - s : x1] - pb[rows, x0 : x0 + s]).max() <= 1
    else:
        s = (VISUAL.y1 - VISUAL.y0) // 2
        y0, y1, cols = VISUAL.y0, VISUAL.y1, slice(VISUAL.x0, VISUAL.x1)
        assert np.abs(joined[y0 : y1 - s, cols] - pa[y0 + s : y1, cols]).max() <= 1
        assert np.abs(joined[y1 - s : y1, cols] - pb[y0 : y0 + s, cols]).max() <= 1
    assert np.array_equal(joined[: VISUAL.y0], pb[: VISUAL.y0])
    assert np.array_equal(joined[VISUAL.y1 :], pb[VISUAL.y1 :])
    # with blur the picture is smeared along the motion, not across it
    blurred = _bgr(join_picture(a, b, t, trans, theme.animation))
    assert not np.array_equal(blurred, joined)


@pytest.mark.parametrize("kind", list(KINDS))
def test_total_frames_unchanged_by_transitions(built: Any, kind: str) -> None:
    _, spans, shots = built(kind)
    _, cut_spans, _ = built("cut")
    assert [(s.start, s.end) for s in spans] == [(s.start, s.end) for s in cut_spans]
    assert frame_count(spans, FPS) == round(sum(DURATIONS) * FPS)
    last = (frame_count(spans, FPS) - 1) / FPS
    assert np.array_equal(_rgb(frame_at(shots, spans, last)), _rgb(shots[1].frame(last)))
    assert np.array_equal(_rgb(frame_at(shots, spans, 0.0)), _rgb(shots[0].frame(0.0)))


@pytest.mark.parametrize("kind", ["cut", "dissolve"])
def test_text_fades_from_previous_shot_only_through_a_join(built: Any, kind: str) -> None:
    _, spans, (a, b) = built(kind)
    assert (b.lead is not None) == (kind != "cut")
    t = spans[1].start + b.spec.text_fade_s / 4  # the old text is fading out
    text = np.load(b.baked.texts[0], allow_pickle=False)[..., 3] > 0
    lead = np.load(a.baked.texts[-1], allow_pickle=False)[..., 3] > 0
    only_lead = lead & ~text
    frame = _rgb(frame_at([a, b], spans, t)).astype(int)
    settled = _rgb(b.frame(spans[1].start + 1.0)).astype(int)
    changed = np.abs(frame - settled).sum(-1)[only_lead] > 30
    assert changed.any() == (kind != "cut")


@pytest.mark.parametrize(
    ("kind", "share", "renders"),
    [
        ("cut", 0.5, (0, 1)),
        ("dissolve", 0.5, (1, 1)),
        ("match", 0.1, (1, 0)),  # before the cross-fade: A only (B paints outside the region)
        ("match", 0.5, (1, 1)),
        ("match", 0.9, (0, 1)),  # after it: B only
        ("follow", 0.5, (1, 1)),
    ],
)
def test_each_join_frame_renders_each_shot_at_most_once(
    built: Any,
    theme: Any,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    share: float,
    renders: tuple[int, int],
) -> None:
    _, spans, (a, b) = built(kind)
    span = spans[1]
    t = span.start + share * max(span.overlap_in, 0.1)
    counts: dict[int, int] = {id(a): 0, id(b): 0}
    picture = ShotFrames.picture

    def counted(self: ShotFrames, at: float) -> Any:
        counts[id(self)] += 1
        return picture(self, at)

    monkeypatch.setattr(ShotFrames, "picture", counted)
    join_picture(a, b, t, span.shot.transition, theme.animation)
    assert (counts[id(a)], counts[id(b)]) == renders
