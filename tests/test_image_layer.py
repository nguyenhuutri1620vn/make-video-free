"""M13: drawing image planes on still slides (``fill`` and ``frame`` modes)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from PIL import Image

from history_shorts.compose import SlideContext, render_slide
from history_shorts.config import ImageSpec, Theme, load_script, load_theme
from history_shorts.image_load import load_image
from history_shorts.layout import REGIONS
from history_shorts.render import scene_expander
from history_shorts.scene import LAYER_DRAWERS, image
from history_shorts.scene_config import ImagePlaneLayer

VISUAL = REGIONS["visual"]
Pixels = npt.NDArray[np.int16]


def _write_script(folder: Path, layer: dict[str, Any]) -> Path:
    data = {
        "schema_version": "2.5",
        "title": "Test",
        "sources": ["Nguồn thử nghiệm"],
        "slides": [{"title": "A", "scene": {"layers": [layer]}}],
    }
    path = folder / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _render(folder: Path, layer: dict[str, Any], theme: Theme) -> Pixels:
    """The still slide (the ``render --preview`` path) as int16 RGB."""
    script, _ = load_script(_write_script(folder, layer))
    style, draw_scene = scene_expander(script.slides[0], theme)
    ctx = SlideContext(script, theme, 0, style, draw_scene, debug_safe_zone=False)
    return np.asarray(render_slide(ctx), dtype=np.int16)


def _layer(file: str, **extra: Any) -> dict[str, Any]:
    return {"type": "image", "file": file, "kind": "illustration", **extra}


def _plane(path: Path, fit: Any = "fill") -> ImagePlaneLayer:
    return ImagePlaneLayer(path, "illustration", fit, (0.5, 0.5), "mid", True, "")


def _close(pixel: Pixels, rgb: tuple[int, int, int], tol: int) -> bool:
    return bool(np.max(np.abs(pixel - np.asarray(rgb))) <= tol)


def test_drawer_registered() -> None:
    assert LAYER_DRAWERS[ImagePlaneLayer] is image.draw_image


def test_theme_image_defaults(theme: Theme) -> None:
    assert theme.image == ImageSpec()
    spec = theme.image
    assert (spec.label, spec.caption_size, spec.caption_color) == ("Ảnh minh hoạ", 22, "gold_lt")
    assert (spec.caption_alpha, spec.frame_margin, spec.frame_width) == (0.85, 60, 6)
    assert (spec.frame_gap, spec.frame_color, spec.feather_px) == (8, "gold", 28)


def test_theme_image_override_and_palette_check(tmp_theme: Any) -> None:
    from history_shorts.errors import ValidationFailed

    spec = load_theme(tmp_theme(extra={"image": {"frame_width": 4, "label": "Ảnh"}}))[0].image
    assert (spec.frame_width, spec.label, spec.feather_px) == (4, "Ảnh", 28)
    with pytest.raises(ValidationFailed) as exc:
        load_theme(tmp_theme(extra={"image": {"frame_color": "nope"}}))
    assert any(i.path == "image.frame_color" for i in exc.value.issues.items)


def test_fill_covers_visual_region(tmp_path: Path, theme: Theme) -> None:
    Image.new("RGB", (1200, 1000), (200, 40, 40)).save(tmp_path / "a.png")
    out = _render(tmp_path, _layer("a.png"), theme)
    assert _close(out[720, 540], (200, 40, 40), 12), out[720, 540]
    assert not _close(out[200, 540], (200, 40, 40), 12), out[200, 540]


def _halves(path: Path) -> None:
    arr = np.zeros((1000, 3000, 3), dtype=np.uint8)
    arr[:, :1500] = (220, 20, 20)
    arr[:, 1500:] = (20, 20, 220)
    Image.fromarray(arr).save(path)


@pytest.mark.parametrize(("u", "want"), [(0.0, (220, 20, 20)), (1.0, (20, 20, 220))])
def test_fill_focus_moves_crop(
    tmp_path: Path, theme: Theme, u: float, want: tuple[int, int, int]
) -> None:
    _halves(tmp_path / "a.png")
    out = _render(tmp_path, _layer("a.png", focus=[u, 0.5]), theme)
    assert _close(out[720, 540], want, 15), out[720, 540]


def test_fill_feathers_top_and_bottom(tmp_path: Path, theme: Theme) -> None:
    Image.new("RGB", (1200, 1000), (200, 40, 40)).save(tmp_path / "a.png")
    rgba, box = image.plane_rgba(_plane(tmp_path / "a.png"), theme.image)
    assert box == VISUAL
    feather = theme.image.feather_px
    alpha = rgba[..., 3]
    assert alpha[0].max() < 0.2
    assert alpha[feather].min() >= 0.99
    assert alpha[-1].max() < 0.2
    assert alpha[-1 - feather].min() >= 0.99


def test_frame_contains_photo_inside_gold_frame(tmp_path: Path, theme: Theme) -> None:
    Image.new("RGB", (1600, 900), (120, 90, 60)).save(tmp_path / "a.png")
    spec = theme.image
    box = image.image_box(_plane(tmp_path / "a.png", fit="frame"), spec)
    m = spec.frame_margin
    inner = type(VISUAL)(VISUAL.x0 + m, VISUAL.y0 + m, VISUAL.x1 - m, VISUAL.y1 - m)
    assert box.inside(inner)
    assert abs(box.height - box.width * 900 / 1600) <= 1  # aspect ratio kept
    out = _render(tmp_path, _layer("a.png", fit="frame"), theme)
    # the centre of the outer (thick) line, half way down the left side
    x = int(box.x0 - spec.frame_width / 3 - spec.frame_gap - spec.frame_width / 2)
    y = int((box.y0 + box.y1) / 2)
    assert _close(out[y, x], theme.palette["gold"], 30), out[y, x]
    assert _close(out[y, int(box.x0) + 10], (120, 90, 60), 12)


def _gradient(size: tuple[int, int]) -> npt.NDArray[np.uint8]:
    w, h = size
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    return np.stack([60 + 150 * xs / w, 40 + 160 * ys / h, 200 - 120 * xs / w], axis=-1).astype(
        np.uint8
    )


def test_planes_composite_equals_flat(tmp_path: Path, theme: Theme) -> None:
    size = (1300, 1100)
    rgb = _gradient(size)
    Image.fromarray(rgb).save(tmp_path / "flat.png")
    third = size[1] // 3
    for name, rows in (("far", slice(0, None)), ("mid", slice(third, 2 * third))):
        rgba = np.zeros((size[1], size[0], 4), dtype=np.uint8)
        rgba[rows, :, :3] = rgb[rows]
        rgba[rows, :, 3] = 255
        Image.fromarray(rgba, "RGBA").save(tmp_path / f"{name}.png")
    near = np.zeros((size[1], size[0], 4), dtype=np.uint8)
    near[2 * third :, :, :3] = rgb[2 * third :]
    near[2 * third :, :, 3] = 255
    Image.fromarray(near, "RGBA").save(tmp_path / "near.png")
    planes = {"far": "far.png", "mid": "mid.png", "near": "near.png"}
    flat = _render(tmp_path, _layer("flat.png"), theme)
    stacked = _render(tmp_path, _layer("flat.png", planes=planes), theme)
    # Stacked planes are each feathered, so inside the top and bottom feather bands an
    # overlap of two planes is more opaque than the flat file; compare outside them.
    f = theme.image.feather_px
    y0, y1 = int(VISUAL.y0) + f, int(VISUAL.y1) - f
    assert np.max(np.abs(stacked[y0:y1] - flat[y0:y1])) <= 2
    assert np.max(np.abs(stacked[: int(VISUAL.y0)] - flat[: int(VISUAL.y0)])) <= 2
    assert np.max(np.abs(stacked[int(VISUAL.y1) :] - flat[int(VISUAL.y1) :])) <= 2


@pytest.mark.parametrize("mode", ["L", "P", "CMYK", "RGBA"])
def test_image_modes_load(tmp_path: Path, mode: str) -> None:
    ext = "jpg" if mode == "CMYK" else "png"
    path = tmp_path / f"a_{mode}.{ext}"
    Image.new("RGB", (64, 48), (200, 100, 50)).convert(mode).save(path)
    arr = load_image(path)
    assert arr.shape == (48, 64, 4)
    assert arr.dtype == np.float32
    assert float(arr.min()) >= 0.0 and float(arr.max()) <= 1.0
    assert float(arr[..., 3].min()) == 1.0


def test_large_image_downscaled_once(tmp_path: Path) -> None:
    path = tmp_path / "big.png"
    Image.new("RGB", (6000, 4000), (10, 20, 30)).save(path)
    first = load_image(path)
    assert max(first.shape[:2]) == 2400
    assert first.shape[:2] == (1600, 2400)
    assert load_image(path) is first
