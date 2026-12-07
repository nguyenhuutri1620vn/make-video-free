"""M14: a tiny animated-shot script rendered end to end through the CLI (Task 9)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from conftest import requires_ffmpeg

from history_shorts.cli import main
from history_shorts.ffmpeg import find_ffmpeg

FIXTURE = Path(__file__).parent / "data" / "shots_min" / "script.json"
DURATIONS = [1.0, 0.8, 0.8]
FPS = 30


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_e2e_shots_fixture(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "res" / "shots.mp4"
    code = main(["render", "--script", str(FIXTURE), "--out", str(out), "--jobs", "1"])
    text = capsys.readouterr().out
    assert code == 0, text
    info = find_ffmpeg()
    cmd = [
        str(info.ffprobe), "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate",
        "-show_entries", "format=duration", "-of", "json", str(out),
    ]  # fmt: skip
    probe = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
    stream = probe["streams"][0]
    assert (stream["width"], stream["height"], stream["r_frame_rate"]) == (1080, 1920, "30/1")
    assert abs(float(probe["format"]["duration"]) - sum(DURATIONS)) <= 1 / FPS + 0.02
    report = json.loads((out.parent / "shots.report.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in report["shots"]] == ["a", "b"]
    assert report["shots"][1]["transition"] == "match"
    assert report["shots"][0]["slides"] == [1, 2]
    assert "render_shots" in report["timings"]
