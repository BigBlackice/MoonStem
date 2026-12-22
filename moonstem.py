"""MoonStem: local stem separation, MIDI preparation and video production."""

# Nuitka 4.4.3 discovers TkDnD's Tcl 8 directories. Include the Tcl 9 variants
# when compiling with a Tcl 9 Python distribution.
# nuitka-project-if: __import__("importlib.util", fromlist=["find_spec"]).find_spec("tkinter") is not None and __import__("tkinter").TclVersion >= 9:
#    nuitka-project: --user-package-configuration-file={MAIN_DIRECTORY}/installer/tkdnd-tcl9.nuitka-package.config.yml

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
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from midi_profiles import BASIC_PITCH_DEFAULTS, effective_midi_mapping, effective_profile, transcription_options


ROOT = Path(__file__).resolve().parent
ASSETS_DIR = ROOT / "assets"
TEMPLATE_DIR = ASSETS_DIR / "templates"
DEFAULT_PRESET = TEMPLATE_DIR / "Moonlight.json"
PROFILE_DIR = ASSETS_DIR / "profiles"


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
PROJECTS_DIR = Path.home() / "MoonStem" / "projects"
STEMS_DIR = PROJECTS_DIR.parent / "stems"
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


def detach_private_console():
    """Close the console created for a Windows GUI launch from Explorer."""
    if os.name != "nt" or COMPILED_EXE is None:
        return

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    processes = (wintypes.DWORD * 2)()
    # A terminal launch shares its console with the shell. Only detach a
    # console which belongs exclusively to this application.
    if kernel32.GetConsoleProcessList(processes, len(processes)) != 1 or processes[0] != os.getpid():
        return
    console_streams = [name for name in ("stdin", "stdout", "stderr")
                       if getattr(sys, name) is not None and getattr(sys, name).isatty()]
    if kernel32.FreeConsole():
        for name in console_streams:
            setattr(sys, name, open(os.devnull, "r" if name == "stdin" else "w", encoding="utf-8"))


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
    if config.get("moonstem_project", 1) != 1:
        raise ValueError("Unsupported MoonStem project format.")
    return config


def project_file(project, relative):
    path = (project / relative).resolve()
    if not path.is_relative_to(project.resolve()):
        raise ValueError(f"Project path escapes its folder: {relative}")
    return path


def unique_project(parent, name):
    base = slug(name)
    path = parent / base
    number = 2
    while path.exists() or path.is_symlink():
        path = parent / f"{base}-{number}"
        number += 1
    return path


def project_input_file(project, config, key):
    value = config.get(key)
    if not value:
        return None
    path = Path(value)
    if config.get("stem_source") and path.is_absolute():
        return path.resolve()
    return project_file(project, value)


def project_inputs(project):
    config = project_config(project)
    stems = config["stems"]
    if not isinstance(stems, list) or not stems:
        raise ValueError("Project contains no imported stems.")
    if not isinstance(config.get("transcription", {}), dict):
        raise ValueError("Invalid MoonStem project transcription settings.")
    source = config.get("stem_source")
    if not source:
        stem_paths = [project_file(project, stem["audio"]) for stem in stems]
        source = os.path.commonpath([str(path.parent) for path in stem_paths])
    master = project_file(project, config["master"])
    if config.get("preset"):
        project_file(project, config["preset"])
    return {
        "mix": str(project_input_file(project, config, "mix") or ""),
        "stems": source,
        "art": str(project_input_file(project, config, "art") or ""),
        "master": str(master) if master.is_file() else "",
    }, len(stems)


def generated_file(project, relative):
    path = project.resolve() / relative
    if not path.is_relative_to(project.resolve()) or path.resolve() != path:
        raise ValueError(f"Generated project path cannot contain a symbolic link: {relative}")
    return path


@contextmanager
def project_lock(project):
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
        yield


@contextmanager
def project_session(project):
    if not (project / "project.json").is_file():
        raise FileNotFoundError(f"Project configuration not found: {project}")
    with project_lock(project):
        handler = logging.FileHandler(generated_file(project, "moonstem.log"), encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(handler)
        try:
            yield
        finally:
            logging.getLogger().removeHandler(handler)
            handler.close()


def validate_import_destination(project):
    if project.is_dir():
        for name in ("project.json", "source", "visualizer.json", "analysis.json", "daw", "midi", "video", ".cache", "moonstem.log"):
            path = project / name
            if path.exists() or path.is_symlink():
                raise FileExistsError(f"Project destination already contains {name}: {project}")
    elif project.exists() or project.is_symlink():
        raise FileExistsError(f"Project destination must be a folder: {project}")
    elif not project.parent.is_dir():
        raise FileNotFoundError(f"Project parent folder does not exist: {project.parent}")


def combine_stems(stems, output):
    if len(stems) == 1:
        shutil.copyfile(stems[0], output)
        return

    import numpy as np
    import soundfile
    from scipy.signal import resample_poly

    metadata = [soundfile.info(path) for path in stems]
    sample_rate = max(info.samplerate for info in metadata)
    channels = min(2, max(info.channels for info in metadata))
    frames = max((info.frames * sample_rate + info.samplerate - 1) // info.samplerate for info in metadata)
    mix = np.zeros((frames, channels), dtype=np.float32)
    for path in stems:
        check_cancelled()
        audio, rate = soundfile.read(path, dtype="float32", always_2d=True)
        if audio.shape[1] > 2:
            audio = audio.mean(axis=1, keepdims=True)
        if rate != sample_rate:
            divisor = math.gcd(rate, sample_rate)
            audio = resample_poly(audio, sample_rate // divisor, rate // divisor, axis=0)
        mix[:len(audio)] += audio

    if not np.isfinite(mix).all():
        raise ValueError("The generated mix contains invalid audio samples.")
    peak = max(abs(float(mix.min())), abs(float(mix.max())))
    if peak > 1:
        mix *= 0.99 / peak
    check_cancelled()
    soundfile.write(output, mix, sample_rate, subtype="PCM_24")


@contextmanager
def stem_files(project, config):
    """Resolve linked audio and materialize archive members only for the current job."""
    stems = config["stems"]
    archive_path = config.get("stem_source")
    if not archive_path or not any("archive_index" in stem for stem in stems):
        paths = {}
        for stem in stems:
            path = Path(stem["audio"])
            if not (archive_path and path.is_absolute()):
                path = project_file(project, path)
            paths[stem["id"]] = path.resolve()
        for path in paths.values():
            if not path.is_file():
                raise FileNotFoundError(f"Source audio not found: {path}")
        yield paths
        return
    with tempfile.TemporaryDirectory(prefix="moonstem-stems-") as temp, zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        paths = {}
        for index, stem in enumerate(stems):
            check_cancelled()
            member_index = stem["archive_index"]
            if type(member_index) is not int or not 0 <= member_index < len(members):
                raise ValueError(f"ZIP source changed: {archive_path}")
            member = members[member_index]
            if member.filename != stem["audio"] or member.is_dir():
                raise ValueError(f"ZIP source changed: {archive_path}")
            target = Path(temp) / f"{index}.wav"
            with archive.open(member) as stream, target.open("wb") as out:
                while chunk := stream.read(1024 * 1024):
                    check_cancelled()
                    out.write(chunk)
            paths[stem["id"]] = target
        yield paths


def ingest(project, mix, stems, art):
    """Save links to source audio; ZIP files are extracted temporarily when needed."""
    validate_import_destination(project)
    check_cancelled()
    stems = stems.resolve()
    mix = mix.resolve() if mix else None
    art = art.resolve() if art else None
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
        return info.duration

    if art:
        from PIL import Image
        with Image.open(art) as image:
            image.verify()

    def is_stem(name):
        path = Path(name.replace("\\", "/"))
        return path.suffix.lower() == ".wav" and not path.name.startswith("._") and "__MACOSX" not in path.parts

    entries = []

    def add_stem(name, audio, **extra):
        original = Path(name.replace("\\", "/")).name
        instrument = classify(Path(original).stem)
        stem_id = f"{len(entries) + 1:02d}-{slug(Path(original).stem)}"
        entries.append({"id": stem_id, "original": name, "instrument": instrument,
                        "audio": str(audio), "transcribe": instrument != "percussion", **extra})

    if stems.is_dir():
        for path in sorted(stems.rglob("*")):
            if path.is_file() and is_stem(path.relative_to(stems).as_posix()) and path.resolve() != mix:
                add_stem(path.relative_to(stems).as_posix(), path.resolve())
    elif stems.is_file() and stems.suffix.lower() == ".wav":
        add_stem(stems.name, stems)
    elif stems.is_file() and zipfile.is_zipfile(stems):
        with zipfile.ZipFile(stems) as archive:
            for index, entry in sorted(enumerate(archive.infolist()), key=lambda pair: pair[1].filename):
                if not entry.is_dir() and is_stem(entry.filename):
                    add_stem(entry.filename, entry.filename, archive_index=index)
    else:
        raise ValueError("Provide a WAV file, folder or ZIP archive of WAV stems.")
    if not entries:
        raise ValueError("No WAV stems found.")
    if mix is None and len(entries) == 1 and "archive_index" not in entries[0]:
        mix = Path(entries[0]["audio"])
    config = {"moonstem_project": 1, "name": project.name, "stem_source": str(stems),
              "mix": str(mix) if mix else None, "art": str(art) if art else None,
              "master": "master.wav", "bpm_override": None,
              "profile_schema": 1, "transcription": {}, "cleanup": {}, "gm_mapping": True,
              "midi_fallback": {"program": 0, "is_drum": False},
              "preview": {"enabled": False, "individual": False, "soundfont": None, "sample_rate": 48000, "gain": .2},
              "stems": entries}
    with stem_files(project, config) as paths:
        durations = []
        for stem in entries:
            check_cancelled()
            durations.append(validate_wav(paths[stem["id"]], stem["original"]))
            LOG.info("Linked %s (%s)", stem["original"], stem["instrument"])
        config["source_duration"] = validate_wav(mix, mix.name) if mix else max(durations)
    check_cancelled()
    with tempfile.TemporaryDirectory(prefix="moonstem-ingest-", dir=project if project.is_dir() else project.parent) as temp:
        folder = Path(temp) / "project"
        folder.mkdir()
        write_json(folder / "project.json", config)
        if project.is_dir():
            with project_lock(project):
                validate_import_destination(project)
                (folder / "project.json").rename(project / "project.json")
        else:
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


def analyze(project, audio_paths=None):
    check_cancelled()
    config = project_config(project)
    mix = project_input_file(project, config, "mix")
    if mix is None and audio_paths is None:
        with stem_files(project, config) as paths:
            return analyze(project, paths)
    destination = generated_file(project, "analysis.json")
    signature = {"version": 2, "mix": digest(mix)} if mix else {
        "version": 3, "stems": [digest(path) for path in audio_paths.values()]}
    record = cached(destination, signature)
    if record and {"bpm", "key", "duration_seconds"}.issubset(record):
        LOG.info("Using cached tempo and key analysis")
        return record
    if mix is not None:
        return analyze_mix(mix, destination, signature)
    with tempfile.TemporaryDirectory(prefix="moonstem-mix-") as temp:
        LOG.info("Creating a temporary reference mix")
        mix = Path(temp) / "mix.wav"
        combine_stems(list(audio_paths.values()), mix)
        return analyze_mix(mix, destination, signature)


def analyze_mix(mix, destination, signature):
    import librosa
    import numpy as np

    LOG.info("Estimating tempo and key from the reference mix")
    audio, sr = librosa.load(mix, sr=22050, mono=True)
    if not len(audio):
        raise ValueError("The reference mix contains no audio samples.")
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


def write_midi(path, midi, channel_safe=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".mid", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        if channel_safe:
            from gm_midi import write_channel_midi
            write_channel_midi(midi, temp)
        else:
            midi.write(str(temp))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def preserve_edited_midi(project, path, previous):
    if not path.is_file():
        return
    existing_hash = digest(path)
    if existing_hash == previous.get("midi_sha256"):
        return
    backup = generated_file(project, f".cache/preserved/{path.stem}-{existing_hash}.mid")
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


def publish_midi(project, path, midi, metadata, signature, channel_safe=False):
    previous = cache_record(metadata) or {}
    preserve_edited_midi(project, path, previous)
    check_cancelled()
    write_midi(path, midi, channel_safe)
    output_hash = digest(path)
    write_json(metadata, {"signature": signature, "midi_sha256": output_hash})
    return output_hash


def save_midi_variant(project, relative, metadata, midi, signature, reuse=True, channel_safe=True):
    path = generated_file(project, relative)
    record = generated_file(project, metadata)
    previous = cached(record, signature) if reuse else None
    if previous and path.is_file() and previous.get("midi_sha256") == digest(path):
        return previous["midi_sha256"]
    return publish_midi(project, path, midi, record, signature, channel_safe)


def remove_cached_midi(project, path, metadata):
    record = cache_record(metadata)
    if path.is_file() and record:
        preserve_edited_midi(project, path, record)
        path.unlink()
        metadata.unlink(missing_ok=True)
    elif path.is_file():
        LOG.warning("Retained untracked MIDI: %s", path)


def prune_midi(project, folder, cache_folder, enabled):
    for path in generated_file(project, folder).glob("*.mid"):
        if path.stem in enabled or not re.fullmatch(r"[a-z0-9-]+", path.stem):
            continue
        path = generated_file(project, f"{folder}/{path.name}")
        metadata = generated_file(project, f"{cache_folder}/{path.stem}.json")
        remove_cached_midi(project, path, metadata)


def cached_raw_midi(project, name):
    raw = generated_file(project, f".cache/raw/{name}.mid")
    if raw.is_file():
        return raw
    legacy = project_file(project, f"daw/midi/raw/{name}.mid")
    if legacy.is_file():
        raw.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=raw.parent, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            shutil.copyfile(legacy, temporary)
            temporary.replace(raw)
        finally:
            temporary.unlink(missing_ok=True)
    return raw


def archive_legacy_daw(project):
    old = generated_file(project, "daw")
    if old.is_dir():
        cache = generated_file(project, ".cache")
        cache.mkdir(exist_ok=True)
        destination = unique_project(cache, "legacy-daw")
        old.rename(destination)
        LOG.info("Previous DAW files preserved in %s", destination)


def transcribe(project: Path, **options):
    with stem_files(project, project_config(project)) as paths:
        return transcribe_stems(project, paths, **options)


def transcribe_stems(project: Path, audio_paths, *, profile: str | None = None, profile_dir: Path | None = None,
               no_cleanup: bool = False, cleanup_only: bool = False, extract_melody: bool | None = None,
               no_cache: bool = False, force_transcription: bool = False, compare: bool = False,
               no_gm_mapping: bool = False) -> list[dict]:
    """Prepare raw, cleaned and optional melody MIDI using independent inference and output caches."""
    from copy import deepcopy
    import pretty_midi
    from gm_midi import apply_mapping, allocate_channels, ChannelExhaustionError
    from midi_cleanup import clean_midi, melody_midi, note_stats
    from midi_prediction import prediction_signature, load_predictions, save_predictions, decode_midi, prediction_evidence
    from vendor.basic_pitch import ICASSP_2022_MODEL_PATH

    config = project_config(project)
    if type(config.get("gm_mapping", True)) is not bool:
        raise ValueError("gm_mapping must be true or false.")
    gm_enabled = config.get("gm_mapping", True) and not no_gm_mapping
    transcription_options(config.get("transcription", {}))
    stems = config["stems"]
    if not isinstance(stems, list) or not stems:
        raise ValueError("Project must contain at least one stem.")
    if profile_dir is not None and not profile_dir.is_dir():
        raise FileNotFoundError(f"Profile directory not found: {profile_dir}")
    ids, profiles = set(), {}
    for stem in stems:
        if not isinstance(stem, dict) or not isinstance(stem.get("id"), str) or not re.fullmatch(r"[a-z0-9-]+", stem["id"]):
            raise ValueError("Invalid stem ID in project.json.")
        if stem["id"] in {"combined", "melody"}:
            raise ValueError(f"Reserved MIDI filename cannot be used as a stem ID: {stem['id']}")
        if stem["id"] in ids:
            raise ValueError(f"Duplicate stem ID: {stem['id']}")
        ids.add(stem["id"])
        if type(stem.get("transcribe")) is not bool or not isinstance(stem.get("instrument"), str):
            raise ValueError(f"Invalid settings for stem {stem['id']}.")
        selected = effective_profile(stem, config, PROFILE_DIR, profile_dir, profile)
        mapping, fallback = effective_midi_mapping(selected[0], stem, config, PROFILE_DIR, profile_dir)
        profiles[stem["id"]] = (*selected, mapping, fallback)
    analysis = analyze(project, audio_paths)
    override = config.get("bpm_override")
    if override is not None and (type(override) not in (int, float) or not 20 <= override <= 400):
        raise ValueError("BPM override must be between 20 and 400.")
    bpm = float(override if override is not None else analysis["bpm"] or 120)
    if not 20 <= bpm <= 400:
        LOG.warning("Estimated tempo %s is outside the MIDI range; using 120 BPM. Set bpm_override to adjust it.", bpm)
        bpm = 120.0
    model_hash = None if cleanup_only else digest(ICASSP_2022_MODEL_PATH)
    combined = None
    combined_melody = None
    combined_tempo = None
    model = None
    report, included, melodies = [], [], []
    run_started = time.monotonic()
    for stem in stems:
        check_cancelled()
        started = time.monotonic()
        name = stem["id"]
        selected_profile, settings, cleanup, mapping, fallback = profiles[name]
        if no_cleanup:
            cleanup["enabled"] = False
        if extract_melody is not None:
            cleanup["extract_melody"] = extract_melody
        want_melody = compare or cleanup["extract_melody"]
        entry = {"stem": name, "original_filename": stem.get("original", name), "instrument": stem["instrument"], "audio": (f"{config['stem_source']}!/{stem['audio']}" if "archive_index" in stem else stem["audio"]),
                 "profile": selected_profile, "configuration": {"transcription": settings, "cleanup": cleanup,
                                                                  "midi": mapping if gm_enabled else None}}
        LOG.debug("Effective profile for %s: %s", name, entry["configuration"])
        if not stem["transcribe"]:
            report.append({**entry, "status": "audio only", "review": "Manually arrange percussion or enable transcription in project.json."})
            continue
        audio = audio_paths[name]
        audio_hash = digest(audio)
        program = PROGRAMS.get(stem["instrument"], 0)
        raw_path = cached_raw_midi(project, name)
        raw_meta = generated_file(project, f".cache/raw/{name}.json")
        previous_raw = cache_record(raw_meta) or {}
        recorded = previous_raw.get("signature")
        recorded = recorded if isinstance(recorded, dict) else {}
        if cleanup_only:
            pred_signature = recorded.get("prediction")
            raw_signature = recorded
        else:
            pred_signature = prediction_signature(audio_hash, model_hash)
            raw_signature = {"version": 1, "prediction": pred_signature, "bpm": bpm, "program": program, "transcription": settings}
        pred_path = generated_file(project, f".cache/basic-pitch/{name}.npz")
        predictions = None if no_cache or force_transcription or not pred_signature else load_predictions(pred_path, pred_signature)
        cache_status = "hit" if predictions is not None else ("bypassed" if no_cache or force_transcription else "miss")
        raw_hit = (raw_path.is_file() and previous_raw.get("signature") == raw_signature
                   and previous_raw.get("midi_sha256") == digest(raw_path))
        warnings = []
        if gm_enabled and fallback:
            warnings.append(f"Unknown instrument or generic profile; using configured GM fallback program {mapping['program']} (zero-based), percussion={mapping['is_drum']}.")
        if cleanup_only:
            if not raw_path.is_file():
                raise FileNotFoundError(f"Raw MIDI missing for {name}; prepare MIDI once before --cleanup-only.")
            if recorded and (not isinstance(pred_signature, dict) or pred_signature.get("audio_sha256") != audio_hash or recorded.get("bpm") != bpm):
                raise ValueError(f"Audio or BPM changed for {name}; regenerate raw MIDI before cleanup-only.")
            if not recorded:
                warnings.append("Raw MIDI has no transcription metadata; verify timing and tempo.")
            elif recorded.get("transcription") != settings:
                warnings.append("Cleanup-only used the stored raw transcription thresholds.")
                entry["configuration"]["transcription"] = recorded.get("transcription")
            if previous_raw.get("midi_sha256") and previous_raw["midi_sha256"] != digest(raw_path):
                warnings.append("Raw MIDI has been edited; cleanup uses the edited file.")
            if compare and predictions is None:
                raise ValueError(f"Comparison needs cached predictions for {name}; run regular MIDI preparation first.")
        else:
            if predictions is None:
                from vendor.basic_pitch.inference import Model, run_inference
                if model is None:
                    model = Model(ICASSP_2022_MODEL_PATH)
                LOG.info("Running Basic Pitch inference for %s", name)
                predictions = run_inference(audio, model, cancel=cancelled)
                check_cancelled()
                if digest(audio) != audio_hash:
                    raise RuntimeError(f"Source audio changed during transcription: {audio}")
                if not no_cache:
                    save_predictions(pred_path, pred_signature, predictions)
            if not raw_hit or force_transcription or no_cache:
                LOG.info("Decoding %s with profile %s", name, selected_profile)
                raw_midi = decode_midi(predictions, settings, bpm, name, program, cancelled)
                publish_midi(project, raw_path, raw_midi, raw_meta, raw_signature)
                raw_hit = False
            else:
                LOG.info("Using cached raw MIDI: %s", name)
        raw = pretty_midi.PrettyMIDI(str(raw_path))
        raw_hash = digest(raw_path)
        evidence = prediction_evidence(predictions)
        cleaned, stages = clean_midi(raw, cleanup, evidence, cancelled)
        apply_mapping(cleaned, mapping if gm_enabled else None)
        # Save the polyphonic comparison with the same cleanup except the polyphony cap.
        polyphonic = cleaned
        if compare and cleanup["enabled"] and cleanup["max_polyphony"] is not None:
            polyphonic, _ = clean_midi(raw, {**cleanup, "max_polyphony": None, "extract_melody": False}, evidence, cancelled)
            apply_mapping(polyphonic, mapping if gm_enabled else None)
        signature = {"version": 3, "raw": raw_hash, "cleanup": cleanup, "gm": mapping if gm_enabled else None,
                     "evidence": pred_signature if predictions is not None else None}
        reuse = not (no_cache or force_transcription)
        output = f"midi/{name}.mid"
        output_hash = save_midi_variant(project, output, f".cache/{name}.json", cleaned, signature, reuse)
        included.append((name, output_hash))
        tempo = tuple(tuple(float(v) for v in values) for values in cleaned.get_tempo_changes())
        if combined is None:
            combined = deepcopy(cleaned)
            combined.instruments = []
            combined_tempo = tempo
        elif tempo != combined_tempo:
            warnings.append("Individual MIDI tempo map differs from the combined file; import its original track for tempo changes.")
        combined.instruments.extend(cleaned.instruments)
        if want_melody:
            melody = melody_midi(polyphonic, cleanup, evidence, cancelled)
            melody_path = f"midi/melodies/{name}.mid"
            melody_hash = save_midi_variant(project, melody_path, f".cache/melody/{name}.json", melody, {**signature, "comparison": compare}, reuse)
            melodies.append((name, melody_hash))
            if combined_melody is None:
                combined_melody = deepcopy(melody)
                combined_melody.instruments = []
            combined_melody.instruments.extend(melody.instruments)
            entry["melody"] = melody_path
            entry["melody_stats"] = note_stats(melody)
        if compare:
            default = decode_midi(predictions, BASIC_PITCH_DEFAULTS, bpm, name, program, cancelled)
            default_path = f"midi/compare/default/{name}.mid"
            poly_path = f"midi/compare/polyphonic/{name}.mid"
            save_midi_variant(project, default_path, f".cache/compare/default/{name}.json", default,
                              {"version": 1, "prediction": pred_signature, "bpm": bpm, "program": program}, reuse, channel_safe=False)
            save_midi_variant(project, poly_path, f".cache/compare/polyphonic/{name}.json", polyphonic, signature, reuse)
            entry["comparison"] = {"default": default_path, "default_stats": note_stats(default),
                                   "polyphonic": poly_path, "polyphonic_stats": note_stats(polyphonic)}
        original, final = note_stats(raw), note_stats(cleaned)
        removed = original["notes"] - final["notes"]
        if original["notes"] and removed / original["notes"] > .5:
            warnings.append("Cleanup removed or merged more than 50% of raw notes; review the comparison.")
        if not final["notes"]:
            warnings.append("Empty MIDI track.")
        elif final["notes"] < 4:
            warnings.append("Sparse prediction; check transcription.")
        if selected_profile in {"default", "other", "vocals", "backing-vocals", "choir"}:
            warnings.append("Instrument identification or pitch interpretation uncertain.")
        if predictions is None:
            warnings.append("Model activations unavailable; cleanup used velocity evidence.")
        elapsed = round(time.monotonic() - started, 3)
        report.append({**entry, "status": "MIDI ready", "notes": final["notes"], "midi": output, "audio_sha256": audio_hash,
                       "raw": f".cache/raw/{name}.mid", "original": original, "final": final,
                       "stages": stages, "prediction_cache": cache_status, "raw_cache_hit": raw_hit,
                       "processing_seconds": elapsed, "warnings": warnings,
                       "review": "; ".join(warnings) or "Listen and check transcription"})
        LOG.info("%s [%s]: %s -> %s notes, prediction cache %s, %.1fs", name, selected_profile,
                 original["notes"], final["notes"], cache_status, elapsed)
        for warning in warnings:
            LOG.warning("%s: %s", name, warning)
    if combined is None:
        combined = pretty_midi.PrettyMIDI(initial_tempo=bpm, resolution=960)
    combined_signature = {"version": 3, "bpm": bpm, "midi": [list(item) for item in included]}
    combined_error = None
    channels = []
    try:
        allocation = allocate_channels(combined)
        channels = [{"track": inst.name, "channel": channel + 1, "program": int(inst.program), "is_drum": bool(inst.is_drum)}
                    for inst, channel in zip(combined.instruments, allocation)]
        save_midi_variant(project, "midi/combined.mid", ".cache/_combined.json", combined, combined_signature,
                          not (no_cache or force_transcription))
    except ChannelExhaustionError as exc:
        combined_error = str(exc)
        remove_cached_midi(project, generated_file(project, "midi/combined.mid"),
                           generated_file(project, ".cache/_combined.json"))
        LOG.error("Combined MIDI unavailable: %s", exc)
    melody_enabled = bool(melodies) or (not included and (compare or extract_melody is not False))
    melody_error = None
    if melody_enabled:
        if combined_melody is None:
            combined_melody = pretty_midi.PrettyMIDI(initial_tempo=bpm, resolution=960)
        melody_signature = {"version": 1, "bpm": bpm, "midi": [list(item) for item in melodies]}
        try:
            save_midi_variant(project, "midi/melody.mid", ".cache/_melody.json", combined_melody, melody_signature,
                              not (no_cache or force_transcription))
        except ChannelExhaustionError as exc:
            melody_error = str(exc)
            remove_cached_midi(project, generated_file(project, "midi/melody.mid"),
                               generated_file(project, ".cache/_melody.json"))
            LOG.error("Combined melody unavailable: %s", exc)
    else:
        remove_cached_midi(project, generated_file(project, "midi/melody.mid"), generated_file(project, ".cache/_melody.json"))
    enabled = {name for name, _ in included}
    prune_midi(project, "midi", ".cache", enabled | {"combined", "melody"})
    prune_midi(project, "midi/melodies", ".cache/melody", {name for name, _ in melodies})
    melody_dir = generated_file(project, "midi/melodies")
    if melody_dir.is_dir() and not any(melody_dir.iterdir()):
        melody_dir.rmdir()
    result = {"bpm": bpm, "key": analysis["key"], "stems": report, "gm_mapping_enabled": gm_enabled,
              "combined_channels": channels, "combined_error": combined_error, "melody_error": melody_error,
              "melody_enabled": melody_enabled, "processing_seconds": round(time.monotonic() - run_started, 3)}
    write_json(generated_file(project, ".cache/review.json"), result)
    LOG.info("Prepared %s stems in %.1fs. MIDI ready in %s", len(included), result["processing_seconds"], project / "midi")
    return report


def prepare(project, *, standalone=False, **options):
    report = transcribe(project, **options)
    info = read_json(project / ".cache/review.json")
    lines = [project.name, f"BPM: {info['bpm']:g}", f"Key: {info['key'] or 'unknown'}", "",
             "Import MIDI at time zero."]
    if info.get("combined_error"):
        lines.append("Combined MIDI unavailable. Import individual tracks.")
    else:
        lines.append("combined.mid - full arrangement")
    if info.get("melody_enabled") and not info.get("melody_error"):
        lines.append("melody.mid - all extracted melodies (individual tracks in melodies/)")
    lines.append("")
    for entry in report:
        filename = Path(entry["midi"]).name if entry.get("midi") else "Audio only"
        mapping = entry["configuration"]["midi"] if entry.get("midi") else None
        program = ""
        if mapping is not None:
            program = " (GM drums)" if mapping["is_drum"] else f" (GM program {mapping['program']}, 0-based)"
        lines.append(f"{filename} - {entry['instrument']}{program}: {entry['original_filename']}")
    generated_file(project, "midi/README.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if info.get("combined_error") or info.get("melody_error"):
        raise RuntimeError(info.get("combined_error") or info["melody_error"])
    archive_legacy_daw(project)
    if not standalone:
        LOG.info("Open %s for tempo, key and instrument list", project / "midi/README.txt")


def resolve_template(value, project=None):
    if value is True:
        config = project_config(project) if project else {}
        if config.get("preset"):
            return project_file(project, config["preset"])
        if project and (project / "visualizer.json").is_file():
            return project_file(project, "visualizer.json")
        return DEFAULT_PRESET
    path = Path(value).expanduser()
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
            art = project_input_file(project, config, "art")
    if master is None or not master.is_file():
        raise FileNotFoundError(f"Audio input not found: {master}. Supply --input or export master.wav into your project.")
    if art is not None and not art.is_file():
        raise FileNotFoundError(f"Artwork not found: {art}")
    preset = resolve_template(visualizer, project) if visualizer is not None and visualizer is not False else None
    preset_bytes = preset.read_bytes() if preset else None
    settings = Settings.from_preset(json.loads(preset_bytes.decode("utf-8-sig"))) if preset_bytes is not None else Settings()
    if preview is not None and (not math.isfinite(preview) or preview <= 0):
        raise ValueError("Preview length must be finite and positive.")
    if not math.isfinite(at) or at < 0:
        raise ValueError("Still timestamp must be finite and nonnegative.")
    default_output = output is None
    if default_output:
        name = "preview.png" if still else "preview.mp4" if preview is not None else "master.mp4"
        output = generated_file(project, f"video/{name}") if project else Path.cwd() / (master.stem + ("-preview.png" if still else "-preview.mp4" if preview is not None else ".mp4"))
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
    signature = {"version": 5 if preset else 4, "master": digest(master), "art": digest(art) if art else None,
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


def publish_cli_outputs(project, directory, analyze_only=False, compare=False):
    """Publish standalone results in the working directory without retaining a project."""
    outputs = []
    if analyze_only:
        outputs.append((project / "analysis.json", directory / "analysis.json"))
    else:
        midi = project / "midi"
        for path in sorted(midi.glob("*.mid")):
            outputs.append((path, directory / path.name))
        for folder, suffix in (("melodies", "-melody"), ("compare/default", "-default"), ("compare/polyphonic", "-polyphonic")):
            for path in sorted((midi / folder).glob("*.mid")):
                outputs.append((path, directory / f"{path.stem}{suffix}.mid"))
        if compare:
            for path in sorted((project / ".cache/raw").glob("*.mid")):
                outputs.append((path, directory / f"{path.stem}-raw.mid"))
        for path in sorted((midi / "previews").rglob("*.wav")):
            name = path.name if path.parent.name == "previews" else f"{path.stem}-preview.wav"
            outputs.append((path, directory / name))
    destinations = [destination for _, destination in outputs]
    if len(set(destinations)) != len(destinations):
        raise ValueError("Standalone output filenames conflict; use --project to retain the full directory structure.")
    for destination in destinations:
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"Output already exists: {destination}. Choose a different working directory.")
    created = []
    try:
        for source, destination in outputs:
            check_cancelled()
            with source.open("rb") as stream, destination.open("xb") as out:
                created.append(destination)
                shutil.copyfileobj(stream, out)
    except BaseException:
        for destination in created:
            destination.unlink(missing_ok=True)
        raise
    if outputs:
        LOG.info("Saved %s output file(s) in %s", len(outputs), directory)


def launch_gui(project=None):
    if importlib.util.find_spec("tkinter") is None:
        raise RuntimeError("Tkinter is missing. Install Python with Tcl/Tk support or use the CLI.")
    from gui import launch
    launch(project)


def main(argv=None):
    if sys.version_info < (3, 11):
        print("MoonStem requires Python 3.11 or newer.", file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(description=__doc__, epilog="Launch without arguments to open the desktop app.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("-m", "--midi", dest="mode", action="store_const", const="midi", help="Prepare MIDI in the current directory (or --project) without opening the GUI")
    modes.add_argument("-v", "--video", dest="mode", action="store_const", const="video", help="Export video in the current directory (or --project) without opening the GUI")
    modes.add_argument("--stems", dest="mode", action="store_const", const="stems", help="Separate WAV or MP3 audio into four stems without opening the GUI")
    parser.set_defaults(mode="gui")
    parser.add_argument("-i", "--input", type=Path, help="WAV/ZIP/stem folder for MIDI, WAV/MP3 for stems, or audio for video")
    parser.add_argument("--project", type=Path, nargs="+", help="Project folder(s), or new MIDI project destination")
    parser.add_argument("--mix", type=Path, help="Optional original mix for MIDI tempo/key estimation; stems are combined automatically if omitted")
    parser.add_argument("--art", type=Path, help="Optional cover artwork")
    parser.add_argument("-o", "--output", type=Path, help="Stem destination folder, MP4 or PNG output path")
    parser.add_argument("--visualizer", nargs="?", const=True, metavar="TEMPLATE", help="Enable the visualizer, optionally select a template name or JSON path")
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument("--preview-seconds", type=float, help="Render a short test clip")
    preview.add_argument("--still", action="store_true", help="Render a single PNG preview")
    parser.add_argument("--at", type=float, help="Still preview time in seconds (default: 10)")
    stages = parser.add_mutually_exclusive_group()
    stages.add_argument("--import-only", action="store_true", help="Import MIDI project without transcription")
    stages.add_argument("--analyze-only", action="store_true", help="Estimate BPM and key only")
    stages.add_argument("--cleanup-only", action="store_true", help="Regenerate cleaned MIDI from previously decoded raw MIDI")
    stages.add_argument("--preview-only", action="store_true", help="Render WAV previews from existing MIDI without transcription or cleanup")
    parser.add_argument("--profile", help="Override the instrument profile for all enabled stems")
    parser.add_argument("--profile-dir", type=Path, help="Directory containing custom JSON instrument profiles")
    parser.add_argument("--no-cleanup", action="store_true", help="Keep decoded MIDI without custom cleanup")
    melody = parser.add_mutually_exclusive_group()
    melody.add_argument("--extract-melody", dest="extract_melody", action="store_true", default=None, help="Generate full and individual melody MIDI (default)")
    melody.add_argument("--no-melody", dest="extract_melody", action="store_false", help="Disable melody extraction")
    parser.add_argument("--no-cache", action="store_true", help="Bypass prediction and MIDI cache reuse; do not write predictions")
    parser.add_argument("--force-transcription", action="store_true", help="Rerun the neural model and decode raw MIDI")
    parser.add_argument("--compare", action="store_true", help="Generate Basic Pitch default, profile raw, polyphonic and melody MIDI")
    parser.add_argument("--no-gm-mapping", action="store_true", help="Keep raw instrument programs instead of applying profile GM mapping")
    parser.add_argument("--render-preview", action="store_true", help="Render a full arrangement WAV using FluidSynth")
    parser.add_argument("--render-individual", action="store_true", help="Render the arrangement and each individual MIDI track as WAV")
    parser.add_argument("--soundfont", type=Path, help="Path to a General MIDI SF2 soundfont for audio previews")
    parser.add_argument("--preview-sample-rate", type=int, help="Audio preview sample rate in Hz (default: 48000)")
    parser.add_argument("--preview-gain", type=float, help="FluidSynth master gain (default: 0.2)")
    parser.add_argument("--verbose", action="store_true", help="Enable detailed logging")
    args = parser.parse_args(argv)
    if args.mode == "gui":
        detach_private_console()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    LOG.setLevel(logging.DEBUG if args.verbose else logging.INFO)
    temporary_project = None
    try:
        transcription_flags = (args.profile is not None or args.profile_dir is not None or args.no_cleanup or args.cleanup_only
                               or args.extract_melody is not None or args.no_cache or args.force_transcription or args.compare or args.no_gm_mapping)
        preview_flags = (args.preview_only or args.render_preview or args.render_individual or args.soundfont is not None
                         or args.preview_sample_rate is not None or args.preview_gain is not None)
        midi_options = transcription_flags or preview_flags
        if midi_options and args.mode != "midi":
            parser.error("Transcription and cleanup options require --midi")
        if args.cleanup_only and (args.input or args.force_transcription):
            parser.error("--cleanup-only requires an existing project and cannot force transcription")
        if args.preview_only and (args.input or transcription_flags):
            parser.error("--preview-only uses existing MIDI and cannot change transcription or mapping settings")
        if (args.import_only or args.analyze_only) and midi_options:
            parser.error("Transcription and cleanup options require MIDI preparation")
        if args.compare and args.extract_melody is False:
            parser.error("--compare generates a melody; omit --no-melody")
        if args.at is not None and (args.mode != "video" or not args.still):
            parser.error("--at requires --video --still")
        for option in ("input", "mix", "art", "output", "profile_dir", "soundfont"):
            path = getattr(args, option)
            if path is not None:
                setattr(args, option, path.expanduser())
        projects = [path.expanduser().resolve() for path in args.project or []]
        preview_overrides = {}
        if args.preview_only or args.render_preview or args.render_individual:
            preview_overrides["enabled"] = True
        if args.render_individual:
            preview_overrides["individual"] = True
        if args.soundfont is not None:
            preview_overrides["soundfont"] = str(args.soundfont.expanduser().resolve())
        if args.preview_sample_rate is not None:
            preview_overrides["sample_rate"] = args.preview_sample_rate
        if args.preview_gain is not None:
            preview_overrides["gain"] = args.preview_gain
        at = args.at if args.at is not None else 10.0
        if args.mode == "gui":
            if args.input or args.mix or args.art or args.output or args.visualizer is not None or args.preview_seconds is not None or args.still or args.import_only or args.analyze_only:
                parser.error("GUI mode accepts an optional --project.")
            if len(projects) > 1:
                parser.error("GUI mode accepts one project folder.")
            launch_gui(projects[0] if projects else None)
            return 0
        if args.mode == "stems":
            if not args.input:
                parser.error("--stems requires --input")
            if projects or args.mix or args.art or args.visualizer is not None or args.preview_seconds is not None or args.still or args.import_only or args.analyze_only:
                parser.error("--stems accepts audio input and an optional output folder.")
            from stem_separator import separate
            source = args.input.expanduser().resolve()
            output = args.output.expanduser().resolve() if args.output else unique_project(Path.cwd(), source.stem + "-stems")
            if output.parent == STEMS_DIR:
                STEMS_DIR.mkdir(parents=True, exist_ok=True)
            separate(source, output, ASSETS_DIR / "models" / "scnet" / "scnet.int8.onnx", check_cancelled)
            return 0
        if args.mode == "midi":
            if args.output or args.visualizer is not None or args.preview_seconds is not None or args.still:
                parser.error("Video options require --video")
            if args.input:
                if len(projects) > 1:
                    parser.error("One input can create only one project")
                if projects:
                    project = projects[0]
                else:
                    if args.import_only:
                        parser.error("--import-only requires --project to retain the imported project.")
                    temporary_project = tempfile.TemporaryDirectory(prefix="moonstem-cli-")
                    project = Path(temporary_project.name) / slug(args.input.stem)
                if project.parent == PROJECTS_DIR:
                    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
                ingest(project, args.mix.resolve() if args.mix else None, args.input.resolve(), args.art.resolve() if args.art else None)
                projects = [project]
            elif not projects or args.mix or args.art or args.import_only:
                parser.error("Provide --input to create a MIDI project or --project to process an existing project")
            if args.import_only:
                return 0
        else:
            if args.mix or args.import_only or args.analyze_only:
                parser.error("MIDI import and analysis options require --midi")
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
                        if args.analyze_only:
                            analyze(project)
                        else:
                            from midi_preview import preview_options, render_previews
                            config = project_config(project)
                            settings = preview_options(config.get("preview", {}), preview_overrides)
                            if not args.preview_only:
                                prepare(project, standalone=temporary_project is not None, profile=args.profile, profile_dir=args.profile_dir.resolve() if args.profile_dir else None,
                                        no_cleanup=args.no_cleanup, cleanup_only=args.cleanup_only, extract_melody=args.extract_melody,
                                        no_cache=args.no_cache, force_transcription=args.force_transcription, compare=args.compare,
                                        no_gm_mapping=args.no_gm_mapping)
                            if settings["enabled"]:
                                rendered = render_previews(project, config, preview_overrides, cancelled)
                                if args.preview_only and not rendered:
                                    failures += 1
            except InterruptedError as exc:
                LOG.warning("%s", exc)
                return 1
            except Exception:
                LOG.exception("%s failed for %s", args.mode, project or args.input)
                failures += 1
        if temporary_project is not None:
            publish_cli_outputs(projects[0], Path.cwd(), args.analyze_only and not failures, args.compare)
        return int(bool(failures))
    except (Exception, KeyboardInterrupt) as exc:
        LOG.error("%s: %s", type(exc).__name__, exc)
        return 1
    finally:
        if temporary_project is not None:
            temporary_project.cleanup()


if __name__ == "__main__":
    sys.exit(main())
