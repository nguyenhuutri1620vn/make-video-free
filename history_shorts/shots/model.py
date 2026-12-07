"""Frozen records of an animated shot (M14, schema 2.6): actors, camera, moves, transition.

Import direction: this module sits below ``script_config`` (which stores ``Move`` on a slide
and ``Shot`` on a script), so it imports only ``scene_config`` and, for typing, the ``Ease``
name. It never imports ``script_config`` or ``config``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from history_shorts.scene_config import Depth, LayerScene, TemplateScene

if TYPE_CHECKING:  # runtime import would close a cycle: easing -> config -> script_config
    from history_shorts.shots.easing import Ease

CAMERA = "camera"  # the actor id of the camera in a move
CAMERA_HOME: tuple[float, float] = (540.0, 720.0)  # centre of the canvas: the view at zoom 1
TEMPLATE_LAYER = -1  # ``ActorSpec.layer_index`` of a character in a template scene

PathKind = Literal["line", "arc"]
ActorKind = Literal["layer", "part", "character"]
TransitionKind = Literal["cut", "dissolve", "match", "follow"]
Direction = Literal["left", "right", "up", "down"]


def _empty() -> Mapping[str, float]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class Transform:
    """Where an actor is: position, rotation (degrees), scale, opacity, mirror (1 or -1).
    ``squash`` (0..1) narrows the actor horizontally while it turns (``characters.walk``)."""

    x: float
    y: float
    rotate: float = 0.0
    scale: float = 1.0
    opacity: float = 1.0
    mirror: int = 1
    squash: float = 1.0


@dataclass(frozen=True, slots=True)
class Move:
    """One timeline entry of a slide; ``at`` is seconds after the slide start.

    ``to`` holds absolute target values of ``x y rotate scale opacity mirror``; ``param``
    drives a layer's own animatable parameters. ``action`` (a character action),
    ``walk_to`` and ``follow`` (camera only) are alternatives to ``to``.
    """

    actor: str
    at: float
    dur: float
    ease: Ease
    to: Mapping[str, float] = field(default_factory=_empty)
    param: Mapping[str, float] = field(default_factory=_empty)
    path: PathKind = "line"
    bend: float = 0.0
    action: str | None = None
    walk_to: tuple[float, float] | None = None
    follow: str | None = None


@dataclass(frozen=True, slots=True)
class ActorSpec:
    """Something a move can address. ``layer_index`` is the scene layer (``TEMPLATE_LAYER``
    for a template character); ``part`` names a part of that layer's artwork."""

    id: str
    kind: ActorKind
    layer_index: int
    part: str | None
    rest: Transform
    depth: Depth


@dataclass(frozen=True, slots=True)
class CameraView:
    zoom: float = 1.0
    center: tuple[float, float] = CAMERA_HOME


@dataclass(frozen=True, slots=True)
class ShotTransition:
    """How a shot enters from the previous one. ``match`` joins ``from_actor`` of the
    previous shot to ``to_actor`` of this one; ``follow`` carries on in ``direction``."""

    kind: TransitionKind = "cut"
    from_actor: str | None = None
    to_actor: str | None = None
    direction: Direction | None = None


@dataclass(frozen=True, slots=True)
class Shot:
    id: str
    scene: LayerScene | TemplateScene
    actors: tuple[ActorSpec, ...] = ()
    camera: CameraView = field(default_factory=CameraView)
    transition: ShotTransition = field(default_factory=ShotTransition)
    living: bool = False
    particles: tuple[str, ...] = ()
    auto_sfx: bool = True
