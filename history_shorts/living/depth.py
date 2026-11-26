"""Which plane (far, mid, near) each scene layer of a living slide belongs to."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Final

from history_shorts.config import Script, Slide, Theme
from history_shorts.errors import Issue, ValidationFailed
from history_shorts.scene.templates import expand
from history_shorts.scene_config import (
    PLANE_KEY,
    ArrowheadsLayer,
    ArtworkLayer,
    BambooVillageLayer,
    BannersLayer,
    BirdsLayer,
    BoatLayer,
    CharactersLayer,
    CitadelLayer,
    CloudsLayer,
    CrossbowLayer,
    Depth,
    DigSiteLayer,
    DrumLayer,
    ElephantLayer,
    ExcavationLayer,
    FallenFlagsLayer,
    FurnaceLayer,
    GongLayer,
    GroundLayer,
    HillsLayer,
    HorseLayer,
    ImagePlaneLayer,
    LanternsLayer,
    Layer,
    LayerScene,
    LonePathLayer,
    LotusLayer,
    MapLayer,
    MouldLayer,
    MountainsLayer,
    PeaksLayer,
    PlinthLayer,
    RegaliaLayer,
    RiverLayer,
    SailBoatLayer,
    ScrollLayer,
    StiltHouseLayer,
    SunLayer,
    TabletLayer,
    TempleLayer,
    TurtleLayer,
)

ORDER: Final[Mapping[str, int]] = MappingProxyType({"far": 0, "mid": 1, "near": 2})
LEVELS: Final[tuple[Depth, Depth, Depth]] = ("far", "mid", "near")

DEFAULT_DEPTH: Final[Mapping[type, Depth]] = MappingProxyType(
    {
        SunLayer: "far",
        CloudsLayer: "far",
        MountainsLayer: "far",
        PeaksLayer: "far",
        HillsLayer: "mid",
        RiverLayer: "mid",
        CitadelLayer: "mid",
        TempleLayer: "mid",
        BambooVillageLayer: "mid",
        StiltHouseLayer: "mid",
        MapLayer: "mid",
        BoatLayer: "mid",
        SailBoatLayer: "mid",
        ElephantLayer: "mid",
        HorseLayer: "mid",
        LonePathLayer: "mid",
        BannersLayer: "mid",
        BirdsLayer: "far",
        GroundLayer: "mid",
        CharactersLayer: "near",
        LotusLayer: "near",
        DrumLayer: "near",
        GongLayer: "near",
        ScrollLayer: "near",
        RegaliaLayer: "near",
        FallenFlagsLayer: "near",
        LanternsLayer: "near",
        TabletLayer: "near",
        FurnaceLayer: "mid",
        PlinthLayer: "mid",
        ArtworkLayer: "mid",  # the file's own plane wins in scene_layers
        ArrowheadsLayer: "mid",
        MouldLayer: "mid",
        DigSiteLayer: "mid",
        CrossbowLayer: "mid",
        TurtleLayer: "mid",
        ExcavationLayer: "mid",
        ImagePlaneLayer: "mid",  # resolve_images always sets its plane in scene.depths
    }
)


def effective_depths(
    layers: Sequence[Layer], overrides: Sequence[Depth | None]
) -> tuple[tuple[Depth, ...], tuple[int, ...]]:
    """Each layer's plane, never nearer-to-farther down the list, so the living stack keeps
    the still slide's drawing order. Also returns the indices whose plane was raised.

    Characters standing ``on`` an earlier boat take that boat's plane (M10), so the camera
    moves them with its hull."""
    depths: list[Depth] = []
    raised: list[int] = []
    floor = 0
    for index, layer in enumerate(layers):
        override = overrides[index] if index < len(overrides) else None
        wanted = override or carrier_depth(layer, depths) or DEFAULT_DEPTH[type(layer)]
        level = max(ORDER[wanted], floor)
        if level > ORDER[wanted]:
            raised.append(index)
        floor = level
        depths.append(LEVELS[level])
    return tuple(depths), tuple(raised)


def carrier_depth(layer: Layer, earlier: Sequence[Depth]) -> Depth | None:
    """The plane of the earlier layer a characters layer's riders stand ``on``, if any."""
    if not isinstance(layer, CharactersLayer):
        return None
    carrier = next((c.on for c in layer.items if c.on is not None), None)
    return earlier[carrier] if carrier is not None and carrier < len(earlier) else None


def scene_layers(
    slide: Slide, theme: Theme, script_dir: Path | None = None
) -> tuple[tuple[Layer, ...], tuple[Depth, ...]]:
    """A slide's scene layers (templates expanded) and their effective planes; artwork
    resolves in ``script_dir/artwork`` before the theme library (M14)."""
    if slide.scene is None:
        return (), ()
    layers = expand(slide.scene, theme).layers
    overrides = slide.scene.depths if isinstance(slide.scene, LayerScene) else ()
    planes = artwork_planes(layers, overrides, theme, script_dir)
    return layers, effective_depths(layers, planes)[0]


def artwork_planes(
    layers: Sequence[Layer],
    overrides: Sequence[Depth | None],
    theme: Theme,
    script_dir: Path | None = None,
) -> list[Depth | None]:
    """``overrides`` with each artwork layer's file plane where the script gives none."""
    from history_shorts.artwork.load import artwork_library  # artwork imports scene config

    library = artwork_library(theme, script_dir)
    out: list[Depth | None] = [
        overrides[k] if k < len(overrides) else None for k in range(len(layers))
    ]
    for k, layer in enumerate(layers):
        if isinstance(layer, ArtworkLayer) and out[k] is None:
            try:
                out[k] = library.get(layer.name, theme.palette).plane
            except (OSError, ValidationFailed):
                pass  # reported by validation
    return out


def depth_warnings(script: Script) -> list[Issue]:
    """A warning for every layer of a living slide whose plane had to be raised (RF-3)."""
    issues: list[Issue] = []
    for index, slide in enumerate(script.slides):
        if not slide.living or not isinstance(slide.scene, LayerScene):
            continue
        layers = slide.scene.layers
        depths, raised = effective_depths(layers, slide.scene.depths)
        for k in raised:
            wanted = (slide.scene.depths[k] if k < len(slide.scene.depths) else None) or (
                DEFAULT_DEPTH[type(layers[k])]
            )
            where = f"slides[{index}].scene.layers[{k}].{PLANE_KEY}"
            message = f"plane raised from {wanted} to {depths[k]} to keep the drawing order"
            issues.append(Issue(script.path.name, where, message, "warning"))
    return issues
