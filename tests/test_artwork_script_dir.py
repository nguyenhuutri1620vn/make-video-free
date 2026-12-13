"""M14: artwork files in an ``artwork/`` folder next to the script (AC-57)."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from history_shorts.artwork.load import artwork_library, library_for
from history_shorts.cli import main
from history_shorts.config import load_script
from history_shorts.errors import ValidationFailed
from history_shorts.render import render_slides, scene_expander


def _dagger(theme: Any) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (theme.path.parent / "artwork" / "dagger.json").read_text(encoding="utf-8")
    )
    return data


def _script(folder: Path, name: str, *, artwork: dict[str, dict[str, Any]] | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for stem, body in (artwork or {}).items():
        (folder / "artwork").mkdir(exist_ok=True)
        (folder / "artwork" / f"{stem}.json").write_text(json.dumps(body), encoding="utf-8")
    layer = {"type": "artwork", "name": name, "x": 540, "y": 1100, "scale": 2}
    data = {
        "schema_version": "2.3",
        "title": "Thử",
        "sources": ["Nguồn thử nghiệm"],
        "slides": [{"title": "A", "duration": 15, "scene": {"layers": [layer]}}],
    }
    path = folder / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _validate(script: Path, theme: Any, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(["validate", "--script", str(script), "--theme", str(theme.path)])
    return code, capsys.readouterr().out


def _first_png(script_path: Path, theme: Any, out_dir: Path) -> bytes:
    script, _ = load_script(script_path)
    first = replace(script, slides=script.slides[:1])
    png = render_slides(
        first, theme, out_dir / "v.mp4", debug_safe_zone=False, expand=scene_expander
    )[0]
    return Image.open(png).tobytes()


def test_local_artwork_validates_and_renders(
    tmp_path: Path, theme: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    local = _script(tmp_path / "v", "local_dagger", artwork={"local_dagger": _dagger(theme)})
    code, out = _validate(local, theme, capsys)
    assert code == 0, out
    shipped = _script(tmp_path / "w", "dagger")
    a = _first_png(local, theme, tmp_path / "ra")
    b = _first_png(shipped, theme, tmp_path / "rb")
    assert a == b


def test_local_artwork_resolves_from_script_folder_not_cwd(
    tmp_path: Path, theme: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    local = _script(tmp_path / "v", "local_dagger", artwork={"local_dagger": _dagger(theme)})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    code, out = _validate(local.resolve(), theme, capsys)
    assert code == 0, out
    # a relative script path still resolves against the script's own folder
    monkeypatch.chdir(tmp_path)
    code, out = _validate(Path(os.path.relpath(local, tmp_path)), theme, capsys)
    assert code == 0, out


def test_unknown_local_name_suggests_from_both(
    tmp_path: Path, theme: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    art = {"local_dagger": _dagger(theme)}
    code, out = _validate(_script(tmp_path / "a", "local_dager", artwork=art), theme, capsys)
    assert code == ValidationFailed.exit_code
    assert "did you mean: local_dagger" in out
    code, out = _validate(_script(tmp_path / "b", "dagge", artwork=art), theme, capsys)
    assert code == ValidationFailed.exit_code
    assert "dagger" in out.split("did you mean:")[1]


def test_local_shadowing_theme_is_error(
    tmp_path: Path, theme: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _script(tmp_path / "v", "dagger", artwork={"dagger": _dagger(theme)})
    code, out = _validate(script, theme, capsys)
    assert code == ValidationFailed.exit_code
    assert (
        'slides[0].scene.layers[0].name: artwork "dagger" in the script folder shadows '
        "the theme artwork" in out
    )


def test_local_file_change_is_seen(
    tmp_path: Path, theme: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _script(tmp_path / "v", "local_dagger", artwork={"local_dagger": _dagger(theme)})
    assert _validate(script, theme, capsys)[0] == 0
    bad = _dagger(theme)
    bad["parts"][0]["fill"] = {"color": "nope"}
    bad["title"] = "changed size"  # make sure size differs too
    (script.parent / "artwork" / "local_dagger.json").write_text(json.dumps(bad), encoding="utf-8")
    code, out = _validate(script, theme, capsys)
    assert code == ValidationFailed.exit_code
    assert "artwork/local_dagger.json › parts[0].fill" in out


def test_same_name_two_folders(tmp_path: Path, theme: Any) -> None:
    one, two = _dagger(theme), _dagger(theme)
    one["title"], two["title"] = "Một", "Hai"
    a = _script(tmp_path / "a", "mine", artwork={"mine": one}).parent
    b = _script(tmp_path / "b", "mine", artwork={"mine": two}).parent
    assert artwork_library(theme, a).get("mine", theme.palette).title == "Một"
    assert artwork_library(theme, b).get("mine", theme.palette).title == "Hai"
    assert artwork_library(theme, a).get("mine", theme.palette).title == "Một"


def test_junk_in_artwork_folder_ignored(
    tmp_path: Path, theme: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _script(tmp_path / "v", "local_dagger", artwork={"local_dagger": _dagger(theme)})
    folder = script.parent / "artwork"
    (folder / "Foo.json").write_text("{", encoding="utf-8")
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    (folder / ".tmp").mkdir()
    (folder / ".tmp" / "x.json").write_text("{", encoding="utf-8")
    code, out = _validate(script, theme, capsys)
    assert code == 0, out
    names = artwork_library(theme, script.parent).names()
    assert "local_dagger" in names
    assert not {"Foo", "notes", "x"} & set(names)


def test_no_artwork_folder_is_unchanged(tmp_path: Path, theme: Any) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    lookup = artwork_library(theme, folder)
    assert lookup.names() == library_for(theme).names()
    assert lookup.shadowed() == []
    assert lookup.directories == (library_for(theme).directory,)
    assert artwork_library(theme, None).names() == library_for(theme).names()


def test_local_moving_artwork_redraws_on_living_slide(tmp_path: Path, theme: Any) -> None:
    from history_shorts.living.planes import _is_moving
    from history_shorts.scene import redraws
    from history_shorts.scene_config import ArtworkLayer

    torch = json.loads((theme.path.parent / "artwork" / "torch.json").read_text(encoding="utf-8"))
    folder = _script(tmp_path / "v", "my_torch", artwork={"my_torch": torch}).parent
    layer = ArtworkLayer("my_torch", 540, 1100, 2.0)
    assert redraws(layer, theme, folder)
    assert not redraws(layer, theme)  # not in the theme library
    assert _is_moving(layer, True, True, theme, folder)


def _shot_frame(folder: Path, name: str, theme: Any, artwork: dict[str, Any] | None) -> bytes:
    """First frame of a one-shot 2.6 script whose scene draws artwork ``name``."""
    from history_shorts.shots.encode import bake_spans
    from history_shorts.shots.timeline import build_timeline
    from history_shorts.shots.transitions import LazyShots, frame_at

    folder.mkdir(parents=True, exist_ok=True)
    if artwork:
        (folder / "artwork").mkdir(exist_ok=True)
        for stem, body in artwork.items():
            (folder / "artwork" / f"{stem}.json").write_text(json.dumps(body), encoding="utf-8")
    layer = {"type": "artwork", "name": name, "x": 540, "y": 1100, "scale": 2, "id": "vat"}
    data = {
        "schema_version": "2.6",
        "title": "Thử",
        "sources": ["Nguồn thử nghiệm"],
        "shots": {"s": {"scene": {"layers": [layer]}}},
        "slides": [
            {
                "title": "A",
                "shot": "s",
                "moves": [{"actor": "vat", "at": 0, "for": 0.3, "to": {"x": 500}}],
            }
        ],
    }
    path = folder / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    script, _ = load_script(path)
    spans, issues = build_timeline(script, [0.5], theme.animation, theme.video.fps)
    assert not [i for i in issues if i.severity == "error"], issues
    baked = bake_spans(spans, script, theme, folder / "work")
    return frame_at(LazyShots(baked, spans, theme), spans, 0.0)


def test_local_artwork_draws_in_a_shot(tmp_path: Path, theme: Any) -> None:
    """A 2.6 shot finds the script's own artwork (the shot baker gets the script folder)."""
    local = _shot_frame(tmp_path / "v", "local_dagger", theme, {"local_dagger": _dagger(theme)})
    shipped = _shot_frame(tmp_path / "w", "dagger", theme, None)
    assert local == shipped
