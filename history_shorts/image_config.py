"""``image`` layers (M13, schema 2.5): file resolution and expansion into drawn planes.

``scene_config`` checks an ``image`` layer's shape. Here each one is resolved against the
script folder, its files are decoded once (at reduced size where the format allows it), so
a truncated or corrupt file is reported here and not at render time, and it is replaced by one
``ImagePlaneLayer`` (the whole image, plane ``mid`` unless the layer says otherwise) or by
three (its ``far``, ``mid`` and ``near`` cuts), with ``LayerScene.depths`` set in step.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from PIL import Image

from history_shorts.scene_config import (
    DEPTH_NAMES,
    LAYER_TYPES,
    SOURCE_LAYER_TYPES,
    Depth,
    ImageLayer,
    ImagePlaneLayer,
    Layer,
    LayerScene,
)
from history_shorts.validation import Ctx

if TYPE_CHECKING:
    from history_shorts.script_config import Slide

MIN_SHORT_SIDE: Final = 768  # px; smaller images look soft on a 1080-wide canvas (warning)
SINGLE_PLANE: Final[Depth] = "mid"


DRAFT_SCALE: Final = 8  # JPEG decodes at 1/8 size for the check (DCT scaling, fast)
UNREADABLE: Final = (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError)


def _image_size(ctx: Ctx, path: Path) -> tuple[int, int] | None:
    """The pixel size of a file whose pixels decode, or None (error recorded)."""
    if not path.is_file():
        ctx.error(f"file not found: {path}")
        return None
    try:
        with Image.open(path) as im:
            size = im.size
            im.draft(im.mode, (max(1, size[0] // DRAFT_SCALE), max(1, size[1] // DRAFT_SCALE)))
            im.load()
            return size
    except UNREADABLE:
        ctx.error(f"not a readable image: {path}")
        return None


def _check_size(ctx: Ctx, size: tuple[int, int] | None) -> None:
    if size is not None and min(size) < MIN_SHORT_SIDE:
        ctx.warning(f"short side {min(size)} px < {MIN_SHORT_SIDE} px")


def _planes(
    ctx: Ctx, layer: ImageLayer, depth: Depth | None, base: Path, living: bool
) -> list[ImagePlaneLayer]:
    """The drawn planes of one image layer; ``ctx`` is the layer's path."""
    caption = layer.credit

    def plane(path: Path, plane_depth: Depth, first: bool) -> ImagePlaneLayer:
        return ImagePlaneLayer(
            path, layer.kind, layer.fit, layer.focus, plane_depth, first, caption, living
        )

    path = (base / layer.file).resolve() if layer.file else base
    size = _image_size(ctx.at("file"), path) if layer.file else None
    _check_size(ctx.at("file"), size)
    if layer.planes is None:
        return [plane(path, depth or SINGLE_PLANE, True)]
    out: list[ImagePlaneLayer] = []
    for name in DEPTH_NAMES:
        where = ctx.at("planes").at(name)
        file = layer.planes.get(cast("Depth", name), "")
        plane_path = (base / file).resolve() if file else base
        plane_size = _image_size(where, plane_path) if file else None
        if size is not None and plane_size is not None and plane_size != size:
            where.error(
                f"size {plane_size[0]}×{plane_size[1]} px does not match "
                f"the file's {size[0]}×{size[1]} px"
            )
        out.append(plane(plane_path, cast("Depth", name), not out))
    return out


def resolve_images(
    ctx: Ctx, slide_obj: Mapping[str, Any], scene: LayerScene, base: Path
) -> LayerScene:
    """``scene`` with every ``ImageLayer`` replaced by its ``ImagePlaneLayer``s.

    ``ctx`` is the slide's ``scene`` path and ``slide_obj`` the raw slide, used to map each
    parsed layer back to its JSON index (layers that failed to parse are skipped there too).
    A scene without image layers is returned unchanged.
    """
    if not any(isinstance(layer, ImageLayer) for layer in scene.layers):
        return scene
    indices = _parsed_indices(slide_obj, len(scene.layers))
    living = slide_obj.get("living") is True
    layers: list[Layer] = []
    depths: list[Depth | None] = []
    for k, layer in enumerate(scene.layers):
        depth = scene.depths[k] if k < len(scene.depths) else None
        if not isinstance(layer, ImageLayer):
            layers.append(layer)
            depths.append(depth)
            continue
        expanded = _planes(ctx.at("layers").idx(indices[k]), layer, depth, base, living)
        layers.extend(expanded)
        depths.extend(p.depth for p in expanded)
    return LayerScene(layers=tuple(layers), depths=tuple(depths))


def _parsed_indices(slide_obj: Mapping[str, Any], count: int) -> list[int]:
    """JSON indices of the layers that parsed (objects with a known ``type``)."""
    scene = slide_obj.get("scene")
    raw = scene.get("layers") if isinstance(scene, dict) else None
    known = {*LAYER_TYPES, *SOURCE_LAYER_TYPES}
    found = [
        n
        for n, item in enumerate(raw if isinstance(raw, list) else [])
        if isinstance(item, dict) and isinstance(item.get("type"), str) and item["type"] in known
    ]
    return found if len(found) == count else list(range(count))


def slide_images(slide: Slide) -> tuple[ImagePlaneLayer, ...]:
    """The image plane layers of a slide, in drawing order (empty if none)."""
    if not isinstance(slide.scene, LayerScene):
        return ()
    return tuple(layer for layer in slide.scene.layers if isinstance(layer, ImagePlaneLayer))
