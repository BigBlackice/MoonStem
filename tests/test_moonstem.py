"""Exercise the local pipeline with real Basic Pitch inference and FFmpeg."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pretty_midi
from PIL import Image

import moonstem
import visualizer


def run_mode(args):
    executable = os.environ.get("MOONSTEM_EXE")
    if not executable:
        return moonstem.main(args)
    with tempfile.TemporaryDirectory() as working_dir:
        return subprocess.run([str(Path(executable).resolve()), *args], cwd=working_dir).returncode


def write_wave(path, samples, rate=22050):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes((samples * 32767).astype("<i2").tobytes())


class MoonstemTest(unittest.TestCase):
    def test_project_validation_and_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "silence.wav"
            write_wave(audio, np.zeros(22050))
            project = root / "project"
            moonstem.ingest(project, None, audio, None)
            moonstem.write_json(project / "analysis.json", ["invalid cache"])
            analysis = moonstem.analyze(project)
            self.assertIsNone(analysis["bpm"])
            self.assertIsNone(analysis["key"])
            with moonstem.project_session(project):
                result = subprocess.run(moonstem.command_line("-m", "midi", "--project", project, "--analyze-only"),
                                        capture_output=True, text=True, errors="replace")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("already being processed", result.stderr)
            self.assertEqual(moonstem.analyze(project), analysis)
            empty = root / "empty.wav"
            write_wave(empty, np.zeros(0))
            with self.assertRaisesRegex(ValueError, "no audio samples"):
                moonstem.ingest(root / "invalid", None, empty, None)
            self.assertFalse((root / "invalid").exists())
            with self.assertRaises(ValueError):
                moonstem.transcription_options({"frame_threshold": -1})
            config = moonstem.project_config(project)
            config["bpm_override"] = 0
            moonstem.write_json(project / "project.json", config)
            with self.assertRaisesRegex(ValueError, "BPM override"):
                moonstem.transcribe(project)

    def test_visualizer_validation_and_cancellation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "cover.png"
            Image.new("RGB", (2, 2), "red").save(image)
            background = visualizer.background(image, 16, 12, "Fit entire image")
            self.assertEqual(background.getpixel((3, 1)), (255, 0, 0))
            self.assertEqual(background.getpixel((0, 0)), (12, 15, 27))
            with self.assertRaises(ValueError):
                visualizer.Settings(radius=float("nan"))
            with self.assertRaises(ValueError):
                visualizer.Settings(fps=0)
            with self.assertRaises(FileNotFoundError):
                moonstem.resolve_template(root / "Moonlight.json")
            audio = root / "clip.wav"
            write_wave(audio, np.zeros(22050))
            output = root / "cancelled.mp4"
            checks = iter((False, True))
            before = set(root.iterdir())
            with self.assertRaises(InterruptedError):
                visualizer.render_static(audio, None, output, visualizer.Settings(width=320, height=180, fps=24),
                                         cancel=lambda: next(checks, True))
            self.assertEqual(set(root.iterdir()), before)
            settings = visualizer.Settings(width=320, height=180, fps=24)
            for limit, expected in ((None, 1.0), (0.5, 0.5), (3.0, 1.0)):
                with self.subTest(limit=limit):
                    video = root / 'static.mp4'
                    visualizer.render_static(audio, None, video, settings, limit=limit)
                    duration = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                               "-of", "default=nw=1:nk=1", str(video)],
                                              check=True, capture_output=True, text=True)
                    self.assertAlmostEqual(float(duration.stdout), expected, delta=0.1)

    def test_basic_pitch_edge_cases(self):
        from vendor.basic_pitch import note_creation

        events = [(0.0, .25, 60, .5, [1, 1]), (.25, .5, 62, .5, None)]
        midi = note_creation.note_events_to_midi(events)
        self.assertEqual(midi.instruments[0].pitch_bends[-1].time, .25)
        self.assertEqual(midi.instruments[0].pitch_bends[-1].pitch, 0)
        frames = np.ones((5, 88))
        onsets = np.zeros_like(frames)
        self.assertTrue(np.array_equal(note_creation.get_infered_onsets(onsets, frames), onsets))
        _, limited = note_creation.constrain_frequency(onsets.copy(), frames.copy(), 10, None)
        self.assertFalse(limited.any())
        with self.assertRaises(InterruptedError):
            note_creation.output_to_notes_polyphonic(frames, onsets, .5, .3, 5, False, None, None,
                                                    cancel=lambda: True)
        self.assertEqual(moonstem.classify("Electric Piano"), "keys")

    def test_child_command_line(self):
        self.assertEqual(moonstem.command_line("-m", "midi"),
                         [sys.executable, "-u", str(moonstem.ROOT / "moonstem.py"), "-m", "midi"])
        executable = moonstem.ROOT / "moonstem.exe"
        with patch.object(moonstem, "COMPILED_EXE", executable):
            self.assertEqual(moonstem.command_line("-m", "video"), [str(executable), "-m", "video"])

    def test_appimage_launcher(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            appdir = root / "mount"
            appdir.mkdir()
            appimage = root / "moonstem.AppImage"
            appimage.touch()
            with patch.dict(os.environ, {"APPDIR": str(appdir), "APPIMAGE": str(appimage)}):
                self.assertEqual(moonstem.compiled_launcher(appdir / "moonstem"), appimage.resolve())
                outside = root / "other-app"
                self.assertEqual(moonstem.compiled_launcher(outside), outside)

    def test_end_to_end(self):
        with tempfile.TemporaryDirectory(dir=moonstem.ROOT) as temp:
            root = Path(temp)
            rate = 22050
            t = np.arange(rate * 4) / rate
            first = (t >= 0.5) & (t < 1.8)
            second = (t >= 2.0) & (t < 3.4)
            piano = 0.35 * np.sin(2 * np.pi * 440 * t) * first
            piano += 0.35 * np.sin(2 * np.pi * 523.25 * t) * second
            bass = 0.25 * np.sin(2 * np.pi * 110 * t) * first
            bass += 0.25 * np.sin(2 * np.pi * 130.81 * t) * second
            drums = np.zeros_like(t)
            write_wave(root / "mix.wav", piano + bass)
            write_wave(root / "piano.wav", piano)
            write_wave(root / "bass.wav", bass)
            write_wave(root / "drums.wav", drums)
            Image.new("RGB", (320, 320), "#253050").save(root / "art.png")
            with zipfile.ZipFile(root / "stems.zip", "w") as archive:
                archive.write(root / "piano.wav", "nested/01 Piano.wav")
                archive.write(root / "bass.wav", "02 Bass.wav")
                archive.write(root / "drums.wav", "03 Drums.wav")
                archive.writestr("__MACOSX/._Piano.wav", b"macOS resource fork")
            project = root / "song"
            self.assertEqual(run_mode(["-m", "midi", "--import-only", "--project", str(project),
                                           "--input", str(root / "stems.zip"), "--mix", str(root / "mix.wav"),
                                           "--art", str(root / "art.png")]), 0)
            config = moonstem.project_config(project)
            self.assertEqual(len(config["stems"]), 3)
            self.assertEqual(moonstem.digest(root / "mix.wav"), moonstem.digest(project / "source/mix.wav"))
            self.assertEqual([s["instrument"] for s in config["stems"]], ["bass", "percussion", "piano"])
            self.assertNotEqual(run_mode(["-m", "midi", "--import-only", "--project", str(project),
                                          "--input", str(root / "stems.zip")]), 0)
            self.assertEqual(run_mode(["-m", "midi", "--analyze-only", "--project", str(project)]), 0)
            self.assertAlmostEqual(moonstem.read_json(project / "analysis.json")["duration_seconds"], 4.0)
            config["bpm_override"] = 120
            moonstem.write_json(project / "project.json", config)
            self.assertEqual(run_mode(["-m", "midi", "--project", str(project)]), 0)
            review = moonstem.read_json(project / "daw/review.json")
            self.assertEqual(review["bpm"], 120)
            self.assertEqual(review["stems"][1]["status"], "audio only")
            midi = pretty_midi.PrettyMIDI(str(project / "daw/combined.mid"))
            self.assertEqual(len(midi.instruments), 2)
            self.assertTrue(all(track.notes for track in midi.instruments))
            self.assertGreater(min(note.start for track in midi.instruments for note in track.notes), 0.3)
            self.assertAlmostEqual(midi.get_tempo_changes()[1][0], 120)
            self.assertTrue((project / "daw/README.md").is_file())
            outputs = sorted((project / "daw/midi").glob("*.mid"))
            before = [path.stat().st_mtime_ns for path in outputs]
            combined_time = (project / "daw/combined.mid").stat().st_mtime_ns
            self.assertEqual(run_mode(["-m", "midi", "--project", str(project)]), 0)
            self.assertEqual(before, [path.stat().st_mtime_ns for path in outputs])
            self.assertEqual(combined_time, (project / "daw/combined.mid").stat().st_mtime_ns)
            edited = pretty_midi.PrettyMIDI(str(outputs[0]))
            edited.instruments[0].notes[0].velocity = 1
            edited.write(str(outputs[0]))
            edited_hash = moonstem.digest(outputs[0])
            self.assertEqual(run_mode(["-m", "midi", "--project", str(project)]), 0)
            self.assertIn(edited_hash, [moonstem.digest(path) for path in (project / "daw/preserved").glob("*.mid")])
            config["stems"][0]["transcribe"] = False
            moonstem.write_json(project / "project.json", config)
            self.assertEqual(run_mode(["-m", "midi", "--project", str(project)]), 0)
            self.assertFalse(outputs[0].exists())
            self.assertEqual(len(pretty_midi.PrettyMIDI(str(project / "daw/combined.mid")).instruments), 1)
            shutil.copyfile(root / "mix.wav", project / "master.wav")
            self.assertEqual(run_mode(["-m", "video", "--project", str(project), "--visualizer", "--still", "--at", "1"]), 0)
            with Image.open(project / "video/preview.png") as preview:
                self.assertEqual(preview.size, (1920, 1080))
            self.assertEqual(run_mode(["-m", "video", "--project", str(project),
                                           "--visualizer", "Ice Blue", "--preview-seconds", "0.5"]), 0)
            self.assertEqual(run_mode(["-m", "video", "--project", str(project), "--visualizer"]), 0)
            movie = project / "video/master.mp4"
            probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(movie)],
                                   check=True, capture_output=True, text=True)
            info = json.loads(probe.stdout)
            video, audio = info["streams"]
            self.assertEqual((video["codec_name"], video["width"], video["height"], video["r_frame_rate"]),
                             ("h264", 1920, 1080, "60/1"))
            self.assertEqual(audio["codec_name"], "aac")
            self.assertAlmostEqual(float(info["format"]["duration"]), 4, delta=0.1)
            mtime = movie.stat().st_mtime_ns
            self.assertEqual(run_mode(["-m", "video", "--project", str(project), "--visualizer"]), 0)
            self.assertEqual(movie.stat().st_mtime_ns, mtime)
            static = root / "static.mp4"
            self.assertEqual(run_mode(["-m", "video", "-i", str(root / "mix.wav"), "--art", str(root / "art.png"), "-o", str(static)]), 0)
            self.assertTrue(static.is_file())
            duration = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(static)],
                                      check=True, capture_output=True, text=True)
            self.assertAlmostEqual(float(duration.stdout), 4, delta=0.1)
            single = root / "single"
            self.assertEqual(run_mode(["-m", "midi", "-i", str(root / "piano.wav"), "--project", str(single), "--import-only"]), 0)
            self.assertEqual(len(moonstem.project_config(single)["stems"]), 1)
            self.assertIsNone(moonstem.project_config(single)["art"])


if __name__ == "__main__":
    unittest.main()
