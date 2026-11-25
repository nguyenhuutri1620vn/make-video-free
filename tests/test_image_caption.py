"""M13: the photo credit and the AI-illustration label, printed in the fixed chrome."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from PIL import Image

from history_shorts import chrome
from history_shorts.compose import SlideContext, render_slide
from history_shorts.config import Theme, load_script
from history_shorts.layout import REGIONS
from history_shorts.living.depth import scene_layers
from history_shorts.living.planes import build_stack
from history_shorts.render import scene_expander

VISUAL = REGIONS["visual"]
CORNER_W, CORNER_H = 400, 60
Pixels = npt.NDArray[np.int16]


def _png(path: Path) -> None:
    Image.new("RGB", (900, 1200), (40, 90, 60)).save(path)


def _script(tmp_path: Path, layer: dict[str, Any] | None, version: str = "2.5") -> Any:
    _png(tmp_path / "a.png")
    scene = {"layers": [layer]} if layer else None
    slide: dict[str, Any] = {"title": "A"}
    if scene:
        slide["scene"] = scene
    data = {"schema_version": version, "title": "T", "sources": ["N"], "slides": [slide]}
    path = tmp_path / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    script, _ = load_script(path)
    return script


def _illustration(**extra: Any) -> dict[str, Any]:
    return {"type": "image", "file": "a.png", "kind": "illustration", **extra}


def _photo(credit: str = "Ảnh: Bảo tàng") -> dict[str, Any]:
    return {"type": "image", "file": "a.png", "kind": "photo", "credit": credit}


def _ctx(script: Any, theme: Theme) -> SlideContext:
    style, draw = scene_expander(script.slides[0], theme)
    return SlideContext(script, theme, 0, style, draw, False, None)


def _corner(pixels: Pixels) -> Pixels:
    x1, y1 = round(VISUAL.x1), round(VISUAL.y1)
    return pixels[y1 - CORNER_H : y1, x1 - CORNER_W : x1]


def test_illustration_always_labelled(
    tmp_path: Path, theme: Theme, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _script(tmp_path, _illustration(fit="fill"))
    assert chrome.caption_text(script.slides[0], theme) == theme.image.label
    labelled = np.asarray(render_slide(_ctx(script, theme)), dtype=np.int16)
    monkeypatch.setattr(chrome, "caption_text", lambda slide, th: "")
    plain = np.asarray(render_slide(_ctx(script, theme)), dtype=np.int16)
    assert np.any(_corner(labelled) != _corner(plain))


def test_illustration_credit_follows_label(tmp_path: Path, theme: Theme) -> None:
    script = _script(tmp_path, _illustration(credit="Minh hoạ: X"))
    assert chrome.caption_text(script.slides[0], theme) == f"{theme.image.label} · Minh hoạ: X"


def test_photo_caption_is_credit(tmp_path: Path, theme: Theme) -> None:
    script = _script(tmp_path, _photo())
    assert chrome.caption_text(script.slides[0], theme) == "Ảnh: Bảo tàng"


def test_caption_static_on_living(
    tmp_path: Path, theme: Theme, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _script(tmp_path, _illustration(fit="fill"))
    ctx = _ctx(script, theme)
    layers, depths = scene_layers(script.slides[0], theme)
    stack = build_stack(ctx, layers, depths)
    monkeypatch.setattr(chrome, "caption_text", lambda slide, th: "")
    bare = build_stack(ctx, layers, depths)
    x1, y1 = round(VISUAL.x1), round(VISUAL.y1)
    region = (slice(y1 - CORNER_H, y1), slice(x1 - CORNER_W, x1))
    # the caption pixels sit in the chrome plane ...
    assert float(stack.top.chrome[region][..., 3].max()) > 0
    assert float(bare.top.chrome[region][..., 3].max()) == 0
    # ... and every moving or scene plane is the same with or without it
    assert len(stack.scene) == len(bare.scene)
    for with_caption, without in zip(stack.scene, bare.scene, strict=True):
        assert type(with_caption) is type(without)
        assert np.array_equal(with_caption.rgba, without.rgba)  # type: ignore[union-attr]


def test_no_image_no_caption(tmp_path: Path, theme: Theme, monkeypatch: pytest.MonkeyPatch) -> None:
    script = _script(tmp_path, None, version="2.4")
    assert chrome.caption_text(script.slides[0], theme) == ""
    ctx = _ctx(script, theme)
    layers, depths = scene_layers(script.slides[0], theme)
    before = build_stack(ctx, layers, depths).top.chrome
    monkeypatch.setattr(chrome, "draw_image_caption", lambda *a, **k: pytest.fail("called"))
    after = build_stack(ctx, layers, depths).top.chrome
    assert np.array_equal(before, after)
