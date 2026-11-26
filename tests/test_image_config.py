"""M13: the ``image`` layer contract (schema 2.5), file resolution and plane expansion."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from history_shorts.config import Script, load_script
from history_shorts.errors import Issue, ValidationFailed
from history_shorts.image_config import slide_images
from history_shorts.living.depth import depth_warnings
from history_shorts.scene_config import ImagePlaneLayer, LayerScene
from history_shorts.script_config import (
    IMAGE_LEVEL,
    IMAGE_SCHEMA_VERSION,
    SCHEMA_LEVELS,
    SUPPORTED_SCHEMA_VERSIONS,
)

SIZE = (1024, 1280)


def _png(path: Path, size: tuple[int, int] = SIZE) -> Path:
    """Write an RGB PNG of ``size`` at ``path`` (parent folders created)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (120, 80, 40)).save(path)
    return path


def _write(folder: Path, layers: list[dict[str, Any]], version: str = "2.5", **slide: Any) -> Path:
    data = {
        "schema_version": version,
        "title": "Test",
        "sources": ["Nguồn thử nghiệm"],
        "slides": [{"title": "A", "scene": {"layers": layers}, **slide}],
    }
    path = folder / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _load(
    folder: Path, layers: list[dict[str, Any]], version: str = "2.5", **slide: Any
) -> tuple[Script, list[Issue]]:
    return load_script(_write(folder, layers, version, **slide))


def _errors(
    folder: Path, layers: list[dict[str, Any]], version: str = "2.5", **slide: Any
) -> list[Issue]:
    with pytest.raises(ValidationFailed) as exc:
        _load(folder, layers, version, **slide)
    return [i for i in exc.value.issues.items if i.severity == "error"]


def _has(issues: list[Issue], path: str, text: str) -> bool:
    return any(i.path.endswith(path) and text in i.message for i in issues)


def _illustration(**extra: Any) -> dict[str, Any]:
    return {"type": "image", "file": "a.png", "kind": "illustration", **extra}


def _planes(tmp_path: Path, near_size: tuple[int, int] = SIZE) -> dict[str, str]:
    _png(tmp_path / "far.png")
    _png(tmp_path / "mid.png")
    _png(tmp_path / "near.png", near_size)
    return {"far": "far.png", "mid": "mid.png", "near": "near.png"}


def _scene(script: Script) -> LayerScene:
    scene = script.slides[0].scene
    assert isinstance(scene, LayerScene)
    return scene


def test_version() -> None:
    assert IMAGE_SCHEMA_VERSION == "2.5" and SUPPORTED_SCHEMA_VERSIONS[-1] == "2.5"
    assert SCHEMA_LEVELS[IMAGE_SCHEMA_VERSION] == IMAGE_LEVEL == 5


def test_image_requires_schema_25(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    errors = _errors(tmp_path, [_illustration()], "2.4")
    assert _has(errors, "slides[0].scene.layers[0].type", 'requires schema_version "2.5"'), errors


def test_image_without_planes_expands_to_one_mid_plane(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    script, _ = _load(tmp_path, [_illustration()])
    scene = _scene(script)
    assert len(scene.layers) == 1
    (layer,) = scene.layers
    assert isinstance(layer, ImagePlaneLayer)
    assert layer.depth == "mid"
    assert layer.file == (tmp_path / "a.png").resolve()
    assert layer.first and layer.caption == ""  # no credit given
    assert scene.depths == ("mid",)
    assert slide_images(script.slides[0]) == (layer,)


def test_image_with_planes_expands_far_mid_near(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    script, _ = _load(tmp_path, [_illustration(planes=_planes(tmp_path))])
    scene = _scene(script)
    assert len(scene.layers) == 3
    assert scene.depths == ("far", "mid", "near")
    for layer, depth in zip(scene.layers, ("far", "mid", "near"), strict=True):
        assert isinstance(layer, ImagePlaneLayer)
        assert layer.depth == depth
        assert layer.file == (tmp_path / f"{depth}.png").resolve()
        assert layer.first is (depth == "far")


def test_image_file_resolves_relative_and_unicode(tmp_path: Path) -> None:
    folder = tmp_path / "kịch bản"
    folder.mkdir()
    image = _png(tmp_path / "ảnh dữ liệu" / "trống đồng.png")
    name = "../ảnh dữ liệu/trống đồng.png"
    script, _ = _load(folder, [_illustration(file=name)])
    (layer,) = _scene(script).layers
    assert isinstance(layer, ImagePlaneLayer)
    assert layer.file == image.resolve()

    missing = (folder / "../ảnh dữ liệu/không có.png").resolve()
    errors = _errors(folder, [_illustration(file="../ảnh dữ liệu/không có.png")])
    assert _has(errors, "layers[0].file", str(missing)), errors


def test_planes_size_mismatch_is_error(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    planes = _planes(tmp_path, (SIZE[0] - 10, SIZE[1]))
    errors = _errors(tmp_path, [_illustration(planes=planes)])
    assert _has(errors, "slides[0].scene.layers[0].planes.near", ""), errors
    assert not _has(errors, "planes.far", ""), errors


def test_planes_require_fill(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    layer = _illustration(fit="frame", planes=_planes(tmp_path))
    errors = _errors(tmp_path, [layer])
    assert _has(errors, "layers[0].planes", 'planes need fit "fill"'), errors


def test_photo_requires_credit(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    photo = {"type": "image", "file": "a.png", "kind": "photo"}
    assert _has(_errors(tmp_path, [photo]), "layers[0].credit", ""), "missing credit"
    long = {**photo, "credit": "x" * 81}
    assert _has(_errors(tmp_path, [long]), "layers[0].credit", "80"), "long credit"
    script, _ = _load(tmp_path, [{**photo, "credit": "Ảnh: Bảo tàng"}])
    (layer,) = _scene(script).layers
    assert isinstance(layer, ImagePlaneLayer)
    assert layer.caption == "Ảnh: Bảo tàng"


def test_illustration_with_claim_is_error(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    errors = _errors(tmp_path, [_illustration()], claim=True, source=0)
    assert any(
        i.path == "slides[0].claim" and i.message == "an AI illustration cannot carry a claim"
        for i in errors
    ), errors


def test_photo_with_claim_is_allowed(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    photo = {"type": "image", "file": "a.png", "kind": "photo", "credit": "Ảnh: X"}
    script, _ = _load(tmp_path, [photo], claim=True, source=0)
    assert script.slides[0].claim


def test_small_image_warns(tmp_path: Path) -> None:
    _png(tmp_path / "a.png", (300, 200))
    _, warnings = _load(tmp_path, [_illustration()])
    assert _has(warnings, "layers[0].file", "short side 200 px < 768 px"), warnings


def test_unreadable_image_is_error(tmp_path: Path) -> None:
    (tmp_path / "a.png").write_bytes(b"not an image")
    errors = _errors(tmp_path, [_illustration()])
    assert _has(errors, "layers[0].file", "not a readable image"), errors


def test_defaults(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    photo = {"type": "image", "file": "a.png", "kind": "photo", "credit": "Ảnh: X"}
    script, _ = _load(tmp_path, [_illustration(), photo])
    first, second = _scene(script).layers
    assert isinstance(first, ImagePlaneLayer) and isinstance(second, ImagePlaneLayer)
    assert (first.fit, second.fit) == ("fill", "frame")
    assert first.focus == second.focus == (0.5, 0.5)
    script, _ = _load(tmp_path, [_illustration(focus=[0.2, 0.75])])
    (layer,) = _scene(script).layers
    assert isinstance(layer, ImagePlaneLayer) and layer.focus == (0.2, 0.75)
    for focus in ([1.2, 0.5], [0.5], "middle"):
        errors = _errors(tmp_path, [_illustration(focus=focus)])
        assert _has(errors, "layers[0].focus", ""), (focus, errors)


@pytest.mark.parametrize(
    ("extra", "where"),
    [
        ({"kind": "painting"}, "kind"),
        ({"fit": "stretch"}, "fit"),
        ({"planes": {"far": "a.png", "mid": "a.png"}}, "planes.near"),
        (
            {"planes": {"far": "a.png", "mid": "a.png", "near": "a.png", "sky": "a.png"}},
            "planes.sky",
        ),
        ({"planes": ["a.png"]}, "planes"),
        ({"plane": "near", "planes": {"far": "a.png", "mid": "a.png", "near": "a.png"}}, "plane"),
    ],
)
def test_shape_errors(tmp_path: Path, extra: dict[str, Any], where: str) -> None:
    _png(tmp_path / "a.png")
    errors = _errors(tmp_path, [_illustration(**extra)])
    assert _has(errors, f"layers[0].{where}", ""), errors


def test_explicit_plane_on_single_image(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    script, _ = _load(tmp_path, [_illustration(plane="far")])
    assert _scene(script).depths == ("far",)


def test_overlay_layers_keep_explicit_plane(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    birds = {"type": "birds", "plane": "near", "items": [{"x": 300, "y": 500}]}
    layers = [_illustration(planes=_planes(tmp_path)), birds]
    script, _ = _load(tmp_path, layers, living=True)
    scene = _scene(script)
    assert scene.depths == ("far", "mid", "near", "near")
    assert depth_warnings(script) == []


def test_scene_without_images_unchanged(tmp_path: Path) -> None:
    birds = {"type": "birds", "items": [{"x": 300, "y": 500}]}
    script, _ = _load(tmp_path, [birds])
    assert _scene(script).depths == ()
    assert slide_images(script.slides[0]) == ()


def _truncate(path: Path) -> Path:
    """Cut a valid image file in half: the header still reads, the pixels do not."""
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])
    return path


def _noisy_png(path: Path, size: tuple[int, int] = SIZE) -> Path:
    """An RGB PNG that does not compress to a few bytes, so half of it misses pixel data."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(0)
    pixels = rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8)
    Image.fromarray(pixels).save(path)
    return path


def test_truncated_image_is_error(tmp_path: Path) -> None:
    _truncate(_noisy_png(tmp_path / "a.png"))
    errors = _errors(tmp_path, [_illustration()])
    assert _has(errors, "layers[0].file", "not a readable image"), errors


def test_truncated_plane_is_error(tmp_path: Path) -> None:
    _noisy_png(tmp_path / "a.png")
    planes = {"far": "far.png", "mid": "mid.png", "near": "near.png"}
    for name in planes.values():
        _noisy_png(tmp_path / name)
    _truncate(tmp_path / "near.png")
    errors = _errors(tmp_path, [_illustration(planes=planes)])
    assert _has(errors, "layers[0].planes.near", "not a readable image"), errors


def test_blank_credit_is_missing(tmp_path: Path) -> None:
    _png(tmp_path / "a.png")
    photo = {"type": "image", "file": "a.png", "kind": "photo", "credit": "   "}
    assert _has(_errors(tmp_path, [photo]), "layers[0].credit", "required for a photo")
    script, _ = _load(tmp_path, [_illustration(credit=" \t ")])
    (layer,) = _scene(script).layers
    assert isinstance(layer, ImagePlaneLayer) and layer.caption == ""
    script, _ = _load(tmp_path, [{**photo, "credit": "  Ảnh: X  "}])
    (layer,) = _scene(script).layers
    assert isinstance(layer, ImagePlaneLayer) and layer.caption == "Ảnh: X"
