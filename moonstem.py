"""MoonStem: a local audio stem-to-MIDI and video production workflow."""

import argparse
import hashlib
import importlib.util
import json
import logging
import math
import os
import re
import shutil
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parent
ASSETS_DIR = ROOT / "assets"
TEMPLATE_DIR = ASSETS_DIR / "templates"
DEFAULT_PRESET = TEMPLATE_DIR / "Moonlight.json"


def compiled_launcher(executable):
    appimage = os.environ.get("APPIMAGE")
    appdir = os.environ.get("APPDIR")
    if appimage and appdir and executable.resolve().is_relative_to(Path(appdir).resolve()):
        launcher = Path(appimage).resolve()
        if launcher.is_file():
            return launcher
    return executable


try:
    COMPILED_EXE = compiled_launcher(Path(__compiled__.process_exe))
except NameError:
    COMPILED_EXE = None
PROJECTS_DIR = Path.home() / "Moonstem" / "projects" if COMPILED_EXE else ROOT / "projects"
LOG = logging.getLogger("moonstem")
PROGRAMS = {
    "piano": 0, "keys": 4, "organ": 19, "guitar": 24, "bass": 33,
    "strings": 48, "violin": 40, "cello": 42, "brass": 61,
    "flute": 73, "synth": 80, "vocals": 53, "other": 0,
}
ALIASES = {
    "percussion": r"drums?|percussion|kick|snare|hi[-_ ]?hats?|cymbals?|toms?|claps?|shakers?",
    "vocals": r"vocals?|vox|voice|choir|backing|harmonies",
    "bass": r"bass|subbass|808",
    "keys": r"keys?|keyboard|electric piano",
    "piano": r"piano|grand piano",
    "guitar": r"guitars?",
    "strings": r"strings?|orchestra",
    "violin": r"violins?",
    "cello": r"cellos?",
    "organ": r"organ",
    "brass": r"brass|trumpet|trombone|horns?",
    "flute": r"flute|woodwinds?",
    "synth": r"synths?|synthesizer|pads?|lead",
}


def command_line(*args):
    if COMPILED_EXE:
        return [str(COMPILED_EXE), *map(str, args)]
    return [sys.executable, "-u", str(ROOT / "moonstem.py"), *map(str, args)]


def cancelled():
    path = os.environ.get("MOONSTEM_CANCEL_FILE")
    return bool(path and Path(path).exists())


def check_cancelled():
    if cancelled():
        raise InterruptedError("Task cancelled")


def slug(value):
    name = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:100]
    return name or "track"


def classify(name):
    for instrument, pattern in ALIASES.items():
        if re.search(rf"(?<![a-z0-9])(?:{pattern})(?![a-z0-9])", name.lower()):
            return instrument
    return "other"


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def project_config(project):
    config = read_json(project / "project.json")
    if not isinstance(config, dict):
        raise ValueError("project.json must contain a project object.")
    return config


def project_file(project, relative):
    path = (project / relative).resolve()
    if not path.is_relative_to(project.resolve()):
        raise ValueError(f"Project path escapes its folder: {relative}")
    return path


def generated_file(project, relative):
    path = project.resolve() / relative
    if not path.is_relative_to(project.resolve()) or path.resolve() != path:
        raise ValueError(f"Generated project path cannot contain a symbolic link: {relative}")
    return path


@contextmanager
def project_session(project):
    if not (project / "project.json").is_file():
        raise FileNotFoundError(f"Project configuration not found: {project}")
    # OS file locks are released even if the worker crashes or is cancelled.
    with generated_file(project, ".moonstem.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            acquire = lambda: msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            acquire()
        except OSError as exc:
            raise RuntimeError(f"Project is already being processed: {project}") from exc
        handler = logging.FileHandler(generated_file(project, "moonstem.log"), encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(handler)
        try:
            yield
        finally:
            logging.getLogger().removeHandler(handler)
            handler.close()


def ingest(project, mix, stems, art):
    """Copy byte-for-byte, flattening archive paths into safe numbered filenames."""
    if project.exists():
        raise FileExistsError(f"Project already exists: {project}")
    check_cancelled()
    if mix is not None and (not mix.is_file() or mix.suffix.lower() != ".wav"):
        raise ValueError("The original mix must be a WAV file.")
    if art is not None and (not art.is_file() or art.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}):
        raise ValueError("Choose a PNG, JPEG, WebP or BMP cover image.")
    import soundfile

    def validate_wav(path, name):
        try:
            info = soundfile.info(path)
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"Invalid or unsupported WAV: {name}") from exc
        if info.frames <= 0:
            raise ValueError(f"WAV contains no audio samples: {name}")

    if mix is not None:
        validate_wav(mix, mix.name)
    if art is not None:
        from PIL import Image
        with Image.open(art) as image:
            image.verify()
    def is_stem(name):
        path = Path(name.replace("\\", "/"))
        return path.suffix.lower() == ".wav" and not path.name.startswith("._") and "__MACOSX" not in path.parts

    stem_paths = []
    if stems.is_dir():
        stem_paths = [path for path in sorted(stems.rglob("*"))
                      if path.is_file() and is_stem(path.relative_to(stems).as_posix()) and path.resolve() != mix]
    project.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="moonstem-ingest-", dir=project.parent) as temp:
        folder = Path(temp) / "project"
        source = folder / "source"
        stem_folder = source / "stems"
        stem_folder.mkdir(parents=True)
        art_name = None
        if art:
            art_name = "cover" + art.suffix.lower()
            shutil.copyfile(art, source / art_name)
        entries = []

        def copy_stem(name, stream):
            check_cancelled()
            original = Path(name.replace("\\", "/")).name
            instrument = classify(Path(original).stem)
            stem_id = f"{len(entries) + 1:02d}-{slug(Path(original).stem)}"
            target = stem_folder / (stem_id + ".wav")
            with target.open("wb") as out:
                shutil.copyfileobj(stream, out)
            validate_wav(target, original)
            entries.append({"id": stem_id, "original": name, "instrument": instrument,
                            "audio": target.relative_to(folder).as_posix(),
                            "transcribe": instrument != "percussion"})
            LOG.info("Imported %s (%s)", original, instrument)

        if stems.is_dir():
            for path in stem_paths:
                with path.open("rb") as stream:
                    copy_stem(path.relative_to(stems).as_posix(), stream)
        elif stems.is_file() and stems.suffix.lower() == ".wav":
            with stems.open("rb") as stream:
                copy_stem(stems.name, stream)
        elif stems.is_file() and zipfile.is_zipfile(stems):
            with zipfile.ZipFile(stems) as archive:
                for entry in sorted(archive.infolist(), key=lambda item: item.filename):
                    if not entry.is_dir() and is_stem(entry.filename):
                        with archive.open(entry) as stream:
                            copy_stem(entry.filename, stream)
        else:
            raise ValueError("Provide a WAV file, folder or ZIP archive of WAV stems.")
        if not entries:
            raise ValueError("No WAV stems found.")
        if mix is None:
            reference = next((entry for entry in entries if entry["transcribe"]), entries[0])
            mix = folder / reference["audio"]
            LOG.info("Using %s for tempo/key analysis because no mix was supplied", reference["original"])
        shutil.copyfile(mix, source / "mix.wav")
        config = {"name": project.name, "mix": "source/mix.wav", "art": f"source/{art_name}" if art_name else None,
                  "master": "master.wav", "preset": "visualizer.json", "bpm_override": None,
                  "transcription": {"onset_threshold": 0.5, "frame_threshold": 0.3,
                                    "minimum_note_length": 90.0}, "stems": entries}
        write_json(folder / "project.json", config)
        settings = read_json(DEFAULT_PRESET)
        settings.update(fps=60, fit="Fit entire image", smoothing=0.5)
        write_json(folder / "visualizer.json", settings)
        check_cancelled()
        folder.rename(project)
    LOG.info("Project ready: %s", project)


def cache_record(path):
    if not path.is_file():
        return None
    try:
        record = read_json(path)
        return record if isinstance(record, dict) else None
    except (OSError, ValueError):
        return None


def cached(path, signature):
    record = cache_record(path)
    return record if record and record.get("signature") == signature else None


def analyze(project):
    check_cancelled()
    config = project_config(project)
    mix = project_file(project, config["mix"])
    destination = generated_file(project, "analysis.json")
    signature = {"version": 2, "mix": digest(mix)}
    record = cached(destination, signature)
    if record and {"bpm", "key", "duration_seconds"}.issubset(record):
        LOG.info("Using cached tempo and key analysis")
        return record

    import librosa
    import numpy as np

    LOG.info("Estimating tempo and key from the original mix")
    audio, sr = librosa.load(mix, sr=22050, mono=True)
    if not len(audio):
        raise ValueError("The original mix contains no audio samples.")
    check_cancelled()
    tempo, beats, chroma = 0.0, [], None
    if len(audio) >= 2048 and np.any(audio):
        tempo, beats = librosa.beat.beat_track(y=audio, sr=sr)
        tempo = float(np.asarray(tempo).ravel()[0])
        chroma = librosa.feature.chroma_stft(y=audio, sr=sr).mean(axis=1)
    else:
        LOG.warning("Mix is silent or too short to estimate tempo and key.")
    major = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
    minor = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
    pitches = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    scores = []
    if chroma is not None and np.std(chroma) > 1e-8:
        for mode, profile in [("major", major), ("minor", minor)]:
            for i, pitch in enumerate(pitches):
                scores.append((float(np.corrcoef(chroma, np.roll(profile, i))[0, 1]), f"{pitch} {mode}"))
        scores.sort(reverse=True)
    record = {"signature": signature, "bpm": round(tempo, 2) if math.isfinite(tempo) and tempo > 0 else None,
              "key": scores[0][1] if scores else None,
              "key_score_margin": round(scores[0][0] - scores[1][0], 3) if scores else None,
              "duration_seconds": round(len(audio) / sr, 3), "detected_beats": len(beats)}
    check_cancelled()
    write_json(destination, record)
    LOG.info("Estimated BPM: %s | Key: %s", record["bpm"], record["key"])
    return record


def write_midi(path, midi):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".mid", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        midi.write(str(temp))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def publish_midi(project, path, midi, metadata, signature):
    previous = cache_record(metadata) or {}
    if path.is_file():
        existing_hash = digest(path)
        if existing_hash != previous.get("midi_sha256"):
            backup = generated_file(project, f"daw/preserved/{path.stem}-{existing_hash}.mid")
            backup.parent.mkdir(parents=True, exist_ok=True)
            if backup.is_file() and digest(backup) != existing_hash:
                # The preserved copy may itself have been edited; give the new backup a unique name.
                with tempfile.NamedTemporaryFile(prefix=path.stem + "-", suffix=".mid", dir=backup.parent, delete=False) as stream:
                    backup = Path(stream.name)
            if not backup.is_file() or digest(backup) != existing_hash:
                with tempfile.NamedTemporaryFile(dir=backup.parent, delete=False) as stream:
                    temp = Path(stream.name)
                try:
                    shutil.copyfile(path, temp)
                    if digest(temp) != existing_hash:
                        raise RuntimeError(f"MIDI changed during backup: {path}")
                    temp.replace(backup)
                finally:
                    temp.unlink(missing_ok=True)
            LOG.warning("Preserved existing MIDI before regeneration: %s", backup)
    check_cancelled()
    write_midi(path, midi)
    output_hash = digest(path)
    write_json(metadata, {"signature": signature, "midi_sha256": output_hash})
    return output_hash


def transcription_options(settings):
    if not isinstance(settings, dict):
        raise ValueError("transcription must be a JSON object.")
    allowed = {"onset_threshold", "frame_threshold", "minimum_note_length", "minimum_frequency",
               "maximum_frequency", "multiple_pitch_bends", "melodia_trick"}
    if settings.keys() - allowed:
        raise ValueError(f"Unknown transcription settings: {', '.join(sorted(settings.keys() - allowed))}")
    for key, default in (("onset_threshold", .5), ("frame_threshold", .3)):
        value = settings.get(key, default)
        if type(value) not in (int, float) or not 0 < value <= 1:
            raise ValueError(f"{key} must be greater than zero and at most one.")
    length = settings.get("minimum_note_length", 127.7)
    if type(length) not in (int, float) or not math.isfinite(length) or length < 0:
        raise ValueError("minimum_note_length must be a finite nonnegative number.")
    for key in ("minimum_frequency", "maximum_frequency"):
        value = settings.get(key)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
            raise ValueError(f"{key} must be a positive finite frequency in Hz.")
    low, high = settings.get("minimum_frequency"), settings.get("maximum_frequency")
    if low is not None and high is not None and low > high:
        raise ValueError("minimum_frequency cannot exceed maximum_frequency.")
    for key in ("multiple_pitch_bends", "melodia_trick"):
        if key in settings and type(settings[key]) is not bool:
            raise ValueError(f"{key} must be true or false.")
    return settings


def transcribe(project):
    import pretty_midi
    from vendor.basic_pitch import ICASSP_2022_MODEL_PATH

    config = project_config(project)
    settings = transcription_options(config["transcription"])
    stems = config["stems"]
    if not isinstance(stems, list) or not stems:
        raise ValueError("Project must contain at least one stem.")
    ids = set()
    for stem in stems:
        if not isinstance(stem, dict) or not isinstance(stem.get("id"), str) or not re.fullmatch(r"[a-z0-9-]+", stem["id"]):
            raise ValueError("Invalid stem ID in project.json.")
        if stem["id"] in ids:
            raise ValueError(f"Duplicate stem ID: {stem['id']}")
        ids.add(stem["id"])
        if type(stem.get("transcribe")) is not bool or not isinstance(stem.get("instrument"), str):
            raise ValueError(f"Invalid settings for stem {stem['id']}.")
        project_file(project, stem["audio"])
    analysis = analyze(project)
    override = config.get("bpm_override")
    if override is not None and (type(override) not in (int, float) or not 20 <= override <= 400):
        raise ValueError("BPM override must be between 20 and 400.")
    bpm = float(override if override is not None else analysis["bpm"] or 120)
    if not 20 <= bpm <= 400:
        LOG.warning("Estimated tempo %s is outside the MIDI range; using 120 BPM. Set bpm_override to adjust it.", bpm)
        bpm = 120.0
    midi_dir = generated_file(project, "daw/midi")
    model_hash = digest(ICASSP_2022_MODEL_PATH)
    combined = pretty_midi.PrettyMIDI(initial_tempo=bpm, resolution=960)
    model = None
    report = []
    included = []
    for stem in stems:
        check_cancelled()
        entry = {"stem": stem["id"], "instrument": stem["instrument"], "audio": stem["audio"]}
        if not stem["transcribe"]:
            report.append({**entry, "status": "audio only", "review": "Manually arrange percussion or enable transcription in project.json."})
            continue
        name = stem["id"]
        audio = project_file(project, stem["audio"])
        output = generated_file(project, f"daw/midi/{name}.mid")
        metadata = generated_file(project, f".cache/{name}.json")
        signature = {"version": 2, "audio": digest(audio), "bpm": bpm, "model": model_hash,
                     "instrument": stem["instrument"], "settings": settings}
        previous = cached(metadata, signature)
        output_hash = digest(output) if output.is_file() else None
        if previous and output_hash and previous.get("midi_sha256") == output_hash:
            LOG.info("Using cached MIDI: %s", name)
            midi = pretty_midi.PrettyMIDI(str(output))
        else:
            if model is None:
                from vendor.basic_pitch.inference import Model, predict
                model = Model(ICASSP_2022_MODEL_PATH)
            LOG.info("Transcribing %s", name)
            _, prediction, _ = predict(audio, model, midi_tempo=bpm, cancel=cancelled, **settings)
            midi = pretty_midi.PrettyMIDI(initial_tempo=bpm, resolution=960)
            for track in prediction.instruments:
                track.name = name
                track.program = PROGRAMS.get(stem["instrument"], 0)
                if track.notes:
                    midi.instruments.append(track)
            output_hash = publish_midi(project, output, midi, metadata, signature)
        included.append((name, output_hash))
        combined.instruments.extend(midi.instruments)
        notes = [note for track in midi.instruments for note in track.notes]
        review = []
        if len(notes) < 4:
            review.append("Sparse or empty prediction")
        if stem["instrument"] in {"other", "vocals"}:
            review.append("Instrument identification or pitch interpretation uncertain")
        report.append({**entry, "status": "MIDI ready", "notes": len(notes),
                       "midi": output.relative_to(project).as_posix(),
                       "review": "; ".join(review) or "Listen and check transcription"})
    if len(combined.instruments) > 15:
        LOG.warning("More than 15 melodic tracks: MIDI channels will be reused. Import individual MIDI files for independent bends.")
    combined_path = generated_file(project, "daw/combined.mid")
    combined_meta = generated_file(project, ".cache/_combined.json")
    combined_signature = {"version": 1, "bpm": bpm, "midi": [list(item) for item in included]}
    previous = cached(combined_meta, combined_signature)
    if not (previous and combined_path.is_file() and previous.get("midi_sha256") == digest(combined_path)):
        publish_midi(project, combined_path, combined, combined_meta, combined_signature)
    enabled = {name for name, _ in included}
    for output in midi_dir.glob("*.mid"):
        if output.stem not in enabled and re.fullmatch(r"[a-z0-9-]+", output.stem):
            output = generated_file(project, f"daw/midi/{output.name}")
            metadata = generated_file(project, f".cache/{output.stem}.json")
            previous = cache_record(metadata)
            if previous and output.is_file() and previous.get("midi_sha256") == digest(output):
                output.unlink()
                metadata.unlink(missing_ok=True)
            elif output.is_file():
                LOG.warning("Existing MIDI belongs to a disabled or removed stem and was retained: %s", output)
    write_json(generated_file(project, "daw/review.json"), {"bpm": bpm, "key": analysis["key"], "stems": report})
    LOG.info("DAW MIDI files ready in %s", project / "daw")
    return report


def prepare(project):
    report = transcribe(project)
    info = read_json(project / "daw" / "review.json")
    lines = [f"# {project.name} — DAW handoff", "", f"Tempo: {info['bpm']} BPM (estimate/override)",
             f"Estimated key: {info['key'] or 'unknown'}", "",
             "1. Set the DAW project tempo before importing MIDI.",
             "2. Import original WAVs at time zero. Keep the mix as a muted reference.",
             "3. Import `combined.mid` or the individual files onto separate instrument tracks at time zero.",
             "4. Check note timing, pitch bends and tempo; replace instruments, arrange, mix and master.",
             "5. Export the entire song as `master.wav` in the project root.", "",
             "| Stem | Audio file | MIDI file | Review |", "| --- | --- | --- | --- |"]
    for entry in report:
        midi = entry.get("midi", "—").removeprefix("daw/")
        lines.append(f"| {entry['stem']} | `../{entry['audio']}` | `{midi}` | {entry['review']} |")
    generated_file(project, "daw/README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    LOG.info("Open %s for the DAW handoff", project / "daw" / "README.md")


def resolve_template(value, project=None):
    if value is True:
        return project_file(project, project_config(project)["preset"]) if project else DEFAULT_PRESET
    path = Path(value)
    if path.is_file():
        return path.resolve()
    if path.parent == Path(".") and path.suffix.lower() in ("", ".json"):
        for template in sorted(TEMPLATE_DIR.glob("*.json")):
            if template.stem.casefold() == path.stem.casefold():
                return template
    raise FileNotFoundError(f"Unknown visualizer template: {value}")


def render(project=None, master=None, art=None, output=None, visualizer=None, preview=None, still=False, at=10.0):
    from visualizer import Settings, analyze as spectrum, background, frame, render as video, render_static

    check_cancelled()
    if project:
        config = project_config(project)
        master = master or project_file(project, config["master"])
        if art is None and config.get("art"):
            art = project_file(project, config["art"])
    if master is None or not master.is_file():
        raise FileNotFoundError(f"Audio input not found: {master}. Supply --input or export master.wav into your project.")
    if art is not None and not art.is_file():
        raise FileNotFoundError(f"Artwork not found: {art}")
    preset = resolve_template(visualizer, project) if visualizer is not None and visualizer is not False else None
    preset_bytes = preset.read_bytes() if preset else None
    settings = Settings(**json.loads(preset_bytes.decode("utf-8-sig"))) if preset_bytes is not None else Settings()
    if preview is not None and (not math.isfinite(preview) or preview <= 0):
        raise ValueError("Preview length must be finite and positive.")
    if not math.isfinite(at) or at < 0:
        raise ValueError("Still timestamp must be finite and nonnegative.")
    default_output = output is None
    if default_output:
        name = "preview.png" if still else "preview.mp4" if preview is not None else "master.mp4"
        output = generated_file(project, f"video/{name}") if project else master.with_name(master.stem + ("-preview.png" if still else "-preview.mp4" if preview is not None else ".mp4"))
    output = output.resolve()
    if output.suffix.lower() != (".png" if still else ".mp4"):
        raise ValueError("Output must be PNG for --still or MP4 for video.")
    if output == master.resolve() or (art is not None and output == art.resolve()):
        raise ValueError("Output must differ from the source files.")
    if project and output.is_relative_to(project_file(project, "source")):
        raise ValueError("Video exports cannot overwrite a project's source files.")
    if not project and default_output and output.exists():
        raise FileExistsError(f"Output already exists: {output}. Specify --output to replace it.")
    output.parent.mkdir(parents=True, exist_ok=True)
    meta = generated_file(project, f"video/{output.stem}.json") if project and default_output and not still else None
    signature = {"version": 3 if preset else 4, "master": digest(master), "art": digest(art) if art else None,
                 "preset": hashlib.sha256(preset_bytes).hexdigest() if preset_bytes is not None else None,
                 "preview": preview} if meta else None
    previous = cached(meta, signature) if meta else None
    if previous and output.is_file() and digest(output) == previous.get("video_sha256"):
        LOG.info("Using cached video: %s", output)
        return

    def progress(amount, message):
        print(f"\r{amount:5.0%} {message:<45}", end="", flush=True)

    if still:
        image = background(art, settings.width, settings.height, settings.fit)
        if preset:
            data, duration = spectrum(master, settings.fps, progress, settings.smoothing, cancelled)
            at = min(at, duration)
            image = frame(image, data[min(int(at * settings.fps), len(data) - 1)], settings, at)
        check_cancelled()
        with tempfile.NamedTemporaryFile(suffix=".png", dir=output.parent, delete=False) as stream:
            temp = Path(stream.name)
        try:
            image.save(temp)
            temp.replace(output)
        finally:
            temp.unlink(missing_ok=True)
    elif preset:
        video(master, art, output, settings, limit=preview, progress=progress, cancel=cancelled)
        print()
    else:
        LOG.info("Rendering video with static artwork")
        render_static(master, art, output, settings, limit=preview, cancel=cancelled)
    if meta:
        try:
            unchanged = (digest(master) == signature["master"]
                         and (not art or digest(art) == signature["art"])
                         and (not preset or digest(preset) == signature["preset"]))
        except OSError:
            unchanged = False
        if unchanged:
            write_json(meta, {"signature": signature, "video_sha256": digest(output)})
        else:
            meta.unlink(missing_ok=True)
            LOG.warning("Render inputs changed during export. The result was saved, but rerun to use the current inputs.")
    LOG.info("Saved %s", output)


def launch_gui(project=None, studio=False):
    if importlib.util.find_spec("tkinter") is None:
        raise RuntimeError("Tkinter is missing. Install Python with Tcl/Tk support or use the CLI.")
    if not studio:
        from gui import launch
        launch()
        return
    from visualizer import gui
    if project:
        config = project_config(project)
        audio = project_file(project, config["master"])
        if not audio.is_file():
            audio = project_file(project, config["mix"])
        art = project_file(project, config["art"]) if config.get("art") else None
        gui(audio, art, project_file(project, config["preset"]))
    else:
        gui()


def main(argv=None):
    if sys.version_info < (3, 11):
        print("MoonStem requires Python 3.11 or newer.", file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-m", "--mode", choices=("gui", "midi", "video"), required=True, help="Select the workflow mode")
    parser.add_argument("-i", "--input", type=Path, help="WAV/ZIP/stem folder for MIDI, or audio file for video")
    parser.add_argument("--project", type=Path, nargs="+", help="Project folder(s), or new MIDI project destination")
    parser.add_argument("--mix", type=Path, help="Original mix for MIDI tempo/key estimation")
    parser.add_argument("--art", type=Path, help="Optional cover artwork")
    parser.add_argument("-o", "--output", type=Path, help="MP4 or PNG output path (video mode)")
    parser.add_argument("--visualizer", nargs="?", const=True, metavar="TEMPLATE", help="Enable the visualizer, optionally select a template name or JSON path")
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument("--preview-seconds", type=float, help="Render a short test clip")
    preview.add_argument("--still", action="store_true", help="Render a single PNG preview")
    parser.add_argument("--at", type=float, help="Still preview time in seconds (default: 10)")
    stages = parser.add_mutually_exclusive_group()
    stages.add_argument("--import-only", action="store_true", help="Import MIDI project without transcription")
    stages.add_argument("--analyze-only", action="store_true", help="Estimate BPM and key only")
    parser.add_argument("--studio", action="store_true", help="Open visualizer studio in GUI mode")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        if args.at is not None and (args.mode != "video" or not args.still):
            parser.error("--at requires -m video --still")
        projects = [path.resolve() for path in args.project or []]
        at = args.at if args.at is not None else 10.0
        if args.mode == "gui":
            if args.input or args.mix or args.art or args.output or args.visualizer is not None or args.preview_seconds is not None or args.still or args.import_only or args.analyze_only:
                parser.error("GUI mode accepts --studio and an optional --project for the studio.")
            if len(projects) > 1 or (projects and not args.studio):
                parser.error("Use --studio with one project to open project artwork and audio.")
            launch_gui(projects[0] if projects else None, args.studio)
            return 0
        if args.studio:
            parser.error("--studio requires -m gui")
        if args.mode == "midi":
            if args.output or args.visualizer is not None or args.preview_seconds is not None or args.still:
                parser.error("Video options require -m video")
            if args.input:
                if len(projects) > 1:
                    parser.error("One input can create only one project")
                project = projects[0] if projects else PROJECTS_DIR / slug(args.input.stem)
                ingest(project, args.mix.resolve() if args.mix else None, args.input.resolve(), args.art.resolve() if args.art else None)
                projects = [project]
            elif not projects or args.mix or args.art or args.import_only:
                parser.error("Provide --input to create a MIDI project or --project to process an existing project")
            if args.import_only:
                return 0
        else:
            if args.mix or args.import_only or args.analyze_only:
                parser.error("MIDI import and analysis options require -m midi")
            if not projects and not args.input:
                parser.error("Video mode requires --input or --project")
            if len(projects) > 1 and (args.input or args.output or args.art):
                parser.error("Input, output and artwork overrides require a single project")
        failures = 0
        for project in projects or [None]:
            try:
                if args.mode == "video":
                    if project:
                        with project_session(project):
                            render(project, args.input, args.art, args.output, args.visualizer, args.preview_seconds, args.still, at)
                    else:
                        render(None, args.input, args.art, args.output, args.visualizer, args.preview_seconds, args.still, at)
                else:
                    with project_session(project):
                        (analyze if args.analyze_only else prepare)(project)
            except InterruptedError as exc:
                LOG.warning("%s", exc)
                return 1
            except Exception:
                LOG.exception("%s failed for %s", args.mode, project or args.input)
                failures += 1
        return int(bool(failures))
    except (Exception, KeyboardInterrupt) as exc:
        LOG.error("%s: %s", type(exc).__name__, exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
