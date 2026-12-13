"""``remix``: the same picture with a new audio mix (new music or music volume), no re-render.

A render's last step muxes the audio onto a silent video with ``-c:v copy``. ``remix`` runs
that same step (``video.mux_video``) on a finished render: the picture is copied as it is and
the voices, sound effects and music are mixed again exactly as ``render`` mixes them. It only
works when nothing that shapes the picture or the timing changed, so it checks the finished
render's report first: same script, same theme, same voices (manifest), same total length.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from history_shorts.audio import AudioPlan
from history_shorts.config import Script, Theme
from history_shorts.errors import ValidationFailed

EXIT_OK = 0
EXIT_ERROR = 1


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stale_reason(
    old: dict[str, Any], script: Script, theme: Theme, plan: AudioPlan | None, total: float
) -> str | None:
    """Why the finished render (its report ``old``) cannot be remixed, or None. Anything that
    shapes the picture or the slide timing must be what it was: script, theme, voices, length."""
    if old.get("script_sha256") != _sha256(script.path):
        return "the script changed since it was rendered"
    if old.get("theme_sha256") != _sha256(theme.path):
        return "the theme changed since it was rendered"
    audio = old.get("audio")
    if plan is None:
        if audio is not None:
            return "it was rendered with --audio; give the same manifest"
    else:
        if not isinstance(audio, dict):
            return "it was rendered without --audio"
        if audio.get("manifest_sha256") != plan.manifest.sha256:
            return "the voices changed since it was rendered (audio manifest differs)"
    rendered = old.get("total_duration")
    if not isinstance(rendered, (int, float)) or abs(float(rendered) - total) > 0.001:
        return f"its length {rendered} s is not the script's {total:.3f} s"
    return None


def run(
    args: argparse.Namespace,
    loaded: tuple[Any, Any, list[Any], AudioPlan | None],
    say: Callable[[str], None],
) -> int:
    """The ``remix`` command after ``cli._load_and_check`` (``loaded``) passed; ``say`` prints a
    line (only the CLI prints)."""
    from history_shorts import audio as au
    from history_shorts import cues
    from history_shorts import ffmpeg as ff
    from history_shorts import report as rp
    from history_shorts.cli import _durations, _is_shot_script
    from history_shorts.video import (
        DEFAULT_MUSIC_VOLUME,
        DEFAULT_SFX_VOLUME,
        TEMP_PREFIX,
        TOTAL_DECIMALS,
        RenderOptions,
        drop_temp,
        mux_video,
        partial_path,
    )

    began = time.perf_counter()
    script, theme, _issues, plan = loaded
    video: Path = args.video
    out: Path = args.out
    if not video.is_file():
        say(f"ERROR --video: {video} is not a file")
        return ValidationFailed.exit_code
    if out.resolve() == video.resolve():
        say("ERROR --out must differ from --video: a remix never overwrites the render it reuses")
        return ValidationFailed.exit_code
    if out.resolve().parent != video.resolve().parent:
        say("ERROR --out must be in the same folder as --video (the report's paths are relative)")
        return ValidationFailed.exit_code
    old_report = rp.report_path(video)
    try:
        old = json.loads(old_report.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        say(f"ERROR cannot read {old_report}: {exc}; render the video again instead")
        return ValidationFailed.exit_code
    music: Path | None = args.music
    if music is not None and not music.is_file():
        say(f"ERROR --music: {music} is not a file")
        return ValidationFailed.exit_code
    durations = _durations(script, theme, plan)
    total = round(sum(durations), TOTAL_DECIMALS)
    reason = stale_reason(old, script, theme, plan, total)
    if reason is not None:
        say(f"ERROR cannot remix {video.name}: {reason}; render it again")
        return ValidationFailed.exit_code
    info = ff.find_ffmpeg()
    if music is not None and not ff.has_audio(info, music):
        say(f"ERROR --music: no audio stream in {music}")
        return ValidationFailed.exit_code
    spans = None
    if _is_shot_script(
        script
    ):  # synthesized shot effects (whooshes) are placed on the shot timeline
        from history_shorts.cli import _shot_timeline

        spans, _ = _shot_timeline(script, theme, durations)
    opts = RenderOptions(
        out=out,
        music=music,
        music_volume=DEFAULT_MUSIC_VOLUME if args.music_volume is None else args.music_volume,
        sfx_volume=DEFAULT_SFX_VOLUME if args.sfx_volume is None else args.sfx_volume,
        verbose=args.verbose,
        voices=au.voice_inputs(plan, durations, theme.audio) if plan is not None else (),
        audio=theme.audio,
        sfx=cues.sfx_inputs(script, durations),
        synth=cues.synth_jobs(script, durations, theme, spans),
        cuts=cues.music_cuts(script, durations),
    )
    work = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX + "remix-"))
    partial = partial_path(out)
    try:
        mux_video(info, video, durations, theme, opts, work)
        os.replace(partial, out)
    except OSError as exc:
        partial.unlink(missing_ok=True)
        say(f"ERROR cannot write video to {out}: {exc.strerror or exc}")
        return EXIT_ERROR
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    finally:
        drop_temp(work, False)
    elapsed = time.perf_counter() - began
    data = dict(old)
    data["music_sha256"] = _sha256(music) if music is not None else None
    data["timings"] = {"remix": round(elapsed, 3), "total": round(elapsed, 3)}
    data["remixed_from"] = video.name
    data.pop("sfx_volume", None)
    if opts.sfx_volume != 1:
        data["sfx_volume"] = opts.sfx_volume
    data.pop("synth_sfx", None)
    if opts.synth:
        data["synth_sfx"] = [
            {
                "slide": script.slides[job.slide_index].id,
                "sound": job.name,
                "at_ms": job.delay_ms,
                "gain_db": job.gain_db,
                "auto": job.auto,
            }
            for job in opts.synth
        ]
    try:
        report = rp.write_report(out, data)
    except OSError as exc:
        say(f"ERROR cannot write report to {rp.report_path(out)}: {exc.strerror or exc}")
        return EXIT_ERROR
    say(f"Remixed {video.name} into {out} in {elapsed:.1f} s (picture copied, audio mixed again)")
    say(f"Report: {report}")
    return EXIT_OK
