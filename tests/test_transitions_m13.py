"""M13: the ``zoomthrough`` and ``depthfade`` transitions."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import requires_ffmpeg

from history_shorts import cues, ffmpeg
from history_shorts.cli import main
from history_shorts.config import LivingSpec, Theme, load_script
from history_shorts.errors import ValidationFailed
from history_shorts.ffmpeg import XFADE_NAMES, FfmpegInfo, living_clip_cmd, probe, xfade_cmd
from history_shorts.living.types import LivingClip, PlaneFile
from history_shorts.scene_config import Depth

INFO = FfmpegInfo(Path("ffmpeg"), Path("ffprobe"), (8, 1))
SPEC = LivingSpec()
ScriptFactory = Callable[..., Path]


def _graph(cmd: list[str]) -> str:
    return cmd[cmd.index("-filter_complex") + 1]


def test_xfade_maps_names() -> None:
    assert XFADE_NAMES == {"zoomthrough": "zoomin", "depthfade": "dissolve"}
    clips = [Path(f"/c{k}.mp4") for k in range(3)]
    names = ["cut", "zoomthrough", "depthfade"]
    cmd = xfade_cmd(INFO, clips, [0.0, 2.0, 4.0], names, [0.0, 0.5], Path("/o"), 30, 20)
    graph = _graph(cmd)
    assert "xfade=transition=zoomin" in graph
    assert "xfade=transition=dissolve" in graph
    plain = xfade_cmd(INFO, clips[:2], [0.0, 2.0], ["cut", "fade"], [0.5], Path("/o"), 30, 20)
    assert "xfade=transition=fade:" in _graph(plain)


def _plane(depth: Depth) -> PlaneFile:
    return PlaneFile(
        "static",
        depth,
        Path(f"/t/static_{depth}.png"),
        1,
        (10, 20),
        (0.0, 0.0),
        (54, 96),
        (100, 100),
    )


def _clip() -> LivingClip:
    planes = (_plane("far"), _plane("mid"), _plane("near"))
    t = Path("/t")
    return LivingClip(planes, t / "w.png", t / "s.png", t / "c.png", None, ())


def _cmd(**kwargs: Any) -> list[str]:
    return living_clip_cmd(
        INFO, _clip(), Path("/o.mp4"), 4.0, 30, 20, 0.0, 0.3, "pan_right", SPEC, **kwargs
    )


def test_depthfade_staggers_planes() -> None:
    graph = _graph(_cmd(stagger=0.5))
    assert "fade=t=in:st=0:d=0.3:alpha=1" in graph
    assert "fade=t=in:st=0.2:d=0.3:alpha=1" in graph
    assert graph.count("alpha=1") == 2  # the far plane is not faded
    assert _cmd(stagger=0.0) == _cmd()
    assert "alpha=1" not in _graph(_cmd())


def _load(tmp_script: ScriptFactory, version: str, *slides: dict[str, Any]) -> Any:
    return load_script(tmp_script(slides=list(slides), extra={"schema_version": version}))


def _three(**second: Any) -> list[dict[str, Any]]:
    return [
        {"title": "A", "duration": 3},
        {"title": "B", "duration": 3, **second},
        {"title": "C", "duration": 3},
    ]


def test_zoomthrough_auto_whoosh(tmp_script: ScriptFactory, theme: Theme) -> None:
    script, _ = _load(tmp_script, "2.5", *_three(transition="zoomthrough"))
    (job,) = cues.synth_jobs(script, [3.0, 3.0, 3.0], theme)
    assert (job.name, job.slide_index, job.auto, job.pan) == ("whoosh", 1, True, (0.0, 0.0))
    assert job.delay_ms == 2800
    off, _ = _load(tmp_script, "2.5", *_three(transition="zoomthrough", auto_sfx=False))
    assert cues.synth_jobs(off, [3.0, 3.0, 3.0], theme) == ()


def test_depthfade_on_still_slide_warns(tmp_script: ScriptFactory) -> None:
    text = "depthfade needs living: true to stagger planes; plain dissolve used"
    _, warnings = _load(tmp_script, "2.5", *_three(transition="depthfade"))
    assert any(text in w.message for w in warnings)
    _, living = _load(tmp_script, "2.5", *_three(transition="depthfade", living=True))
    assert not any(text in w.message for w in living)


@pytest.mark.parametrize("name", ["zoomthrough", "depthfade"])
def test_new_transitions_need_2_5(tmp_script: ScriptFactory, name: str) -> None:
    with pytest.raises(ValidationFailed) as failure:
        _load(tmp_script, "2.4", *_three(transition=name))
    assert any('requires schema_version "2.5"' in i.message for i in failure.value.issues.errors)


def test_stagger_follows_incoming_depthfade(
    theme: Theme, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from history_shorts.video import RenderOptions, _clip_cmds

    seen: list[float] = []
    original = ffmpeg.living_clip_cmd

    def spy(*args: Any, **kwargs: Any) -> list[str]:
        seen.append(kwargs["stagger"])
        return original(*args, **kwargs)

    monkeypatch.setattr(ffmpeg, "living_clip_cmd", spy)
    opts = RenderOptions(
        out=tmp_path / "o.mp4",
        music=None,
        transitions=("cut", "depthfade", "fade"),
        living=(_clip(), _clip(), _clip()),
        motions=("none",) * 3,
    )
    pngs = [tmp_path / f"{k}.png" for k in range(3)]
    clips = [tmp_path / f"{k}.mp4" for k in range(3)]
    _clip_cmds(INFO, pngs, [2.0] * 3, theme, opts, clips)
    assert seen == [0.0, 0.5, 0.0]


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_duration_unchanged(tmp_path: Path) -> None:
    slides: list[dict[str, Any]] = [{"title": t, "duration": 2} for t in "ABC"]
    slides[1]["transition"] = "zoomthrough"
    slides[2]["transition"] = "depthfade"
    data = {"schema_version": "2.5", "title": "T", "sources": ["S"], "slides": slides}
    script = tmp_path / "script.json"
    script.write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "out.mp4"
    assert main(["render", "--script", str(script), "--out", str(out)]) == 0
    assert probe(ffmpeg.find_ffmpeg(), out).duration == pytest.approx(6.0, abs=0.1)
