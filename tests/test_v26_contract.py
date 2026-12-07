"""M14: schema 2.6 is supported and 2.0-2.5 scripts parse as before."""

from __future__ import annotations

import dataclasses
import json
import re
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


def test_readme_shot_example_validates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The first JSON block under README "Animated shots" is a valid 2.6 script."""
    from history_shorts.cli import main

    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    heading = re.search(r"^#+ Animated shots\b.*$", readme, re.MULTILINE)
    assert heading is not None, 'README has no "Animated shots" heading'
    block = re.search(r"```json\n(.*?)\n```", readme[heading.end() :], re.DOTALL)
    assert block is not None, "no JSON example under the heading"
    path = tmp_path / "script.json"
    path.write_text(block.group(1), encoding="utf-8")  # only bundled artwork: no relative files
    code = main(["validate", "--script", str(path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "ERROR" not in out
