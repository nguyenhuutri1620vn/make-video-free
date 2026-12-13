"""Command-line interface. The only module allowed to print.

Exit codes (spec §7): 0 success, 1 runtime or unexpected error, 2 usage error (argparse),
3 validation failure, 4 FFmpeg missing or too old, 5 FFmpeg failed, 130 interrupted.
Reports go to stdout, one ``ERROR``/``WARN`` line per issue.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib
import json
import logging
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Final

from history_shorts import __version__
from history_shorts.audio import AudioPlan
from history_shorts.config import Script, Theme, load_script, load_theme
from history_shorts.errors import HistoryShortsError, Issue, Issues, ValidationFailed
from history_shorts.ffmpeg import FfmpegInfo, TextLayer
from history_shorts.living.motion import resolve_motions
from history_shorts.living.types import LivingClip
from history_shorts.shots.timeline import ShotSpan

if TYPE_CHECKING:
    from history_shorts.artwork.load import ArtworkLibrary

from history_shorts.video import (
    DEFAULT_MUSIC_VOLUME,
    DEFAULT_SFX_VOLUME,
    MAX_MUSIC_VOLUME,
    MAX_SFX_VOLUME,
    RenderOptions,
    assemble,
    default_jobs,
)

COMMANDS = ("render", "validate", "gallery", "export-narration", "audio-manifest")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INTERRUPTED = 130

# The theme shipped with the package, found from the package location, not the CWD.
DEFAULT_THEME = Path(__file__).resolve().parent.parent / "themes" / "son_mai" / "theme.json"

DEFAULT_GALLERY = Path("output") / "gallery.png"  # relative to the CWD

# Import name -> (what to install, install hint per platform; None means "same on all").
_PIP_HINT = 'pip install -e ".[dev]"'
_CAIRO_HINTS: dict[str, str] = {
    "darwin": "brew install cairo pkg-config && pip install pycairo",
    "linux": "sudo apt install libcairo2-dev && pip install pycairo",
    "win32": "pip install pycairo",
}
RUNTIME_MODULES: tuple[tuple[str, str], ...] = (
    ("cairo", "pycairo"),
    ("numpy", "numpy"),
    ("scipy", "scipy"),
    ("PIL", "Pillow"),
)


def _import_module(name: str) -> ModuleType:
    """Indirection over ``importlib.import_module`` so tests can simulate a missing module."""
    return importlib.import_module(name)


def _install_hint(module: str) -> str:
    if module != "cairo":
        return _PIP_HINT
    hint = _CAIRO_HINTS.get(sys.platform)
    if hint is not None:
        return hint
    return "; ".join(f"{os_name}: {text}" for os_name, text in _CAIRO_HINTS.items())


def _require_runtime() -> bool:
    """True when every runtime library imports; otherwise print an install hint, return False."""
    for module, package in RUNTIME_MODULES:
        try:
            _import_module(module)
        except ImportError:
            hint = _install_hint(module)
            print(f"ERROR cannot import {module} ({package}). Install it with: {hint}")
            return False
    return True


# --------------------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------------------


def _print_report(issues: list[Issue]) -> int:
    """Print errors, then warnings, then the summary; return the exit code."""
    collected = Issues(list(issues))
    for issue in collected.errors:
        print(f"ERROR {issue.format()}")
    for issue in collected.warnings:
        print(f"WARN {issue.format()}")
    print(f"{len(collected.errors)} errors, {len(collected.warnings)} warnings")
    return ValidationFailed.exit_code if collected.errors else EXIT_OK


# --------------------------------------------------------------------------------------
# Sub-commands
# --------------------------------------------------------------------------------------


def _load_and_check(
    args: argparse.Namespace,
) -> tuple[Script | None, Theme | None, list[Issue], AudioPlan | None]:
    """Load theme and script (each may fail on its own), run the cross-file checks and, with
    ``--audio``, check the narration voices (v2.1). The plan is None unless all of it passed."""
    from history_shorts import checks  # imports Pillow: only after the runtime check passed

    issues: list[Issue] = []
    theme: Theme | None = None
    script: Script | None = None
    try:
        theme, warnings = load_theme(args.theme)
        issues.extend(warnings)
    except ValidationFailed as exc:
        issues.extend(exc.issues.items)
    try:
        script, warnings = load_script(args.script)
        issues.extend(warnings)
    except ValidationFailed as exc:
        issues.extend(exc.issues.items)
    plan: AudioPlan | None = None
    if theme is not None and script is not None:
        issues.extend(checks.check_all(script, theme))
        plan = _plan_audio(args, script, theme, issues)
        issues.extend(_check_cues(script, theme, plan))
        from history_shorts.living.depth import depth_warnings

        issues.extend(depth_warnings(script))
    return script, theme, issues, plan


def _durations(script: Script, theme: Theme, plan: AudioPlan | None) -> list[float]:
    """Final slide lengths: voice-fitted with ``--audio`` (A.1.6), FR-83 otherwise."""
    from history_shorts.script_config import slide_duration

    if plan is not None:
        return list(plan.durations)
    return [slide_duration(s, theme.video.fps) for s in script.slides]


def _check_cues(script: Script, theme: Theme, plan: AudioPlan | None) -> list[Issue]:
    """Sound-effect, music-cut and character-action timing, and an audio stream in every
    effect file (A.2.1, A.5)."""
    from history_shorts import checks, cues
    from history_shorts import ffmpeg as ff

    has_audio = None
    if any(cue.path is not None for slide in script.slides for cue in slide.sfx):
        info = ff.find_ffmpeg()  # probing the effects needs ffprobe: exit 4 when missing
        has_audio = lambda path: ff.has_audio(info, path)  # noqa: E731
    durations = _durations(script, theme, plan)
    problems = cues.cue_problems(script, durations, has_audio)
    return [*problems, *checks.action_timing_problems(script, durations)]


def _plan_audio(
    args: argparse.Namespace, script: Script, theme: Theme, issues: list[Issue]
) -> AudioPlan | None:
    """Check ``--audio`` against the script (A.1.5). Without it, warn when the script narrates."""
    from history_shorts import audio as au
    from history_shorts import ffmpeg as ff

    if args.audio is None:
        warning = au.narration_without_audio(script, script.path.name)
        if warning is not None:
            issues.append(warning)
        return None
    if not args.audio.is_file():
        issues.append(Issue(args.audio.name, "(file)", f"file not found: {args.audio}", "error"))
        return None
    info = ff.find_ffmpeg()  # durations need ffprobe: exit 4 when it is missing (A.1.5)
    found = Issues()
    manifest = au.load_manifest(args.audio, found)
    plan = None
    if manifest is not None:
        plan = au.plan_audio(script, theme, manifest, lambda p: ff.audio_duration(info, p), found)
    issues.extend(found.items)
    return plan


def _cmd_validate(args: argparse.Namespace) -> int:
    return _print_report(_load_and_check(args)[2])


def _warn_ignored_flags(args: argparse.Namespace) -> None:
    """The video flags mean nothing to ``--preview``."""
    if args.preview:
        given = [
            flag
            for flag, value in (
                ("--music", args.music),
                ("--music-volume", args.music_volume),
                ("--sfx-volume", args.sfx_volume),
                ("--keep-temp", args.keep_temp),
                ("--jobs", args.jobs),
            )
            if value is not None and value is not False
        ]
        for flag in given:
            print(f"WARN {flag} has no effect with --preview")
        if args.audio is not None:  # the voices fit the durations a contact sheet is cut to
            print(
                "WARN --audio with --preview only times the shot contact sheets (schema 2.6); "
                "no voice is mixed"
            )


def _warn_stale_slides(directory: Path, slide_count: int) -> None:
    from history_shorts.output import stale_slides

    stale = stale_slides(directory, slide_count)
    if stale:
        names = ", ".join(p.name for p in stale)
        print(f"WARN stale slide PNGs left in place in {directory}: {names}")


def _print_sources(script: Script) -> None:
    from history_shorts.report import sources_block

    block = sources_block(script)
    if block:
        print(block)


def _render_pngs(
    args: argparse.Namespace, script: Script, theme: Theme, out: Path
) -> list[Path] | None:
    """Render the slide PNGs; ``None`` (after printing an ERROR) when they cannot be written."""
    from history_shorts.output import slides_dir
    from history_shorts.render import render_slides, scene_expander

    directory = slides_dir(out)
    try:
        paths = render_slides(
            script, theme, out, debug_safe_zone=args.debug_safe_zone, expand=scene_expander
        )
    except OSError as exc:
        print(f"ERROR cannot write slides to {directory}: {exc.strerror or exc}")
        return None
    _warn_stale_slides(directory, len(paths))
    return paths


def _print_summary(
    script: Script,
    out: Path,
    report: Path,
    total: float,
    elapsed: float,
    count: int,
    voiced: int | None = None,
) -> None:
    print(f"Slides: {count}")
    if voiced is not None:
        print(f"Voiced slides: {voiced}")
    print(f"Duration: {total:.1f} s")
    print(f"Video: {out}")
    print(f"Report: {report}")
    print(f"Elapsed: {elapsed:.1f} s")
    _print_sources(script)


def _text_layers(script: Script, theme: Theme, out: Path) -> tuple[TextLayer | None, ...]:
    """The fading text layer of each ``text_in`` slide (A.2.1); the PNG holds the background."""
    from history_shorts.output import layer_paths, slide_path, slides_dir

    directory = slides_dir(out)
    spec = theme.text_in
    return tuple(
        TextLayer(layer_paths(slide_path(directory, i + 1))[1], spec.delay, spec.duration)
        if slide.text_in != "none"
        else None
        for i, slide in enumerate(script.slides)
    )


def _is_shot_script(script: Script) -> bool:
    from history_shorts.script_config import SCHEMA_LEVELS, SHOT_LEVEL

    return SCHEMA_LEVELS.get(script.schema_version, 0) >= SHOT_LEVEL


def _shot_timeline(
    script: Script, theme: Theme, durations: list[float]
) -> tuple[list[ShotSpan], list[Issue]]:
    """The shots' timeline and its warnings (printed as ``WARN`` lines); errors raise
    ``ValidationFailed``."""
    from history_shorts.shots.encode import checked_timeline

    spans, warnings = checked_timeline(script, theme, durations)
    for issue in warnings:
        print(f"WARN {issue.format()}")
    return spans, warnings


def _render_shots_video(
    info: FfmpegInfo,
    script: Script,
    theme: Theme,
    durations: list[float],
    opts: RenderOptions,
    timings: dict[str, float],
    spans: list[ShotSpan],
) -> None:
    from history_shorts.shots.encode import render_shots

    phase = time.perf_counter()
    inner: dict[str, float] = {}
    try:  # the spans are validated already: render_shots does not check them again
        render_shots(info, script, theme, durations, opts, inner, spans=spans)
    finally:
        timings.update(inner)
        timings["render_shots"] = time.perf_counter() - phase


def _encode_video(
    args: argparse.Namespace,
    script: Script,
    theme: Theme,
    issues: list[Issue],
    out: Path,
    began: float,
    validated: float,
    plan: AudioPlan | None,
) -> int:
    """Everything after validation for a full render; see the order in the module docs."""
    from history_shorts import audio as au
    from history_shorts import cues
    from history_shorts import ffmpeg as ff
    from history_shorts import report as rp

    music: Path | None = args.music
    if music is not None and not music.is_file():
        print(f"ERROR --music: {music} is not a file")
        return ValidationFailed.exit_code
    if out.is_dir():
        print(f"ERROR cannot write video to {out}: it is a directory")
        return EXIT_ERROR
    info = ff.find_ffmpeg()  # before any slide work, so a missing FFmpeg fails fast (AC-14)
    if info.version is None:
        print("WARN could not determine the FFmpeg version (dev build?); continuing")
    if music is not None and not ff.has_audio(info, music):
        print(f"ERROR --music: no audio stream in {music}")
        return ValidationFailed.exit_code
    durations = _durations(script, theme, plan)
    if music is None and (warning := cues.music_cut_without_music(script)) is not None:
        print(f"WARN {warning.format()}")
    shot_run = _is_shot_script(script)
    spans: list[ShotSpan] = []
    shot_warnings: list[Issue] = []
    if shot_run:  # validate first: a timeline error is a validation failure, not a crash
        try:
            spans, shot_warnings = _shot_timeline(script, theme, durations)
        except ValidationFailed as exc:
            return _print_report(exc.issues.items)
    resolved = resolve_motions(script.slides)
    opts = RenderOptions(
        out=out,
        music=music,
        music_volume=DEFAULT_MUSIC_VOLUME if args.music_volume is None else args.music_volume,
        sfx_volume=DEFAULT_SFX_VOLUME if args.sfx_volume is None else args.sfx_volume,
        keep_temp=args.keep_temp,
        jobs=default_jobs() if args.jobs is None else args.jobs,
        verbose=args.verbose,
        motions=tuple(name for name, _ in resolved),
        easings=tuple(easing for _, easing in resolved),
        voices=au.voice_inputs(plan, durations, theme.audio) if plan is not None else (),
        audio=theme.audio,
        # shots draw their own transitions and text: no slide PNGs for these to point at
        transitions=() if shot_run else tuple(slide.transition for slide in script.slides),
        text_layers=() if shot_run else _text_layers(script, theme, out),
        sfx=cues.sfx_inputs(script, durations),
        synth=cues.synth_jobs(script, durations, theme, spans if shot_run else None),
        cuts=cues.music_cuts(script, durations),
    )
    if shot_run:
        issues = [*issues, *shot_warnings]
        return _encode_shots(
            args, script, theme, issues, out, began, validated, plan, info, durations, opts, spans
        )
    phase = time.perf_counter()
    paths = _render_pngs(args, script, theme, out)
    if paths is None:
        return EXIT_ERROR
    timings = {"validate": validated - began, "render_slides": time.perf_counter() - phase}
    living_root: Path | None = None
    try:
        if any(slide.living for slide in script.slides):
            phase = time.perf_counter()
            living_root, clips = _render_living(script, theme, durations)
            opts = dataclasses.replace(opts, living=clips)
            timings["render_living"] = time.perf_counter() - phase
        assemble(info, paths, durations, theme, opts, timings)
    except OSError as exc:
        print(f"ERROR cannot write video to {out}: {exc.strerror or exc}")
        return EXIT_ERROR
    finally:
        _drop_living(living_root, args.keep_temp)
    timings["total"] = time.perf_counter() - began
    warnings = [i for i in issues if i.severity == "warning"]
    data = rp.build_report(
        script, theme, opts, durations, paths, timings, warnings, info, audio=plan
    )
    try:
        report = rp.write_report(out, data)
    except OSError as exc:
        print(f"ERROR cannot write report to {rp.report_path(out)}: {exc.strerror or exc}")
        return EXIT_ERROR
    voiced = len(plan.voices) if plan is not None else None
    _print_summary(script, out, report, sum(durations), timings["total"], len(paths), voiced)
    return EXIT_OK


def _encode_shots(
    args: argparse.Namespace,
    script: Script,
    theme: Theme,
    issues: list[Issue],
    out: Path,
    began: float,
    validated: float,
    plan: AudioPlan | None,
    info: FfmpegInfo,
    durations: list[float],
    opts: RenderOptions,
    spans: list[ShotSpan],
) -> int:
    """The animated-shot path of ``_encode_video`` (schema 2.6): no slide PNGs."""
    from history_shorts import report as rp

    timings = {"validate": validated - began}
    try:
        _render_shots_video(info, script, theme, durations, opts, timings, spans)
    except OSError as exc:
        print(f"ERROR cannot write video to {out}: {exc.strerror or exc}")
        return EXIT_ERROR
    timings["total"] = time.perf_counter() - began
    warnings = [i for i in issues if i.severity == "warning"]
    data = rp.build_report(
        script, theme, opts, durations, [], timings, warnings, info, audio=plan, spans=spans
    )
    try:
        report = rp.write_report(out, data)
    except OSError as exc:
        print(f"ERROR cannot write report to {rp.report_path(out)}: {exc.strerror or exc}")
        return EXIT_ERROR
    voiced = len(plan.voices) if plan is not None else None
    count = len(script.slides)
    _print_summary(script, out, report, sum(durations), timings["total"], count, voiced)
    return EXIT_OK


def _preview_shots(
    script: Script, theme: Theme, plan: AudioPlan | None, out: Path, validated: float
) -> int:
    """``--preview`` of a 2.6 script: one contact sheet per shot, no slide PNGs. The printed
    time counts from ``validated`` (the script checked), as the slide preview's does."""
    from history_shorts.shots.encode import bake_spans
    from history_shorts.shots.preview import contact_sheets
    from history_shorts.video import TEMP_PREFIX, drop_temp

    try:
        spans, _ = _shot_timeline(script, theme, _durations(script, theme, plan))
    except ValidationFailed as exc:
        return _print_report(exc.issues.items)
    work = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX + "preview-"))
    try:
        baked = list(bake_spans(spans, script, theme, work))
        sheets = contact_sheets(spans, baked, theme, out.parent)
    except OSError as exc:
        print(f"ERROR cannot write contact sheets to {out.parent / 'shots'}: {exc.strerror or exc}")
        return EXIT_ERROR
    finally:
        drop_temp(work, False)
    noun = "contact sheet" if len(sheets) == 1 else "contact sheets"
    elapsed = time.perf_counter() - validated
    print(f"Rendered {len(sheets)} shot {noun} to {sheets[0].parent} in {elapsed:.1f} s")
    _print_sources(script)
    return EXIT_OK


def _render_living(
    script: Script, theme: Theme, durations: list[float]
) -> tuple[Path, tuple[LivingClip | None, ...]]:
    """Write the living slides' planes (M9) under a fresh temp directory."""
    from history_shorts.living.assets import render_living
    from history_shorts.video import TEMP_PREFIX

    root = Path(tempfile.mkdtemp(prefix=f"{TEMP_PREFIX}living-"))
    try:
        return root, render_living(script, theme, durations, root)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def _drop_living(root: Path | None, keep: bool) -> None:
    if root is None:
        return
    if keep:
        logging.getLogger(__name__).info("kept living-slide planes in %s", root)
    else:
        shutil.rmtree(root, ignore_errors=True)


def _cmd_render(args: argparse.Namespace) -> int:
    from history_shorts.output import default_out_path, slides_dir

    began = time.perf_counter()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO if args.keep_temp else logging.ERROR,
        format="%(levelname)s %(name)s: %(message)s",
    )
    script, theme, issues, plan = _load_and_check(args)
    validated = time.perf_counter()
    code = _print_report(issues)
    if code != EXIT_OK or script is None or theme is None:
        return code
    _warn_ignored_flags(args)
    out: Path = args.out if args.out is not None else default_out_path(script)
    if not args.preview:
        return _encode_video(args, script, theme, issues, out, began, validated, plan)
    if _is_shot_script(script):
        return _preview_shots(script, theme, plan, out, validated)
    paths = _render_pngs(args, script, theme, out)
    if paths is None:
        return EXIT_ERROR
    noun = "slide" if len(paths) == 1 else "slides"
    elapsed = time.perf_counter() - validated
    print(f"Rendered {len(paths)} {noun} to {slides_dir(out)} in {elapsed:.1f} s")
    _print_sources(script)
    return EXIT_OK


def _cmd_export_narration(args: argparse.Namespace) -> int:
    """Write the narration ``.txt`` files and manifest for the sound project (A.1.3)."""
    from history_shorts.audio import export_narration

    try:
        script, warnings = load_script(args.script)
    except ValidationFailed as exc:
        return _print_report(exc.issues.items)
    for issue in warnings:
        print(f"WARN {issue.format()}")
    if not any(slide.narration is not None for slide in script.slides):
        print("WARN no slide has narration; the manifest lists no segments")
    try:
        manifest = export_narration(script, args.out)
    except OSError as exc:
        print(f"ERROR cannot write narration to {args.out}: {exc.strerror or exc}")
        return EXIT_ERROR
    narrated = sum(slide.narration is not None for slide in script.slides)
    print(f"Wrote {narrated} narration files and {manifest}")
    return EXIT_OK


def _cmd_audio_manifest(args: argparse.Namespace) -> int:
    """Pair recorded voices with an export and write ``audio_manifest.json`` (A.1.8)."""
    from history_shorts import voice_manifest

    narration: Path = args.narration
    voices: Path = args.voices if args.voices is not None else narration
    if not voices.is_dir():
        print(f"ERROR --voices: {voices} is not a folder")
        return ValidationFailed.exit_code
    issues = Issues()
    try:
        path = voice_manifest.build(narration, voices, issues)
    except OSError as exc:
        print(f"ERROR cannot write {voices / voice_manifest.AUDIO_MANIFEST}: {exc.strerror or exc}")
        return EXIT_ERROR
    if path is None:
        return _print_report(issues.items)
    count = len(json.loads(path.read_text(encoding="utf-8"))["segments"])
    print(f"Paired {count} voices; wrote {path}")
    return EXIT_OK


def _artwork_theme(args: argparse.Namespace) -> Theme | None:
    try:
        theme, warnings = load_theme(args.theme)
    except ValidationFailed as exc:
        _print_report(exc.issues.items)
        return None
    for issue in warnings:
        print(f"WARN {issue.format()}")
    return theme


def _artwork_source(args: argparse.Namespace, theme: Theme) -> ArtworkLibrary:
    """``--dir`` (a script's own artwork folder, M14) or else the theme's library."""
    from history_shorts.artwork.load import ArtworkLibrary, library_for

    directory: Path | None = args.dir
    return ArtworkLibrary(directory.resolve()) if directory is not None else library_for(theme)


def _unknown_artwork(args: argparse.Namespace, library: ArtworkLibrary, name: str) -> str:
    from history_shorts.checks import unknown_artwork_message

    message = unknown_artwork_message(name, library.names(), library.directory)
    if args.dir is not None and str(library.directory) not in message:
        message += f" (in {library.directory})"
    return message


def _cmd_artwork_check(args: argparse.Namespace) -> int:
    """Validate the theme's artwork library (or ``--dir``), or one file of it (M11, M14)."""
    theme = _artwork_theme(args)
    if theme is None:
        return ValidationFailed.exit_code
    library = _artwork_source(args, theme)
    names = library.names()
    if args.name is None and not names:
        print(f"no artwork in {library.directory}")
        return EXIT_OK
    if args.name is not None and args.name not in names:
        print(f"ERROR {_unknown_artwork(args, library, args.name)}")
        return EXIT_ERROR
    issues: list[Issue] = []
    for name in [args.name] if args.name else names:
        try:
            library.get(name, theme.palette)
        except ValidationFailed as exc:
            issues.extend(exc.issues.items)
            continue
        print(f"{name}: ok")
    return _print_report(issues)


def _cmd_artwork_preview(args: argparse.Namespace) -> int:
    """Write the object at ``--phases`` loop phases side by side as one PNG (M11)."""
    from history_shorts.gallery import artwork_preview
    from history_shorts.render import write_png

    theme = _artwork_theme(args)
    if theme is None:
        return ValidationFailed.exit_code
    library = _artwork_source(args, theme)
    if args.name not in library.names():
        print(f"ERROR {_unknown_artwork(args, library, args.name)}")
        return EXIT_ERROR
    try:
        image = artwork_preview(theme, args.name, args.phases, library)
    except ValidationFailed as exc:
        return _print_report(exc.issues.items)
    out: Path = args.out
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        write_png(image, out)
    except OSError as exc:
        print(f"ERROR cannot write preview to {out}: {exc.strerror or exc}")
        return EXIT_ERROR
    print(f"Wrote preview to {out}")
    return EXIT_OK


DIR_HELP: Final = "artwork folder to read instead of the theme library (palette from --theme)"


def _add_artwork_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    artwork = sub.add_parser("artwork", help="check or preview the theme's artwork files (M11)")
    actions = artwork.add_subparsers(dest="artwork_command", required=True)
    check = actions.add_parser("check", help="validate the artwork library or one file")
    check.add_argument("--name", help="one artwork name (default: every file)")
    check.add_argument("--dir", type=Path, help=DIR_HELP)
    _add_theme_option(check)
    check.set_defaults(run=_cmd_artwork_check)
    preview = actions.add_parser("preview", help="PNG of one artwork at several loop phases")
    preview.add_argument("--name", required=True, help="artwork name")
    preview.add_argument("--out", type=Path, required=True, help="output PNG")
    preview.add_argument("--phases", type=int, default=4, choices=range(1, 13), metavar="1-12")
    preview.add_argument("--dir", type=Path, help=DIR_HELP)
    _add_theme_option(preview)
    preview.set_defaults(run=_cmd_artwork_preview)


def _cmd_gallery(args: argparse.Namespace) -> int:
    from history_shorts.gallery import artwork_sheet, render_gallery
    from history_shorts.render import write_png

    try:
        theme, warnings = load_theme(args.theme)
    except ValidationFailed as exc:
        return _print_report(exc.issues.items)
    for issue in warnings:
        print(f"WARN {issue.format()}")
    out: Path = args.out
    started = time.perf_counter()
    image = render_gallery(theme)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        write_png(image, out)
        sheet = artwork_sheet(theme)
        if sheet is not None:
            sheet_path = out.with_name(f"{out.stem}_artwork.png")
            write_png(sheet, sheet_path)
            print(f"Wrote artwork sheet to {sheet_path}")
    except OSError as exc:
        print(f"ERROR cannot write gallery to {out}: {exc.strerror or exc}")
        return EXIT_ERROR
    print(f"Wrote gallery to {out} in {time.perf_counter() - started:.1f} s")
    return EXIT_OK


def _add_theme_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--theme", type=Path, default=DEFAULT_THEME, help="path to theme.json (default: son_mai)"
    )


def _volume(limit: float) -> Callable[[str], float]:
    """An argparse type: a number from 0 to ``limit``."""

    def parse(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid number: {text!r}") from None
        if not 0.0 <= value <= limit:  # also rejects nan
            raise argparse.ArgumentTypeError(f"{text} is outside 0 to {limit:g}")
        return value

    return parse


def _jobs(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid integer: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"{text} is not at least 1")
    return value


def _add_audio_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--audio",
        type=Path,
        default=None,
        help="audio_manifest.json from the sound project: narration voices (v2.1)",
    )


def _cmd_remix(args: argparse.Namespace) -> int:
    """New audio (music, music volume) on a finished render; the picture is copied."""
    from history_shorts import remix

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.ERROR,
        format="%(levelname)s %(name)s: %(message)s",
    )
    script, theme, issues, plan = _load_and_check(args)
    code = _print_report(issues)
    if code != EXIT_OK or script is None or theme is None:
        return code
    return remix.run(args, (script, theme, issues, plan), print)


def _add_remix_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    remix = sub.add_parser(
        "remix",
        help="same picture, new audio: mix a finished render again with other music (no re-render)",
    )
    remix.add_argument(
        "--script", type=Path, required=True, help="the script the video was rendered from"
    )
    _add_theme_option(remix)
    remix.add_argument(
        "--video", type=Path, required=True, help="the finished render (its report next to it)"
    )
    remix.add_argument(
        "--out", type=Path, required=True, help="new video, in the same folder as --video"
    )
    remix.add_argument(
        "--music", type=Path, default=None, help="background music file (none = no music)"
    )
    remix.add_argument(
        "--music-volume",
        type=_volume(MAX_MUSIC_VOLUME),
        default=None,
        help="music volume, 0 to 2 (default: 0.25)",
    )
    remix.add_argument(
        "--sfx-volume",
        type=_volume(MAX_SFX_VOLUME),
        default=None,
        help="sound-effect volume, 0 to 2 (default: 1)",
    )
    _add_audio_option(remix)
    remix.add_argument("--verbose", action="store_true", help="log every FFmpeg command")
    remix.set_defaults(run=_cmd_remix)


def _add_render_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    render = sub.add_parser("render", help="render the slides and assemble the MP4 video")
    render.add_argument("--script", type=Path, required=True, help="path to script.json")
    _add_theme_option(render)
    render.add_argument(
        "--out", type=Path, default=None, help="output video path (default: output/<slug>.mp4)"
    )
    render.add_argument(
        "--music", type=Path, default=None, help="background music file (looped or trimmed)"
    )
    render.add_argument(
        "--music-volume",
        type=_volume(MAX_MUSIC_VOLUME),
        default=None,
        help="music volume, 0 to 2 (default: 0.25)",
    )
    render.add_argument(
        "--sfx-volume",
        type=_volume(MAX_SFX_VOLUME),
        default=None,
        help="sound-effect volume, 0 to 2; 0.5 is half as loud (default: 1)",
    )
    _add_audio_option(render)
    render.add_argument("--preview", action="store_true", help="write slide PNGs only, no video")
    render.add_argument(
        "--keep-temp", action="store_true", help="keep the temp directory with the clips"
    )
    render.add_argument(
        "--jobs",
        type=_jobs,
        default=None,
        help="parallel clip encodes, at least 1 (default: CPU count - 1)",
    )
    render.add_argument(
        "--debug-safe-zone", action="store_true", help="outline the safe zone and regions"
    )
    render.add_argument(
        "--verbose", action="store_true", help="log per-slide timing and every FFmpeg command"
    )
    render.set_defaults(run=_cmd_render)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="history-shorts",
        description="Render Vietnamese-history lacquer-style vertical videos offline.",
    )
    parser.add_argument("--version", action="version", version=f"history-shorts {__version__}")
    sub = parser.add_subparsers(
        dest="command",
        required=True,
        metavar="{render,remix,validate,gallery,artwork,export-narration,audio-manifest}",
    )
    _add_render_parser(sub)
    _add_remix_parser(sub)
    _add_artwork_parser(sub)
    gallery = sub.add_parser("gallery", help="contact sheet of every role, facing and prop")
    _add_theme_option(gallery)
    gallery.add_argument(
        "--out", type=Path, default=DEFAULT_GALLERY, help="output PNG (default: output/gallery.png)"
    )
    gallery.set_defaults(run=_cmd_gallery)
    validate = sub.add_parser("validate", help="check a script and theme without rendering")
    validate.add_argument("--script", type=Path, required=True, help="path to script.json")
    _add_theme_option(validate)
    _add_audio_option(validate)
    validate.set_defaults(run=_cmd_validate)
    export = sub.add_parser(
        "export-narration", help="write narration .txt files and manifest.json (v2.1)"
    )
    export.add_argument("--script", type=Path, required=True, help="path to script.json")
    export.add_argument("--out", type=Path, required=True, help="output folder")
    export.set_defaults(run=_cmd_export_narration)
    pair = sub.add_parser(
        "audio-manifest", help="pair recorded <id>.wav/.flac voices into audio_manifest.json (v2.1)"
    )
    pair.add_argument(
        "--narration", type=Path, required=True, help="folder written by export-narration"
    )
    pair.add_argument(
        "--voices",
        type=Path,
        default=None,
        help="voice files folder; audio_manifest.json goes here (default: --narration)",
    )
    pair.set_defaults(run=_cmd_audio_manifest)
    return parser


def _make_streams_safe() -> None:
    """Never let a non-UTF-8 stdout/stderr crash a finished render on Vietnamese text.

    A redirected (non-TTY) stream that is not UTF-8 is switched to UTF-8, so reports and the
    Sources block stay readable; a console (TTY) keeps its encoding and unencodable characters
    are replaced with ``?``.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        try:
            if encoding != "utf8" and not stream.isatty():
                reconfigure(encoding="utf-8", errors="replace")
            else:
                reconfigure(errors="replace")
        except (OSError, ValueError, LookupError):
            continue


def main(argv: list[str] | None = None) -> int:
    _make_streams_safe()
    args = build_parser().parse_args(argv)
    try:
        if not _require_runtime():
            return EXIT_ERROR
        return int(args.run(args))
    except HistoryShortsError as exc:
        print(f"ERROR {exc}")
        return exc.exit_code
    except KeyboardInterrupt:
        print("interrupted")
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 - last-resort handler: report, never a traceback
        logging.getLogger(__name__).debug("unexpected error", exc_info=True)
        print(f"ERROR internal: {type(exc).__name__}: {exc}")
        return EXIT_ERROR
