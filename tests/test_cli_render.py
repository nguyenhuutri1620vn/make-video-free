"""``render`` without ``--preview``: order of work, flags, exit codes, summary (FR-91, FR-92)."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from history_shorts import ffmpeg
from history_shorts.cli import main
from history_shorts.errors import FfmpegFailed, FfmpegMissing
from history_shorts.ffmpeg import FfmpegInfo

ScriptFactory = Callable[..., Path]
INFO = FfmpegInfo(Path("ffmpeg"), Path("ffprobe"), (8, 1))
VERBOSE_FLAGS: list[bool] = []  # the ``verbose`` argument of each fake ffmpeg run
TWO = [{"title": "Mê Linh", "duration": 2.0}, {"title": "Hai Bà Trưng", "duration": 3.5}]


def run_cli(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(argv)
    return code, capsys.readouterr().out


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
    VERBOSE_FLAGS.clear()

    def run(cmd: list[str], *, verbose: bool) -> None:
        calls.append(cmd)
        VERBOSE_FLAGS.append(verbose)
        Path(cmd[-1]).write_bytes(b"x")

    monkeypatch.setattr(ffmpeg, "find_ffmpeg", lambda: INFO)
    monkeypatch.setattr(ffmpeg, "has_audio", lambda info, path, runner=None: True)
    monkeypatch.setattr(ffmpeg, "run", run)
    return calls


def argv_for(script: Path, out: Path, *extra: str) -> list[str]:
    return ["render", "--script", str(script), "--out", str(out), *extra]


def test_full_render_summary_and_report(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = tmp_script(slides=TWO, sources=["Nguồn A", "Nguồn B"])
    out = tmp_path / "res" / "v.mp4"
    code, text = run_cli(argv_for(script, out), capsys)
    assert code == 0, text
    assert out.is_file()
    report = out.parent / "v.report.json"
    assert report.is_file()
    lines = text.splitlines()
    assert any(ln.startswith("Slides: 2") for ln in lines)
    assert any(ln.startswith("Duration: 5.5 s") for ln in lines)
    assert f"Video: {out}" in lines
    assert f"Report: {report}" in lines
    assert any(ln.startswith("Elapsed: ") and ln.endswith(" s") for ln in lines)
    assert lines[-3:] == ["Sources:", "[1] Nguồn A", "[2] Nguồn B"]
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["total_duration"] == 5.5
    assert [s["png"] for s in data["slides"]] == ["slides/01.png", "slides/02.png"]
    assert data["timings"].keys() == {
        "validate", "render_slides", "encode", "concat", "mux", "total",
    }  # fmt: skip
    mux = fake_ffmpeg[-1]
    assert mux[mux.index("-t") + 1] == "5.500"
    assert (out.parent / "slides" / "02.png").is_file()
    assert list(temp_root.iterdir()) == []


def test_music_options_reach_ffmpeg(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    music = tmp_path / "song.mp3"
    music.write_bytes(b"audio")
    script = tmp_script(slides=TWO)
    out = tmp_path / "v.mp4"
    code, text = run_cli(
        argv_for(script, out, "--music", str(music), "--music-volume", "0.25"), capsys
    )
    assert code == 0, text
    mux = fake_ffmpeg[-1]
    assert str(music) in mux
    assert "volume=0.25" in mux[mux.index("-filter_complex") + 1]
    data = json.loads((tmp_path / "v.report.json").read_text(encoding="utf-8"))
    assert len(data["music_sha256"]) == 64


def test_keep_temp_keeps_clips_and_list_file(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = tmp_script(slides=TWO)
    code, _ = run_cli(argv_for(script, tmp_path / "v.mp4", "--keep-temp"), capsys)
    assert code == 0
    kept = list(temp_root.glob("history-shorts-*"))
    assert len(kept) == 1 and (kept[0] / "list.txt").is_file()


def test_missing_music_is_validation_error_exit_3(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = tmp_script(slides=TWO)
    out = tmp_path / "v.mp4"
    code, text = run_cli(argv_for(script, out, "--music", str(tmp_path / "nope.mp3")), capsys)
    assert code == 3
    assert any(ln.startswith("ERROR ") and "nope.mp3" in ln for ln in text.splitlines())
    assert fake_ffmpeg == []
    assert not (tmp_path / "slides").exists()


@pytest.mark.parametrize("value", ["-0.1", "2.5", "loud", "nan"])
def test_music_volume_out_of_range_is_usage_error(
    tmp_path: Path, tmp_script: ScriptFactory, value: str
) -> None:
    script = tmp_script(slides=TWO)
    with pytest.raises(SystemExit) as exc:
        main(argv_for(script, tmp_path / "v.mp4", "--music-volume", value))
    assert exc.value.code == 2


@pytest.mark.parametrize("value", ["0", "2", "0.6"])
def test_music_volume_bounds_accepted(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    music = tmp_path / "m.mp3"
    music.write_bytes(b"a")
    script = tmp_script(slides=[{"title": "A", "duration": 2.0}])
    code, _ = run_cli(
        argv_for(script, tmp_path / "v.mp4", "--music", str(music), "--music-volume", value),
        capsys,
    )
    assert code == 0


@pytest.mark.parametrize("value", ["-0.1", "2.5", "loud", "nan"])
def test_sfx_volume_out_of_range_is_usage_error(
    tmp_path: Path, tmp_script: ScriptFactory, value: str
) -> None:
    script = tmp_script(slides=TWO)
    with pytest.raises(SystemExit) as exc:
        main(argv_for(script, tmp_path / "v.mp4", "--sfx-volume", value))
    assert exc.value.code == 2


def test_sfx_volume_scales_every_effect_in_the_mix(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    slides = [{"title": "A", "duration": 2.0, "sfx": [{"sound": "gong", "at": 0.5, "gain_db": -4}]}]
    script = tmp_script(slides=slides, extra={"schema_version": "2.2"})
    code, _ = run_cli(argv_for(script, tmp_path / "v.mp4", "--sfx-volume", "0.5"), capsys)
    assert code == 0
    mux = fake_ffmpeg[-1]  # encode, join, then the audio mix
    assert "volume=-10.0206dB" in mux[mux.index("-filter_complex") + 1]


def test_ffmpeg_is_located_before_slides_are_rendered(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # AC-14 fail fast
    def missing() -> FfmpegInfo:
        raise FfmpegMissing("ffmpeg was not found on PATH. Install it: brew install ffmpeg")

    monkeypatch.setattr(ffmpeg, "find_ffmpeg", missing)
    script = tmp_script(slides=TWO)
    code, text = run_cli(argv_for(script, tmp_path / "res" / "v.mp4"), capsys)
    assert code == 4
    assert "Install it: brew install ffmpeg" in text
    assert not (tmp_path / "res").exists()


def test_without_ffmpeg_exit_4(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # AC-14
    monkeypatch.setenv("PATH", "")
    script = tmp_script(slides=TWO)
    code, text = run_cli(argv_for(script, tmp_path / "x.mp4"), capsys)
    assert code == 4
    assert "install" in text.lower()
    assert not (tmp_path / "x.mp4").exists()


def test_ffmpeg_failure_exit_5_prints_stderr_and_leaves_nothing(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    monkeypatch: pytest.MonkeyPatch,
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[list[str]] = []

    def run(cmd: list[str], *, verbose: bool) -> None:
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"x")
        if len(calls) == 4:  # the mux, after the partial file exists
            raise FfmpegFailed(cmd, "first line\nencoder exploded")

    monkeypatch.setattr(ffmpeg, "find_ffmpeg", lambda: INFO)
    monkeypatch.setattr(ffmpeg, "run", run)
    script = tmp_script(slides=TWO)
    out = tmp_path / "v.mp4"
    code, text = run_cli(argv_for(script, out), capsys)
    assert code == 5
    assert "encoder exploded" in text
    assert not out.exists() and not (tmp_path / "v.mp4.partial.mp4").exists()
    assert not (tmp_path / "v.report.json").exists()
    assert list(temp_root.iterdir()) == []


def test_interrupt_exits_130_and_cleans_up(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    monkeypatch: pytest.MonkeyPatch,
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[list[str]] = []

    def run(cmd: list[str], *, verbose: bool) -> None:
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"x")
        if len(calls) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(ffmpeg, "find_ffmpeg", lambda: INFO)
    monkeypatch.setattr(ffmpeg, "run", run)
    script = tmp_script(slides=TWO)
    out = tmp_path / "v.mp4"
    code, _ = run_cli(argv_for(script, out), capsys)
    assert code == 130
    assert not out.exists()
    assert list(temp_root.iterdir()) == []


def test_jobs_zero_is_a_usage_error(
    tmp_path: Path, tmp_script: ScriptFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    script = tmp_script(slides=[{"title": "A", "duration": 2.0}])
    with pytest.raises(SystemExit) as caught:
        main(argv_for(script, tmp_path / "v.mp4", "--jobs", "0"))
    assert caught.value.code == 2
    assert "--jobs" in capsys.readouterr().err


def test_jobs_reaches_render_options(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from history_shorts import cli, video

    seen: list[int] = []
    real = video.assemble

    def spy(*args: object, **kwargs: object) -> Path:
        opts = args[4]
        assert isinstance(opts, video.RenderOptions)
        seen.append(opts.jobs)
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(cli, "assemble", spy)
    script = tmp_script(slides=[{"title": "A", "duration": 2.0}])
    code, text = run_cli(argv_for(script, tmp_path / "v.mp4", "--jobs", "3"), capsys)
    assert code == 0
    assert "not implemented" not in text
    code, _ = run_cli(argv_for(script, tmp_path / "w.mp4"), capsys)
    assert seen == [3, video.default_jobs()]


def test_verbose_flag_reaches_every_ffmpeg_run(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = tmp_script(slides=[{"title": "A", "duration": 2.0}])
    assert run_cli(argv_for(script, tmp_path / "a.mp4", "--verbose"), capsys)[0] == 0
    assert VERBOSE_FLAGS == [True, True, True]
    VERBOSE_FLAGS.clear()
    assert run_cli(argv_for(script, tmp_path / "b.mp4"), capsys)[0] == 0
    assert VERBOSE_FLAGS == [False, False, False]


def test_out_is_a_directory_fails_before_any_work(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "dir.mp4"
    out.mkdir()
    code, text = run_cli(argv_for(tmp_script(slides=TWO), out), capsys)
    assert code == 1
    assert f"ERROR cannot write video to {out}: it is a directory" in text
    assert fake_ffmpeg == [] and not (tmp_path / "slides").exists()


def test_write_failure_is_a_clear_error_not_internal(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(
        "history_shorts.video.os", SimpleNamespace(replace=boom, cpu_count=os.cpu_count)
    )
    out = tmp_path / "v.mp4"
    code, text = run_cli(argv_for(tmp_script(slides=TWO), out), capsys)
    assert code == 1
    assert f"ERROR cannot write video to {out}: Permission denied" in text
    assert "internal" not in text
    assert list(temp_root.iterdir()) == []


def test_report_write_failure_is_a_clear_error(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "v.mp4"
    (tmp_path / "v.report.json").mkdir()  # a directory where the report file belongs
    code, text = run_cli(argv_for(tmp_script(slides=TWO), out), capsys)
    assert code == 1
    assert f"ERROR cannot write report to {tmp_path / 'v.report.json'}: " in text
    assert "internal" not in text


def test_zoom_in_motion_reaches_clip_cmd_without_warning(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = tmp_script(
        slides=[
            {"title": "A", "duration": 2.0, "motion": "zoom_in"},
            {"title": "B", "duration": 2.0},
        ]
    )
    code, text = run_cli(argv_for(script, tmp_path / "v.mp4"), capsys)
    assert code == 0
    assert ".motion" not in text
    clips = [c for c in fake_ffmpeg if "-loop" in c]
    zoomed = {Path(c[c.index("-i") + 1]).name: "zoompan" in c[c.index("-vf") + 1] for c in clips}
    assert zoomed == {"01.png": True, "02.png": False}


def test_preview_ignores_video_flags_with_a_warning(
    tmp_path: Path, tmp_script: ScriptFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    script = tmp_script(slides=[{"title": "A"}])
    argv = argv_for(script, tmp_path / "v.mp4", "--preview", "--music", str(tmp_path / "x.mp3"))
    code, text = run_cli(
        [*argv, "--music-volume", "0.4", "--sfx-volume", "0.5", "--keep-temp"], capsys
    )
    assert code == 0
    for flag in ("--music", "--music-volume", "--sfx-volume", "--keep-temp"):
        assert f"WARN {flag} has no effect with --preview" in text


def test_preview_says_audio_only_times_the_contact_sheets(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With --preview, --audio still fits the durations a 2.6 contact sheet is cut to; the
    warning says so instead of claiming it has no effect."""
    import argparse

    from history_shorts.cli import _warn_ignored_flags

    flags = {"music": None, "music_volume": None, "sfx_volume": None, "keep_temp": False}
    _warn_ignored_flags(argparse.Namespace(preview=True, jobs=None, audio="a.json", **flags))
    text = capsys.readouterr().out
    assert "--audio has no effect" not in text
    assert "WARN --audio with --preview only times the shot contact sheets" in text


def test_report_goes_next_to_output_for_unicode_paths(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "Sử Việt 'x'" / "nu tuong.mp4"
    script = tmp_script(slides=[{"title": "A", "duration": 2.0}])
    code, _ = run_cli(argv_for(script, out), capsys)
    assert code == 0
    assert (out.parent / "nu tuong.report.json").is_file()


def test_music_without_audio_stream_is_exit_3_before_rendering(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(ffmpeg, "has_audio", lambda info, path, runner=None: False)
    music = tmp_path / "cover.png"
    music.write_bytes(b"not audio")
    out = tmp_path / "res" / "v.mp4"
    code, text = run_cli(argv_for(tmp_script(slides=TWO), out, "--music", str(music)), capsys)
    assert code == 3
    assert f"ERROR --music: no audio stream in {music}" in text
    assert fake_ffmpeg == [] and not (out.parent / "slides").exists()


def test_unknown_ffmpeg_version_prints_warn_line(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    temp_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dev = FfmpegInfo(Path("ffmpeg"), Path("ffprobe"), None)
    monkeypatch.setattr(ffmpeg, "find_ffmpeg", lambda: dev)
    code, text = run_cli(argv_for(tmp_script(slides=TWO), tmp_path / "v.mp4"), capsys)
    assert code == 0, text
    assert "WARN could not determine the FFmpeg version (dev build?); continuing" in text


SHOTS_FIXTURE = Path(__file__).parent / "data" / "shots_min" / "script.json"


def test_render_26_uses_shots_pipeline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_ffmpeg: list[list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from history_shorts.shots import encode

    calls: list[object] = []

    def fake_render(info, script, theme, durations, opts, timings, *, spans):  # type: ignore[no-untyped-def]
        calls.append((durations, opts.jobs, [s.shot.id for s in spans]))
        timings["bake"] = 0.5
        opts.out.parent.mkdir(parents=True, exist_ok=True)
        opts.out.write_bytes(b"x")
        return opts.out

    def no_assemble(*args: object, **kwargs: object) -> None:
        raise AssertionError("assemble must not run for a 2.6 script")

    monkeypatch.setattr(encode, "render_shots", fake_render)
    monkeypatch.setattr("history_shorts.cli.assemble", no_assemble)
    out = tmp_path / "v.mp4"
    code, text = run_cli(argv_for(SHOTS_FIXTURE, out, "--jobs", "2"), capsys)
    assert code == 0, text
    assert len(calls) == 1
    assert calls[0] == ([1.0, 0.8, 0.8], 2, ["a", "b"])
    assert "Slides: 3" in text.splitlines()
    data = json.loads((tmp_path / "v.report.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in data["shots"]] == ["a", "b"]
    assert {"render_shots", "bake"} <= data["timings"].keys()
    assert "render_slides" not in data["timings"]


def test_26_render_checks_the_timeline_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_ffmpeg: list[list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The CLI validates the timeline (FR-48 over the shots included) and hands the spans to
    ``render_shots``, which does not check them again."""
    from history_shorts.shots import encode
    from history_shorts.video import partial_path

    checks: list[int] = []
    real_checks = encode.character_issues

    def counted(*args: object) -> object:
        checks.append(1)
        return real_checks(*args)  # type: ignore[arg-type]

    def no_frames(*args: object) -> None:
        partial_path(args[5].out).write_bytes(b"x")  # type: ignore[attr-defined]

    monkeypatch.setattr(encode, "character_issues", counted)
    monkeypatch.setattr(encode, "_run_steps", no_frames)
    out = tmp_path / "v.mp4"
    code, text = run_cli(argv_for(SHOTS_FIXTURE, out), capsys)
    assert code == 0, text
    assert out.read_bytes() == b"x"
    assert checks == [1]


def test_26_timeline_error_is_a_validation_failure(
    tmp_path: Path,
    tmp_script: ScriptFactory,
    fake_ffmpeg: list[list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    shots = {
        "a": {
            "scene": {
                "layers": [
                    {
                        "type": "artwork",
                        "name": "turtle",
                        "x": 600,
                        "y": 1000,
                        "scale": 0.5,
                        "id": "t",
                    }
                ]
            }
        }
    }
    move = {"actor": "t", "at": 0.1, "for": 2.5, "to": {"x": 500}}
    slides = [
        {"title": "A", "shot": "a", "duration": 2, "moves": [move]},
        {
            "title": "B",
            "shot": "a",
            "duration": 2,
            "moves": [{**move, "at": 0.0, "to": {"x": 300}}],
        },
    ]
    script = tmp_script(slides=slides, extra={"schema_version": "2.6", "shots": shots})
    # slide 1 move runs to 2.6 s, slide 2's starts at 2.0 s: they overlap on x
    code, text = run_cli(argv_for(script, tmp_path / "v.mp4"), capsys)
    assert code == 3, text
    assert "ERROR" in text and "overlap" in text and "Traceback" not in text
