"""Instrument profile resolution and validation for the local Basic Pitch model."""

import json
import math
import re
from pathlib import Path

BASIC_PITCH_DEFAULTS = {"onset_threshold": .5, "frame_threshold": .3, "minimum_note_length": 127.7,
                        "minimum_frequency": None, "maximum_frequency": None,
                        "melodia_trick": True, "multiple_pitch_bends": False}
LEGACY_DEFAULTS = {"onset_threshold": .5, "frame_threshold": .3, "minimum_note_length": 90.0}


def transcription_options(settings: dict) -> dict:
    if not isinstance(settings, dict) or settings.keys() - BASIC_PITCH_DEFAULTS.keys():
        raise ValueError(f"Invalid or unknown transcription settings: {settings}")
    effective = {**BASIC_PITCH_DEFAULTS, **settings}
    for key in ("onset_threshold", "frame_threshold"):
        value = effective[key]
        if type(value) not in (int, float) or not 0 < value <= 1:
            raise ValueError(f"{key} must be greater than zero and at most one.")
    length = effective["minimum_note_length"]
    if type(length) not in (int, float) or not math.isfinite(length) or length < 0:
        raise ValueError("minimum_note_length must be a finite nonnegative number.")
    for key in ("minimum_frequency", "maximum_frequency"):
        value = effective[key]
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
            raise ValueError(f"{key} must be a positive finite frequency in Hz.")
    low, high = effective["minimum_frequency"], effective["maximum_frequency"]
    if low is not None and high is not None and low > high:
        raise ValueError("minimum_frequency cannot exceed maximum_frequency.")
    for key in ("multiple_pitch_bends", "melodia_trick"):
        if type(effective[key]) is not bool:
            raise ValueError(f"{key} must be true or false.")
    return effective


def select_profile(filename: str, instrument: str = "other") -> str:
    """Recognize common stem names without depending on numbered export prefixes."""
    if not isinstance(filename, str):
        raise ValueError("Stem original filename must be a string.")
    name = Path(filename.replace("\\", "/")).stem.lower()
    name = re.sub(r"[^a-z0-9]+", " ", name)
    aliases = {
        "drums": r"drums?|percussion|kick|snare|hi hats?|cymbals?|toms?|claps?|shakers?",
        "backing-vocals": r"backing|background vocals?|bgv|harmon(?:y|ies)",
        "choir": r"choir|choral",
        "synth-bass": r"synth(?:esizer)? bass|bass synth|electronic bass|808",
        "contrabass": r"contrabass|double bass|upright bass",
        "electric-guitar": r"electric guitars?|distorted guitars?",
        "acoustic-guitar": r"acoustic guitars?|steel string guitars?",
        "warm-synth-pad": r"warm (?:synth )?pads?|synth pads?|pads?",
        "synth-lead": r"synth leads?|lead synth",
        "strings-ensemble": r"strings?|violins|cellos|orchestra|ensemble",
        "violin": r"violin|fiddle",
        "viola": r"viola",
        "cello": r"cello|violoncello",
        "bass": r"bass|subbass",
        "piano": r"piano|keys?|keyboard|keyboards|electric piano",
        "guitar": r"guitars?",
        "synth": r"synths?|synthesizer",
        "vocals": r"vocals?|vox|voice",
        "other": r"other",
    }
    for profile, pattern in aliases.items():
        if re.search(rf"\b(?:{pattern})\b", name):
            return profile
    fallback = {"keys": "piano", "strings": "strings-ensemble", "percussion": "drums"}.get(instrument, instrument)
    return fallback if fallback in aliases and fallback != "other" else "default"


def load_profile(name: str, bundled: Path, custom: Path | None = None) -> dict:
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]+", name):
        raise ValueError(f"Invalid instrument profile name: {name}")
    path = custom / (name + ".json") if custom else bundled / (name + ".json")
    if custom and not path.is_file():
        path = bundled / (name + ".json")
    if not path.is_file():
        raise ValueError(f"Unknown instrument profile: {name}")
    profile = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(profile, dict) or profile.keys() - {"instrument", "transcription", "cleanup", "midi"}
            or not isinstance(profile.get("instrument"), str) or not isinstance(profile.get("transcription"), dict)
            or not isinstance(profile.get("cleanup"), dict)):
        raise ValueError(f"Invalid instrument profile: {path}")
    midi_options(profile.get("midi", {}))
    return profile


def midi_options(*overrides: dict) -> dict:
    """Merge zero-based GM programs and the percussion flag."""
    result = {"program": 0, "is_drum": False}
    for values in overrides:
        if not isinstance(values, dict) or values.keys() - result.keys():
            raise ValueError(f"Invalid MIDI mapping: {values}")
        if "program" in values and (type(values["program"]) is not int or not 0 <= values["program"] <= 127):
            raise ValueError("MIDI program must be an integer from 0 to 127.")
        if "is_drum" in values and type(values["is_drum"]) is not bool:
            raise ValueError("MIDI is_drum must be true or false.")
        result.update(values)
    return result


def effective_midi_mapping(name: str, stem: dict, config: dict, bundled: Path,
                           custom: Path | None = None) -> tuple[dict, bool]:
    """Resolve GM mapping independently from inference and raw MIDI settings."""
    default = load_profile("default", bundled, custom).get("midi", {})
    midi_options(config.get("midi_fallback", {}))
    selected = load_profile(name, bundled, custom)
    shipped = load_profile(name, bundled).get("midi", {}) if (bundled / (name + ".json")).is_file() else {}
    fallback = name in {"default", "other"} or not (shipped or selected.get("midi"))
    base = midi_options(default, shipped, selected.get("midi", {}))
    if fallback:
        base = midi_options(base, config.get("midi_fallback", {}))
    return midi_options(base, config.get("midi", {}), stem.get("midi", {})), fallback


def effective_profile(stem: dict, config: dict, bundled: Path, custom: Path | None = None,
                      override: str | None = None) -> tuple[str, dict, dict]:
    from midi_cleanup import cleanup_options

    if "profile_schema" in config and (type(config["profile_schema"]) is not int or config["profile_schema"] != 1):
        raise ValueError("Unsupported project profile schema.")
    choices = (override, stem.get("profile"), config.get("profile"))
    for choice in choices:
        if choice is not None and (not isinstance(choice, str) or not re.fullmatch(r"[a-z0-9-]+", choice)):
            raise ValueError(f"Invalid profile override: {choice}")
    name = next((choice for choice in choices if choice is not None), None)
    if name is None:
        name = select_profile(stem.get("original", stem["id"]), stem["instrument"])
    default = load_profile("default", bundled, custom)
    selected = load_profile(name, bundled, custom) if name != "default" else default
    project_settings = config.get("transcription", {})
    transcription_options(project_settings)
    if "profile_schema" not in config:
        # Older projects included a boilerplate override; profile defaults replace only those values.
        project_settings = {key: value for key, value in project_settings.items() if LEGACY_DEFAULTS.get(key, object()) != value}
    per_stem = stem.get("transcription", {})
    for values in (default["transcription"], selected["transcription"], per_stem):
        transcription_options(values)
    transcription = transcription_options({**default["transcription"], **selected["transcription"], **project_settings, **per_stem})
    cleanup = cleanup_options(default["cleanup"], selected["cleanup"], config.get("cleanup", {}), stem.get("cleanup", {}))
    return name, transcription, cleanup
