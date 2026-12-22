"""Local four-source SCNet separation with the bundled ONNX model."""

import logging
import os
import tempfile
from pathlib import Path

import numpy as np
import onnxruntime as ort
import soundfile as sf
import soxr
from scipy.fft import irfft, rfft


LOG = logging.getLogger("moonstem")
SAMPLE_RATE = 44100
CHUNK = 11 * SAMPLE_RATE
STEP = CHUNK // 4
FFT_SIZE = 4096
HOP = 1024
FRAMES = CHUNK // HOP + 1
PADDED_FRAMES = 476
SOURCES = ("drums", "bass", "other", "vocals")


def spectrum(audio):
    """Pack stereo complex STFT into the model's four input channels."""
    padded = np.pad(audio, ((0, 0), (FFT_SIZE // 2, FFT_SIZE // 2)), mode="reflect")
    windows = np.lib.stride_tricks.sliding_window_view(padded, FFT_SIZE, axis=-1)
    transformed = rfft(windows[:, ::HOP], norm="ortho").transpose(0, 2, 1)
    packed = np.zeros((1, 4, FFT_SIZE // 2 + 1, PADDED_FRAMES), dtype=np.float32)
    packed[0, 0::2, :, :FRAMES] = transformed.real
    packed[0, 1::2, :, :FRAMES] = transformed.imag
    return packed


def waveform(packed):
    """Undo frame padding and reconstruct the original chunk length."""
    complex_spec = packed[0, 0::2, :, :FRAMES] + 1j * packed[0, 1::2, :, :FRAMES]
    frames = irfft(complex_spec.transpose(0, 2, 1), n=FFT_SIZE, norm="ortho")
    size = (FRAMES - 1) * HOP + FFT_SIZE
    audio = np.zeros((8, size), dtype=np.float32)
    weights = np.zeros(size, dtype=np.float32)
    for index in range(FRAMES):
        position = index * HOP
        audio[:, position:position + FFT_SIZE] += frames[:, index]
        weights[position:position + FFT_SIZE] += 1
    audio /= weights
    return audio[:, FFT_SIZE // 2:FFT_SIZE // 2 + CHUNK].reshape(4, 2, CHUNK)


def separate_waveform(mix, model, check_cancelled):
    length = mix.shape[-1]
    mean = float(mix.mean(dtype=np.float64))
    deviation = float(mix.std(dtype=np.float64))
    if deviation < 1e-8:
        LOG.info("Audio is silent or constant.")
        return np.zeros((4, 2, length), dtype=np.float32)
    mix = (mix - mean) / deviation
    border = CHUNK - STEP if length > 2 * (CHUNK - STEP) else 0
    if border:
        mix = np.pad(mix, ((0, 0), (border, border)), mode="reflect")
    total = mix.shape[-1]
    count = 1 + (max(0, total - CHUNK) + STEP - 1) // STEP
    fade = CHUNK // 10
    ramp = np.linspace(0, 1, fade, dtype=np.float32)
    window = np.ones(CHUNK, dtype=np.float32)
    window[:fade] = ramp
    window[-fade:] = ramp[::-1]
    result = np.zeros((4, 2, total), dtype=np.float32)
    weights = np.zeros(total, dtype=np.float32)

    check_cancelled()
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, os.cpu_count() or 1)
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
    for index in range(count):
        check_cancelled()
        LOG.info("Separating stems %s/%s", index + 1, count)
        start = index * STEP
        end = min(start + CHUNK, total)
        chunk = mix[:, start:end]
        size = end - start
        if size < CHUNK:
            chunk = np.pad(chunk, ((0, 0), (0, CHUNK - size)),
                           mode="reflect" if size > CHUNK // 2 else "constant")
        prediction = session.run(["stems_spec"], {"mix_spec": spectrum(chunk)})[0]
        audio = waveform(prediction)
        if not np.isfinite(audio).all():
            raise RuntimeError("SCNet produced invalid audio.")
        gain = window.copy()
        if index == 0:
            gain[:fade] = 1
        if index == count - 1:
            gain[-fade:] = 1
        result[:, :, start:end] += audio[:, :, :size] * gain[:size]
        weights[start:end] += gain[:size]
    check_cancelled()
    result /= weights
    result *= deviation
    return result[:, :, border:border + length]


def separate(source, output, model, check_cancelled):
    if not source.is_file() or source.suffix.lower() not in (".wav", ".mp3"):
        raise ValueError("Choose an existing WAV or MP3 file.")
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Stem folder already exists: {output}")
    if not output.parent.is_dir():
        raise FileNotFoundError(f"Stem parent folder does not exist: {output.parent}")
    if not model.is_file():
        raise FileNotFoundError(f"SCNet model missing: {model}")
    check_cancelled()
    LOG.info("Loading audio: %s", source.name)
    audio, rate = sf.read(source, dtype="float32", always_2d=True)
    if not len(audio) or not np.isfinite(audio).all() or audio.shape[1] not in (1, 2):
        raise ValueError("Audio must be a non-empty mono or stereo file with finite samples.")
    channels = audio.shape[1]
    if rate != SAMPLE_RATE:
        audio = soxr.resample(audio, rate, SAMPLE_RATE)
    if not len(audio):
        raise ValueError("Audio is too short to separate.")
    if not np.isfinite(audio).all():
        raise ValueError("Audio contains invalid samples after resampling.")
    if channels == 1:
        audio = np.repeat(audio, 2, axis=1)
    stems = separate_waveform(np.ascontiguousarray(audio.T), model, check_cancelled)
    # Stage all four files together. Cancellation or an inference/write failure
    # leaves the requested destination free for another attempt.
    with tempfile.TemporaryDirectory(prefix=".moonstem-stems-", dir=output.parent) as temp:
        staging = Path(temp) / "stems"
        staging.mkdir()
        for name, stem in zip(SOURCES, stems):
            check_cancelled()
            samples = stem.T if channels == 2 else stem.mean(axis=0)
            if not np.isfinite(samples).all():
                raise RuntimeError(f"SCNet produced invalid samples for {name}.")
            sf.write(staging / f"{name}.wav", samples, SAMPLE_RATE, subtype="FLOAT")
        check_cancelled()
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"Stem folder already exists: {output}")
        staging.rename(output)
    LOG.info("Stems ready: %s", output)
