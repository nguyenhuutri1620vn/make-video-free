"""M13 (2.5): mist, smoke, rain and light-ray particles, and a slide's particle pairs."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from history_shorts.compose import SlideContext, rng_for
from history_shorts.config import LivingSpec, load_script
from history_shorts.errors import ValidationFailed
from history_shorts.layout import REGIONS
from history_shorts.living.depth import scene_layers
from history_shorts.living.particles import ALPHA_CEILING, particle_sprite
from history_shorts.living.planes import PARTICLE_KEY, SpritePlane, build_stack
from history_shorts.render import scene_expander
from history_shorts.scene_config import LayerScene

ScriptFactory = Callable[..., Path]
SPEC = LivingSpec()
FRAMES = 30
NEW_KINDS = ("mist", "smoke", "rain", "light_rays")
CEILINGS = {"mist": 0.25, "smoke": 0.3, "rain": 0.35, "light_rays": 0.18}


def _parse(tmp_script: ScriptFactory, version: str, value: object) -> Any:
    path = tmp_script(
        slides=[{"title": "A", "living": True, "particles": value}],
        extra={"schema_version": version},
    )
    return load_script(path)[0].slides[0].particles


def _errors(tmp_script: ScriptFactory, version: str, value: object) -> list[str]:
    with pytest.raises(ValidationFailed) as exc:
        _parse(tmp_script, version, value)
    return [i.message for i in exc.value.issues.errors]


def test_particles_accept_pair(tmp_script: ScriptFactory) -> None:
    assert _parse(tmp_script, "2.5", ["mist", "embers"]) == ("mist", "embers")
    assert _parse(tmp_script, "2.5", "dust") == ("dust",)
    assert _parse(tmp_script, "2.5", "none") == ()
    assert _parse(tmp_script, "2.2", "dust") == ("dust",)
    assert _errors(tmp_script, "2.5", ["mist", "embers", "dust"])
    assert _errors(tmp_script, "2.5", ["mist", "mist"])
    assert _errors(tmp_script, "2.5", ["mist", "none"])
    assert _errors(tmp_script, "2.5", "fog")


@pytest.mark.parametrize("value", ["mist", "rain", ["dust", "embers"]])
def test_new_names_and_arrays_need_25(tmp_script: ScriptFactory, value: object) -> None:
    assert any('requires schema_version "2.5"' in m for m in _errors(tmp_script, "2.4", value))


def _stack(theme: Any, particles: tuple[str, ...]) -> tuple[Any, Any]:
    script = load_script(Path("examples/hai_ba_trung/script.json"))[0]
    slide = next(
        s
        for s in script.slides
        if isinstance(s.scene, LayerScene)
        and any(type(x).__name__ in ("BoatLayer", "RiverLayer") for x in s.scene.layers)
    )
    slide = dataclasses.replace(slide, living=True, particles=particles)
    script = dataclasses.replace(script, slides=(slide,))
    style, draw = scene_expander(slide, theme)
    ctx = SlideContext(script, theme, 0, style, draw, False, None)
    layers, depths = scene_layers(slide, theme)
    return build_stack(ctx, layers, depths, animated=True), ctx


def test_old_particle_values_same_plane(theme: Any) -> None:
    stack, ctx = _stack(theme, ("dust",))
    last = stack.scene[-1]
    rng = rng_for(ctx.style.seed, ctx.slide_index, PARTICLE_KEY)
    want = particle_sprite("dust", SPEC, theme.palette, rng, last.frames // 4, REGIONS["visual"])
    assert isinstance(last, SpritePlane) and last.frames == want.frames
    assert np.array_equal(last.frame(0.37), want.frame(0.37))


def test_two_kinds_two_sprites(theme: Any) -> None:
    one, ctx = _stack(theme, ("mist",))
    two, _ = _stack(theme, ("mist", "embers"))
    assert len(two.scene) == len(one.scene) + 1
    first, second = two.scene[-2], two.scene[-1]
    assert isinstance(first, SpritePlane) and isinstance(second, SpritePlane)
    assert np.array_equal(first.frame(0.3), one.scene[-1].frame(0.3))  # key 998 for the first
    frames = first.frames // 4
    rng = rng_for(ctx.style.seed, ctx.slide_index, PARTICLE_KEY + 1)
    want = particle_sprite("embers", SPEC, theme.palette, rng, frames, REGIONS["visual"])
    assert np.array_equal(second.frame(0.3), want.frame(0.3))
    other = rng_for(ctx.style.seed, ctx.slide_index, PARTICLE_KEY)
    wrong = particle_sprite("embers", SPEC, theme.palette, other, frames, REGIONS["visual"])
    assert not np.array_equal(second.frame(0.3), wrong.frame(0.3))


@pytest.mark.parametrize("kind", NEW_KINDS)
def test_new_kinds_loop_and_deterministic(kind: str, theme: Any) -> None:
    region = REGIONS["visual"]

    def make(seed: int) -> SpritePlane:
        return particle_sprite(
            kind, SPEC, theme.palette, np.random.default_rng(seed), FRAMES, region
        )

    sprite = make(7)
    assert np.allclose(sprite.frame(0.0), sprite.frame(1.0), atol=1e-5)
    for p in (0.0, 0.31, 0.77):
        frame = sprite.frame(p)
        assert frame.shape == (*sprite.size, 4)
        assert 0 < frame[..., 3].max() <= CEILINGS[kind] + 1e-4
        assert np.array_equal(frame, make(7).frame(p))
    assert ALPHA_CEILING[kind] <= CEILINGS[kind]
    assert not np.array_equal(sprite.frame(0.31), make(8).frame(0.31))
    assert not np.array_equal(sprite.frame(0.0), sprite.frame(0.5))  # it moves
