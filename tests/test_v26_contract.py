"""M14: schema 2.6 is supported and 2.0-2.5 scripts parse as before."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from history_shorts.config import load_script
from history_shorts.script_config import (
    SCHEMA_LEVELS,
    SHOT_LEVEL,
    SHOT_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    Slide,
)

EXAMPLES = sorted((Path(__file__).resolve().parents[1] / "examples").glob("*/script.json"))


def test_version() -> None:
    assert SHOT_SCHEMA_VERSION == "2.6" and SHOT_SCHEMA_VERSION in SUPPORTED_SCHEMA_VERSIONS
    assert SCHEMA_LEVELS[SHOT_SCHEMA_VERSION] == SHOT_LEVEL == 6


def test_slide_defaults() -> None:
    fields = {f.name: f for f in dataclasses.fields(Slide)}
    assert fields["shot"].default == "" and fields["moves"].default == ()


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.parent.name)
def test_v25_scripts_parse_unchanged(path: Path) -> None:
    version = json.loads(path.read_text(encoding="utf-8"))["schema_version"]
    if SCHEMA_LEVELS[version] >= SHOT_LEVEL:
        pytest.skip("not a pre-2.6 script")
    script, _ = load_script(path)
    assert script.shots == {}
    for slide in script.slides:
        assert dataclasses.replace(slide, shot="", moves=()) == slide
