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
import soundfile
from PIL import Image

import moonstem
import visualizer


def run_mode(args):
    executable = os.environ.get("MOONSTEM_EXE")
    if not executable:
        return moonstem.main(args)
    with tempfile.TemporaryDirectory() as working_dir:
        return subprocess.run([str(Path(executable).resolve()), *args], cwd=working_dir, timeout=300).returncode


def write_wave(path, samples, rate=22050):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes((samples * 32767).astype("<i2").tobytes())


class MoonstemTest(unittest.TestCase):
    def test_launch_modes(self):
        with patch.object(moonstem, "launch_gui") as launch:
            self.assertEqual(moonstem.main([]), 0)
            launch.assert_called_once_with(None)
            launch.reset_mock()
            for args in (["--midi", "--video"], ["-m", "midi"], ["--input", "stems.zip"]):
                with self.assertRaises(SystemExit) as exc:
                    moonstem.main(args)
                self.assertEqual(exc.exception.code, 2)
            launch.assert_not_called()

    def test_standalone_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "piano.wav"
            write_wave(source, .25 * np.sin(2 * np.pi * 440 * np.arange(22050) / 22050))
            output = root / "output"
            output.mkdir()
            self.assertEqual(moonstem.unique_project(root, "Output"), root / "output-2")
            executable = os.environ.get("MOONSTEM_EXE")
            command = [str(Path(executable).resolve())] if executable else moonstem.command_line()
            self.assertEqual(subprocess.run([*command, "-m", "-i", str(source)], cwd=output, timeout=300).returncode, 0)
            self.assertTrue((output / "combined.mid").is_file())
            self.assertTrue((output / "01-piano.mid").is_file())
            self.assertFalse((output / "01-piano-raw.mid").exists())
            self.assertTrue((output / "melody.mid").is_file())
            self.assertTrue((output / "01-piano-melody.mid").is_file())
            self.assertFalse(any(path.is_dir() for path in output.iterdir()))
            self.assertEqual(subprocess.run([*command, "-v", "-i", str(source), "--still"], cwd=output, timeout=300).returncode, 0)
            self.assertTrue((output / "piano-preview.png").is_file())
            self.assertFalse((root / "piano-preview.png").exists())

    def test_project_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "piano.wav"
            write_wave(audio, np.zeros(22050))
            art = root / "art.png"
            Image.new("RGB", (8, 8), "blue").save(art)
            project = root / "song"
            self.assertEqual(run_mode(["--midi", "--import-only", "--project", str(project),
                                       "--input", str(audio), "--art", str(art)]), 0)
            config = moonstem.project_config(project)
            self.assertEqual(config["moonstem_project"], 1)
            values, count = moonstem.project_inputs(project)
            self.assertEqual(count, 1)
            # Windows may return an 8.3 alias for the temporary directory.
            self.assertTrue(Path(values["mix"]).samefile(audio))
            self.assertTrue(Path(values["stems"]).samefile(audio))
            self.assertTrue(Path(values["art"]).samefile(art))
            self.assertFalse(list(project.rglob("*.wav")))
            self.assertFalse((project / "visualizer.json").exists())
            self.assertEqual(values["master"], "")
            shutil.copyfile(audio, project / config["master"])

            # Projects created before the explicit identifier still reopen after being moved.
            config.pop("moonstem_project")
            config.pop("stem_source")
            (project / "source/stems").mkdir(parents=True)
            shutil.copyfile(audio, project / "source/mix.wav")
            shutil.copyfile(audio, project / "source/stems/piano.wav")
            config["mix"] = "source/mix.wav"
            config["stems"][0]["audio"] = "source/stems/piano.wav"
            config["art"] = None
            moonstem.write_json(project / "project.json", config)
            moved = root / "renamed"
            project.rename(moved)
            values, count = moonstem.project_inputs(moved)
            self.assertEqual(count, 1)
            self.assertTrue(Path(values["mix"]).samefile(moved / "source/mix.wav"))
            self.assertTrue(Path(values["master"]).samefile(moved / "master.wav"))
            with patch.object(moonstem, "launch_gui") as launch:
                self.assertEqual(moonstem.main(["--project", str(moved)]), 0)
                launch.assert_called_once_with(moved.resolve())

    def test_mix_from_stems(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stems = root / "stems"
            stems.mkdir()
            soundfile.write(stems / "piano.wav", np.full(22050, .25, dtype=np.float32), 22050, subtype="FLOAT")
            stereo = np.tile([.2, .1], (44100 * 2, 1))
            soundfile.write(stems / "bass.wav", stereo, 44100, subtype="FLOAT")
            soundfile.write(stems / "drums.wav", np.full(44100, .1, dtype=np.float32), 44100, subtype="FLOAT")
            project = root / "song"
            self.assertEqual(run_mode(["--midi", "--import-only", "--project", str(project),
                                       "--input", str(stems)]), 0)
            self.assertFalse(list(project.rglob("*.wav")))
            mix_path = root / "reference.wav"
            config = moonstem.project_config(project)
            with moonstem.stem_files(project, config) as paths:
                moonstem.combine_stems(list(paths.values()), mix_path)
            mix, rate = soundfile.read(mix_path)
            self.assertEqual((rate, mix.shape), (44100, (88200, 2)))
            np.testing.assert_allclose(mix[22050], [.55, .45], atol=.002)
            np.testing.assert_allclose(mix[66150], [.2, .1], atol=.002)

            analysis = moonstem.analyze(project)
            self.assertEqual(analysis["duration_seconds"], 2.0)
            self.assertEqual(len(analysis["signature"]["stems"]), 3)
            timestamp = (project / "analysis.json").stat().st_mtime_ns
            self.assertEqual(moonstem.analyze(project), analysis)
            self.assertEqual((project / "analysis.json").stat().st_mtime_ns, timestamp)

            loud = root / "loud.wav"
            soundfile.write(loud, np.full(44100, .8, dtype=np.float32), 44100, subtype="FLOAT")
            output = root / "combined.wav"
            moonstem.combine_stems([loud, loud], output)
            mixed, _ = soundfile.read(output)
            np.testing.assert_allclose(mixed, .99, atol=1e-5)

    def test_import_into_existing_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "song"
            project.mkdir()
            audio = project / "piano.wav"
            write_wave(audio, np.zeros(22050))
            original_hash = moonstem.digest(audio)
            notes = project / "notes.txt"
            notes.write_text("Keep these notes", encoding="utf-8")
            self.assertEqual(run_mode(["--midi", "--import-only", "--project", str(project),
                                       "--input", str(project)]), 0)
            config = moonstem.project_config(project)
            self.assertEqual(len(config["stems"]), 1)
            self.assertEqual(moonstem.digest(project / config["stems"][0]["audio"]), original_hash)
            self.assertEqual(moonstem.digest(audio), original_hash)
            self.assertEqual(notes.read_text(encoding="utf-8"), "Keep these notes")

            missing = root / "missing" / "song"
            self.assertNotEqual(run_mode(["--midi", "--import-only", "--project", str(missing),
                                          "--input", str(audio)]), 0)
            self.assertFalse(missing.parent.exists())
            conflict = root / "conflict"
            conflict.mkdir()
            (conflict / "source").write_text("Original content", encoding="utf-8")
            self.assertNotEqual(run_mode(["--midi", "--import-only", "--project", str(conflict),
                                          "--input", str(audio)]), 0)
            self.assertEqual((conflict / "source").read_text(encoding="utf-8"), "Original content")
            self.assertFalse((conflict / "project.json").exists())

            interrupted = root / "interrupted"
            interrupted.mkdir()
            rename = Path.rename

            def fail_preset_move(path, target):
                if target == interrupted / "project.json":
                    raise OSError("Simulated publication failure")
                return rename(path, target)

            with patch.object(Path, "rename", fail_preset_move):
                with self.assertRaisesRegex(OSError, "Simulated publication failure"):
                    moonstem.ingest(interrupted, None, audio, None)
            self.assertFalse((interrupted / "source").exists())
            self.assertFalse((interrupted / "project.json").exists())
            moonstem.ingest(interrupted, None, audio, None)
            self.assertTrue((interrupted / "project.json").is_file())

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
                result = subprocess.run(moonstem.command_line("--midi", "--project", project, "--analyze-only"),
                                        capture_output=True, text=True, errors="replace", timeout=60)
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
        defaults = visualizer.Settings()
        self.assertEqual((defaults.x, defaults.y, defaults.radius), (.25, .40, .16875))
        legacy = {"radius": .135, "x": .25, "y": .55, "opacity": .25}
        migrated = visualizer.Settings.from_preset(legacy)
        self.assertEqual((migrated.x, migrated.y, migrated.radius, migrated.opacity), (.25, .40, .16875, .25))
        self.assertEqual(legacy["radius"], .135)
        custom = visualizer.Settings.from_preset({"radius": .22, "x": .3, "y": .48})
        self.assertEqual((custom.x, custom.y, custom.radius), (.3, .48, .22))
        current = visualizer.Settings.from_preset({"preset_version": 2, "template": "Moonlight", "radius": .135, "y": .55})
        self.assertEqual((current.radius, current.y), (.135, .55))
        intermediate = visualizer.Settings.from_preset({"template": "Moonlight", "radius": .135, "y": .55})
        self.assertEqual((intermediate.radius, intermediate.y, intermediate.preset_version), (.16875, .40, 2))
        for path in moonstem.TEMPLATE_DIR.glob("*.json"):
            settings = visualizer.Settings.from_preset(moonstem.read_json(path))
            self.assertEqual(settings.template, path.stem)
            self.assertEqual((settings.x, settings.y, settings.radius), (.25, .40, .16875))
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
        self.assertEqual(moonstem.command_line("--midi"),
                         [sys.executable, "-u", str(moonstem.ROOT / "moonstem.py"), "--midi"])
        executable = moonstem.ROOT / "moonstem.exe"
        with patch.object(moonstem, "COMPILED_EXE", executable):
            self.assertEqual(moonstem.command_line("--video"), [str(executable), "--video"])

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
            self.assertEqual(run_mode(["--midi", "--import-only", "--project", str(project),
                                           "--input", str(root / "stems.zip"), "--mix", str(root / "mix.wav"),
                                           "--art", str(root / "art.png")]), 0)
            config = moonstem.project_config(project)
            self.assertEqual(len(config["stems"]), 3)
            self.assertTrue(Path(config["mix"]).samefile(root / "mix.wav"))
            self.assertTrue(Path(config["stem_source"]).samefile(root / "stems.zip"))
            self.assertFalse(list(project.rglob("*.wav")))
            with moonstem.stem_files(project, config) as paths:
                self.assertEqual(moonstem.digest(paths[config["stems"][0]["id"]]), moonstem.digest(root / "bass.wav"))
                extracted = list(paths.values())
            self.assertTrue(all(not path.exists() for path in extracted))
            self.assertEqual([s["instrument"] for s in config["stems"]], ["bass", "percussion", "piano"])
            self.assertNotEqual(run_mode(["--midi", "--import-only", "--project", str(project),
                                          "--input", str(root / "stems.zip")]), 0)
            self.assertFalse((project / "analysis.json").exists())
            config["bpm_override"] = 120
            moonstem.write_json(project / "project.json", config)
            self.assertEqual(run_mode(["--midi", "--project", str(project)]), 0)
            self.assertAlmostEqual(moonstem.read_json(project / "analysis.json")["duration_seconds"], 4.0)
            self.assertEqual(run_mode(["--midi", "--analyze-only", "--project", str(project)]), 0)
            review = moonstem.read_json(project / ".cache/review.json")
            self.assertEqual(review["bpm"], 120)
            self.assertEqual(review["stems"][1]["status"], "audio only")
            midi = pretty_midi.PrettyMIDI(str(project / "midi/combined.mid"))
            self.assertEqual(len(midi.instruments), 2)
            self.assertTrue(all(track.notes for track in midi.instruments))
            self.assertGreater(min(note.start for track in midi.instruments for note in track.notes), 0.3)
            self.assertAlmostEqual(midi.get_tempo_changes()[1][0], 120)
            self.assertTrue((project / "midi/README.txt").is_file())
            outputs = sorted(path for path in (project / "midi").glob("*.mid") if path.stem not in {"combined", "melody"})
            self.assertFalse((project / "daw").exists())
            self.assertTrue((project / "midi/melody.mid").is_file())
            self.assertEqual(len(list((project / "midi/melodies").glob("*.mid"))), len(outputs))
            before = [path.stat().st_mtime_ns for path in outputs]
            combined_time = (project / "midi/combined.mid").stat().st_mtime_ns
            self.assertEqual(run_mode(["--midi", "--project", str(project)]), 0)
            self.assertEqual(before, [path.stat().st_mtime_ns for path in outputs])
            self.assertEqual(combined_time, (project / "midi/combined.mid").stat().st_mtime_ns)
            edited = pretty_midi.PrettyMIDI(str(outputs[0]))
            edited.instruments[0].notes[0].velocity = 1
            edited.write(str(outputs[0]))
            edited_hash = moonstem.digest(outputs[0])
            self.assertEqual(run_mode(["--midi", "--project", str(project)]), 0)
            self.assertIn(edited_hash, [moonstem.digest(path) for path in (project / ".cache/preserved").glob("*.mid")])
            config["stems"][0]["transcribe"] = False
            moonstem.write_json(project / "project.json", config)
            self.assertEqual(run_mode(["--midi", "--project", str(project)]), 0)
            self.assertFalse(outputs[0].exists())
            self.assertEqual(len(pretty_midi.PrettyMIDI(str(project / "midi/combined.mid")).instruments), 1)
            shutil.copyfile(root / "mix.wav", project / "master.wav")
            self.assertEqual(run_mode(["--video", "--project", str(project), "--visualizer", "--still", "--at", "1"]), 0)
            with Image.open(project / "video/preview.png") as preview:
                self.assertEqual(preview.size, (1920, 1080))
            self.assertEqual(run_mode(["--video", "--project", str(project),
                                           "--visualizer", "Ice Blue", "--preview-seconds", "0.5"]), 0)
            self.assertEqual(run_mode(["--video", "--project", str(project), "--visualizer"]), 0)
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
            self.assertEqual(run_mode(["--video", "--project", str(project), "--visualizer"]), 0)
            self.assertEqual(movie.stat().st_mtime_ns, mtime)
            static = root / "static.mp4"
            self.assertEqual(run_mode(["--video", "-i", str(root / "mix.wav"), "--art", str(root / "art.png"), "-o", str(static)]), 0)
            self.assertTrue(static.is_file())
            duration = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(static)],
                                      check=True, capture_output=True, text=True)
            self.assertAlmostEqual(float(duration.stdout), 4, delta=0.1)
            single = root / "single"
            self.assertEqual(run_mode(["--midi", "-i", str(root / "piano.wav"), "--project", str(single), "--import-only"]), 0)
            self.assertEqual(len(moonstem.project_config(single)["stems"]), 1)
            self.assertIsNone(moonstem.project_config(single)["art"])


if __name__ == "__main__":
    unittest.main()
