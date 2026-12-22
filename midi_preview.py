"""Optional offline FluidSynth rendering from existing exported MIDI files."""

import logging
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile

LOG = logging.getLogger("moonstem")
PREVIEW_DEFAULTS = {"enabled": False, "individual": False, "soundfont": None, "executable": None,
                    "sample_rate": 48000, "gain": .2}


def preview_options(*overrides: dict) -> dict:
    settings = PREVIEW_DEFAULTS.copy()
    for values in overrides:
        if not isinstance(values, dict) or values.keys() - settings.keys():
            raise ValueError(f"Invalid preview settings: {values}")
        settings.update(values)
    for key in ("enabled", "individual"):
        if type(settings[key]) is not bool:
            raise ValueError(f"Preview {key} must be true or false.")
    for key in ("soundfont", "executable"):
        value = settings[key]
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"Preview {key} must be a nonempty string or null.")
    rate, gain = settings["sample_rate"], settings["gain"]
    if type(rate) is not int or not 8000 <= rate <= 96000:
        raise ValueError("Preview sample_rate must be an integer from 8000 to 96000 Hz.")
    if type(gain) not in (int, float) or not math.isfinite(gain) or not 0 < gain < 10:
        raise ValueError("Preview gain must be finite and between 0 and 10 (exclusive).")
    if settings["individual"]:
        settings["enabled"] = True
    return settings


def render_midi(executable: str, soundfont: Path, midi: Path, output: Path, settings: dict, cancel=lambda: False) -> None:
    """Render from MIDI time zero, with cooperative cancellation and no audio device."""
    if cancel():
        raise InterruptedError("Preview rendering cancelled")
    command = [executable, "-n", "-i", "-q", "-r", str(settings["sample_rate"]), "-g", str(settings["gain"]),
               "-T", "wav", "-O", "s16", "-F", str(output), str(soundfont), str(midi)]
    with tempfile.TemporaryFile() as logs:
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=logs, stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as process:
            try:
                while True:
                    if cancel():
                        raise InterruptedError("Preview rendering cancelled")
                    try:
                        process.wait(timeout=.1)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                if process.returncode:
                    logs.seek(0)
                    raise RuntimeError(logs.read().decode(errors="replace").strip()[-4000:] or f"FluidSynth exited {process.returncode}")
            except BaseException:
                if process.poll() is None:
                    process.kill()
                process.wait()
                raise
    if cancel():
        raise InterruptedError("Preview rendering cancelled")
    if not output.is_file():
        raise RuntimeError("FluidSynth did not create an audio file.")
    info = soundfile.info(output)
    if info.format != "WAV" or info.samplerate != settings["sample_rate"] or info.channels != 2 or info.frames <= 0:
        raise RuntimeError(f"Unexpected FluidSynth output: {info}")


def pad_preview(path: Path, frames: int, cancel=lambda: False) -> None:
    """Pad an exported WAV to the common arrangement length, retaining leading silence and tails."""
    with soundfile.SoundFile(path, mode="r+") as audio:
        remaining = frames - len(audio)
        if remaining <= 0:
            return
        audio.seek(0, os.SEEK_END)
        silence = np.zeros((min(65536, remaining), audio.channels), dtype=np.int16)
        while remaining:
            if cancel():
                raise InterruptedError("Preview rendering cancelled")
            count = min(remaining, len(silence))
            audio.write(silence[:count])
            remaining -= count


def render_previews(project: Path, config: dict, overrides: dict, cancel=lambda: False) -> bool:
    """Render arrangement and optional individual previews; skip unavailable optional tools."""
    from moonstem import cache_record, generated_file, project_file, project_input_file

    settings = preview_options(config.get("preview", {}), overrides)
    if not settings["enabled"]:
        return True
    font_value = settings["soundfont"] or os.environ.get("MOONSTEM_SOUNDFONT")
    if not font_value:
        LOG.warning("Audio preview skipped: configure a GM SF2 soundfont with --soundfont or MOONSTEM_SOUNDFONT.")
        return False
    soundfont = (project / Path(font_value).expanduser()).resolve()
    if not soundfont.is_file() or soundfont.suffix.lower() != ".sf2":
        LOG.warning("Audio preview skipped: SF2 soundfont not found: %s", soundfont)
        return False
    executable_value = settings["executable"] or os.environ.get("MOONSTEM_FLUIDSYNTH") or "fluidsynth"
    executable_path = (project / Path(executable_value).expanduser()).resolve()
    executable = str(executable_path) if executable_path.is_file() else shutil.which(executable_value)
    if not executable:
        LOG.warning("Audio preview skipped: FluidSynth is unavailable. Install it or configure preview.executable.")
        return False
    review = cache_record(project / ".cache/review.json") or cache_record(project / "daw/review.json") or {}
    if review.get("combined_error"):
        LOG.warning("Audio preview skipped: the last MIDI preparation could not create a valid combined arrangement.")
        return False
    combined = project_file(project, "midi/combined.mid")
    if not combined.is_file():
        combined = project_file(project, "daw/combined.mid")
    if not combined.is_file():
        LOG.warning("Audio preview skipped: prepare MIDI to create %s first.", combined)
        return False
    outputs = [(combined, generated_file(project, "midi/previews/arrangement.wav"))]
    if settings["individual"]:
        tracks = [project_file(project, entry["midi"]) for entry in review.get("stems", []) if entry.get("status") == "MIDI ready" and entry.get("midi")]
        if not tracks:
            tracks = sorted(path for path in (project / "midi").glob("*.mid")
                            if path.stem not in {"combined", "melody"})
            if not tracks:
                tracks = sorted((project / "daw/midi/cleaned").glob("*.mid")) or sorted((project / "daw/midi").glob("*.mid"))
        for track in tracks:
            track = project_file(project, track)
            if track.is_file():
                outputs.append((track, generated_file(project, f"midi/previews/individual/{track.stem}.wav")))
            else:
                LOG.warning("Skipping missing individual MIDI: %s", track)
    output_dir = generated_file(project, "midi/previews")
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        analysis = cache_record(project / "analysis.json") or {}
        duration = analysis.get("duration_seconds", config.get("source_duration", 0))
        target_frames = math.ceil(duration * settings["sample_rate"])
        if config.get("mix"):
            reference = project_input_file(project, config, "mix")
            if reference.is_file():
                try:
                    info = soundfile.info(reference)
                    target_frames = math.ceil(info.duration * settings["sample_rate"])
                except (OSError, RuntimeError) as exc:
                    LOG.warning("Reference duration unavailable; using rendered MIDI length: %s", exc)
        with tempfile.TemporaryDirectory(prefix="render-", dir=output_dir) as temp:
            staged = []
            for index, (midi, destination) in enumerate(outputs):
                if cancel():
                    raise InterruptedError("Preview rendering cancelled")
                output = Path(temp) / f"{index}.wav"
                LOG.info("Rendering audio preview: %s", destination.name)
                render_midi(executable, soundfont, midi, output, settings, cancel)
                target_frames = max(target_frames, soundfile.info(output).frames)
                staged.append((output, destination))
            for output, _ in staged:
                pad_preview(output, target_frames, cancel)
            if cancel():
                raise InterruptedError("Preview rendering cancelled")
            for output, destination in staged:
                destination.parent.mkdir(parents=True, exist_ok=True)
                output.replace(destination)
        LOG.info("Saved %s synchronized WAV preview(s) at %s Hz in %s", len(outputs), settings["sample_rate"], output_dir)
        return True
    except InterruptedError:
        raise
    except (OSError, ValueError, RuntimeError) as exc:
        LOG.warning("Audio preview could not be rendered: %s", exc)
        return False
