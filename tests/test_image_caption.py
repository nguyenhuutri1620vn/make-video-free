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
from history_shorts.image_config import slide_images
from history_shorts.layout import REGIONS, SAFE_ZONE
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


# --- placement (final review): inside the safe zone and the chrome's inner frame ----------

CANVAS_W, CANVAS_H = 1080, 1920
INNER = chrome.FRAME_INNER_INSET + chrome.FRAME_INNER_WIDTH / 2  # far side of the inner line
LONG_CREDIT = "Ảnh: " + "M" * 75  # 80 characters, far wider than the safe zone


def _inside_limits(x0: float, y0: float, x1: float, y1: float) -> bool:
    """Strictly inside both the safe zone and the chrome's inner frame line."""
    safe = SAFE_ZONE.x0 <= x0 and SAFE_ZONE.y0 <= y0 and x1 <= SAFE_ZONE.x1 and y1 <= SAFE_ZONE.y1
    framed = INNER < x0 and INNER < y0 and x1 < CANVAS_W - INNER and y1 < CANVAS_H - INNER
    return safe and framed


def _ink_box(changed: npt.NDArray[np.bool_]) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(changed)
    assert len(xs), "the caption drew nothing"
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _layer(kind: str, fit: str, credit: str) -> dict[str, Any]:
    if kind == "photo":
        return {**_photo(credit), "fit": fit}
    return _illustration(fit=fit, **({"credit": credit} if credit else {}))


def _slide_script(tmp_path: Path, layer: dict[str, Any], **slide: Any) -> Any:
    _png(tmp_path / "a.png")
    body = {"title": "A", "scene": {"layers": [layer]}, **slide}
    data = {"schema_version": "2.5", "title": "T", "sources": ["N"], "slides": [body]}
    path = tmp_path / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    script, _ = load_script(path)
    return script


CASES = [
    ("illustration", "fill", ""),
    ("illustration", "frame", ""),
    ("photo", "fill", "Ảnh: Bảo tàng"),
    ("photo", "frame", "Wikimedia Commons · CC BY-SA 4.0 · Tác giả Nguyễn Văn A"),
    ("photo", "frame", LONG_CREDIT),
    ("photo", "fill", LONG_CREDIT),
    ("illustration", "fill", LONG_CREDIT),
]


@pytest.mark.parametrize(("kind", "fit", "credit"), CASES)
def test_still_caption_inside_safe_zone_and_frame(
    tmp_path: Path, theme: Theme, monkeypatch: pytest.MonkeyPatch, kind: str, fit: str, credit: str
) -> None:
    script = _slide_script(tmp_path, _layer(kind, fit, credit))
    layout = chrome.caption_layout(script.slides[0], theme)
    assert layout is not None
    assert _inside_limits(layout.box.x0, layout.box.y0, layout.box.x1, layout.box.y1), layout
    if credit == LONG_CREDIT:
        assert layout.text.endswith("…"), layout.text
    with_caption = np.asarray(render_slide(_ctx(script, theme)), dtype=np.int16)
    monkeypatch.setattr(chrome, "caption_text", lambda slide, th: "")
    bare = np.asarray(render_slide(_ctx(script, theme)), dtype=np.int16)
    ink = _ink_box(np.any(with_caption != bare, axis=-1))
    assert _inside_limits(*ink), ink


@pytest.mark.parametrize("text_in", ["none", "fade"])
@pytest.mark.parametrize(("kind", "fit", "credit"), CASES)
def test_living_caption_inside_safe_zone_and_frame(
    tmp_path: Path,
    theme: Theme,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    fit: str,
    credit: str,
    text_in: str,
) -> None:
    layer = _layer(kind, fit, credit)
    script = _slide_script(tmp_path, layer, living=True, motion="pan_left", text_in=text_in)
    ctx = _ctx(script, theme)
    layers, depths = scene_layers(script.slides[0], theme)
    top = build_stack(ctx, layers, depths, animated=False).top.chrome
    monkeypatch.setattr(chrome, "caption_text", lambda slide, th: "")
    bare = build_stack(ctx, layers, depths, animated=False).top.chrome
    ink = _ink_box(np.any(np.abs(top - bare) > 1 / 255, axis=-1))
    assert _inside_limits(*ink), ink


def test_frame_caption_sits_below_the_moving_photo(tmp_path: Path, theme: Theme) -> None:
    from history_shorts.scene.image import frame_layout

    for living in (False, True):
        folder = tmp_path / str(living)
        folder.mkdir()
        motion = "pan_down" if living else "none"
        script = _slide_script(folder, _photo(), living=living, motion=motion)
        image = slide_images(script.slides[0])[0]
        frame = frame_layout(image, theme)
        caption = chrome.caption_layout(script.slides[0], theme)
        assert caption is not None
        # below the outer frame line wherever the plane's motion takes it, on the ground
        assert caption.box.y0 >= frame.reach.y1, (caption.box, frame.reach)
        assert caption.box.x1 <= frame.outer.x1 + 1
        assert caption.box.y1 <= VISUAL.y1


def test_caption_has_dark_backing(tmp_path: Path, theme: Theme, tmp_theme: Any) -> None:
    """A soft dark shadow keeps the label legible on a bright picture (theme-driven)."""
    from dataclasses import replace

    Image.new("RGB", (900, 1200), (245, 245, 240)).save(tmp_path / "w.png")
    layer = {"type": "image", "file": "w.png", "kind": "illustration"}
    data = {"schema_version": "2.5", "title": "T", "sources": ["N"]}
    data["slides"] = [{"title": "A", "scene": {"layers": [layer]}}]  # type: ignore[assignment]
    path = tmp_path / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    script, _ = load_script(path)
    layout = chrome.caption_layout(script.slides[0], theme)
    assert layout is not None
    x0, y0, x1, y1 = (
        round(v) for v in (layout.box.x0, layout.box.y0, layout.box.x1, layout.box.y1)
    )
    lit = np.asarray(render_slide(_ctx(script, theme)), dtype=np.int16)[y0:y1, x0:x1]
    assert int(lit.min()) < 120, int(lit.min())
    plain_theme = replace(theme, image=replace(theme.image, caption_shadow_alpha=0.0))
    plain = np.asarray(render_slide(_ctx(script, plain_theme)), dtype=np.int16)[y0:y1, x0:x1]
    assert int(plain.min()) > int(lit.min()) + 60
