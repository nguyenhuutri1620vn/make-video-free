"""``remix``: a finished render with a new audio mix, the picture copied (no re-render)."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import requires_ffmpeg

from history_shorts import ffmpeg
from history_shorts.cli import main
from history_shorts.errors import ValidationFailed
from history_shorts.ffmpeg import FfmpegInfo, find_ffmpeg

ScriptFactory = Callable[..., Path]
INFO = FfmpegInfo(Path("ffmpeg"), Path("ffprobe"), (8, 1))
TWO = [{"title": "Mê Linh", "duration": 2.0}, {"title": "Hai Bà Trưng", "duration": 3.5}]


@pytest.fixture
def temp_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "tmproot"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


@pytest.fixture
def fake_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Pretend FFmpeg is installed; every command just writes its output file."""
    calls: list[list[str]] = []

    def run(cmd: list[str], *, verbose: bool) -> None:
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"x")

    monkeypatch.setattr(ffmpeg, "find_ffmpeg", lambda: INFO)
    monkeypatch.setattr(ffmpeg, "has_audio", lambda info, path, runner=None: True)
    monkeypatch.setattr(ffmpeg, "run", run)
    return calls


def _rendered(tmp_path: Path, tmp_script: ScriptFactory) -> tuple[Path, Path, Path]:
    """A script, music A and a (fake) finished render of it with that music."""
    script = tmp_script(slides=TWO)
    music = tmp_path / "a.mp3"
    music.write_bytes(b"music a")
    video = tmp_path / "res" / "v1.mp4"
    argv = ["render", "--script", str(script), "--out", str(video), "--music", str(music)]
    assert main(argv) == 0
    return script, music, video


def _remix(script: Path, video: Path, out: Path, *extra: str) -> list[str]:
    return ["remix", "--script", str(script), "--video", str(video), "--out", str(out), *extra]


def test_remix_copies_picture_and_mixes_new_music(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script, _, video = _rendered(tmp_path, tmp_script)
    fake_ffmpeg.clear()
    music_b = tmp_path / "b.mp3"
    music_b.write_bytes(b"music b")
    out = video.with_name("v1-b.mp4")
    code = main(_remix(script, video, out, "--music", str(music_b), "--music-volume", "0.4"))
    text = capsys.readouterr().out
    assert code == 0, text
    assert len(fake_ffmpeg) == 1  # the audio mux only: no slide, clip or concat work
    mux = fake_ffmpeg[0]
    assert mux[mux.index("-i") + 1] == str(video)
    assert str(music_b) in mux and "volume=0.4" in mux[mux.index("-filter_complex") + 1]
    assert mux[mux.index("-c:v") + 1] == "copy"
    assert out.is_file() and video.is_file()
    old = json.loads(video.with_name("v1.report.json").read_text(encoding="utf-8"))
    new = json.loads(out.with_name("v1-b.report.json").read_text(encoding="utf-8"))
    assert new["remixed_from"] == "v1.mp4"
    assert new["music_sha256"] != old["music_sha256"] and len(new["music_sha256"]) == 64
    assert new["slides"] == old["slides"] and new["total_duration"] == old["total_duration"]
    assert new["timings"].keys() == {"remix", "total"}
    assert list(temp_root.iterdir()) == []


def test_remix_without_music(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
) -> None:
    script, _, video = _rendered(tmp_path, tmp_script)
    out = video.with_name("v1-quiet.mp4")
    assert main(_remix(script, video, out)) == 0
    new = json.loads(out.with_name("v1-quiet.report.json").read_text(encoding="utf-8"))
    assert new["music_sha256"] is None


def test_remix_refuses_a_changed_script(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script, music, video = _rendered(tmp_path, tmp_script)
    script.write_text(script.read_text(encoding="utf-8").replace("Mê Linh", "Mê Linh 2"), "utf-8")
    capsys.readouterr()
    out = video.with_name("v2.mp4")
    code = main(_remix(script, video, out, "--music", str(music)))
    text = capsys.readouterr().out
    assert code == ValidationFailed.exit_code
    assert "the script changed since it was rendered; render it again" in text
    assert not out.exists()


@pytest.mark.parametrize("where", ["same", "elsewhere", "no-report"])
def test_remix_refuses_bad_paths(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
    where: str,
) -> None:
    script, music, video = _rendered(tmp_path, tmp_script)
    out = video.with_name("v1-b.mp4")
    if where == "same":
        out = video
    elif where == "elsewhere":
        out = tmp_path / "other" / "v1-b.mp4"
    else:
        video.with_name("v1.report.json").unlink()
    capsys.readouterr()
    code = main(_remix(script, video, out, "--music", str(music)))
    text = capsys.readouterr().out
    assert code == ValidationFailed.exit_code, text
    assert video.read_bytes() == b"x"  # the render it reuses is never touched


def _sine(info: FfmpegInfo, path: Path, freq: int) -> Path:
    cmd = [
        str(info.ffmpeg), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=4", "-c:a", "aac", str(path),
    ]  # fmt: skip
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _md5(info: FfmpegInfo, video: Path, stream: str) -> str:
    cmd = [str(info.ffmpeg), "-v", "error", "-i", str(video), "-map", f"0:{stream}", "-c", "copy",
           "-f", "md5", "-"]  # fmt: skip
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


@requires_ffmpeg
@pytest.mark.ffmpeg
def test_remix_matches_render_bit_for_bit(tmp_path: Path, tmp_script: ScriptFactory) -> None:
    """With the render's own music the remix is the render; with other music only the audio
    differs. So a remix mixes exactly as ``render`` does."""
    info = find_ffmpeg()
    a, b = _sine(info, tmp_path / "a.m4a", 440), _sine(info, tmp_path / "b.m4a", 660)
    script = tmp_script(slides=[{"title": "Mê Linh", "duration": 2.0}])
    video = tmp_path / "res" / "v1.mp4"
    assert main(["render", "--script", str(script), "--out", str(video), "--music", str(a)]) == 0
    same, other = video.with_name("same.mp4"), video.with_name("other.mp4")
    assert main(_remix(script, video, same, "--music", str(a))) == 0
    assert main(_remix(script, video, other, "--music", str(b))) == 0
    assert _md5(info, same, "v") == _md5(info, video, "v") == _md5(info, other, "v")
    assert _md5(info, same, "a") == _md5(info, video, "a")
    assert _md5(info, other, "a") != _md5(info, video, "a")
