"""Local Basic Pitch prediction cache and independent MIDI decoding."""

import json
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np
import pretty_midi

from midi_cleanup import Evidence, velocity_evidence

PREDICTION_CACHE_SCHEMA = 1


def prediction_signature(audio_hash: str, model_hash: str) -> dict:
    import librosa
    import onnxruntime
    import soundfile
    import soxr
    from vendor.basic_pitch.constants import AUDIO_SAMPLE_RATE, AUDIO_N_SAMPLES, FFT_HOP, ANNOTATIONS_FPS

    return {"schema": PREDICTION_CACHE_SCHEMA, "audio_sha256": audio_hash, "model_sha256": model_hash,
            "basic_pitch": "0.4.0-onnx", "preprocessing": {"sample_rate": AUDIO_SAMPLE_RATE, "mono": True,
                "window_samples": AUDIO_N_SAMPLES, "hop": FFT_HOP, "overlap_frames": 30, "annotation_fps": ANNOTATIONS_FPS,
                "librosa": librosa.__version__, "soundfile": soundfile.__version__, "soxr": soxr.__version__,
                "numpy": np.__version__, "onnxruntime": onnxruntime.__version__}}


def load_predictions(path: Path, signature: dict) -> dict | None:
    """Treat corrupt or incompatible caches as misses; never deserialize pickles."""
    if not isinstance(signature, dict) or signature.get("schema") != PREDICTION_CACHE_SCHEMA or not path.is_file():
        return None
    try:
        with np.load(path, allow_pickle=False) as archive:
            if json.loads(archive["signature"].item()) != signature:
                return None
            data = {key: archive[key] for key in ("note", "onset", "contour")}
        frames = data["note"].shape[0]
        for key, width in (("note", 88), ("onset", 88), ("contour", 264)):
            if data[key].shape != (frames, width) or data[key].dtype != np.float32 or not np.isfinite(data[key]).all():
                return None
        return data
    except (OSError, ValueError, KeyError, IndexError, TypeError, EOFError, zipfile.BadZipFile):
        return None


def save_predictions(path: Path, signature: dict, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".npz", delete=False) as stream:
        temp = Path(stream.name)
    try:
        np.savez_compressed(temp, signature=json.dumps(signature, sort_keys=True), **data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def decode_midi(data: dict, settings: dict, bpm: float, name: str, program: int, cancel=lambda: False) -> pretty_midi.PrettyMIDI:
    from vendor.basic_pitch.inference import decode_predictions

    prediction, _ = decode_predictions(data, midi_tempo=bpm, cancel=cancel, **settings)
    midi = pretty_midi.PrettyMIDI(initial_tempo=bpm, resolution=960)
    for instrument in prediction.instruments:
        instrument.name = name
        instrument.program = program
        if instrument.notes:
            midi.instruments.append(instrument)
    return midi


def prediction_evidence(data: dict | None):
    """Use onset/frame activations as evidence, falling back to MIDI velocity."""
    if data is None or not len(data["note"]):
        return velocity_evidence
    from vendor.basic_pitch.note_creation import model_frames_to_time

    times = model_frames_to_time(len(data["note"]))

    @lru_cache(maxsize=32768)
    def lookup(pitch, start, end, velocity):
        index = pitch - 21
        if not 0 <= index < 88:
            return Evidence(velocity / 127)
        first = min(len(times) - 1, int(np.searchsorted(times, start)))
        last = max(first + 1, int(np.searchsorted(times, end)))
        frame = float(data["note"][first:last, index].mean())
        onset = float(data["onset"][max(0, first - 1):first + 2, index].max())
        return Evidence(frame * .75 + onset * .25, onset)

    return lambda note: lookup(note.pitch, note.start, note.end, note.velocity)
