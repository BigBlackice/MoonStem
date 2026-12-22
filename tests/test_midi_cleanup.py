"""Synthetic MIDI and cached inference regression coverage."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mido
import numpy as np
import pretty_midi

import moonstem
from midi_cleanup import Evidence, clean_midi, cleanup_options, melody_midi, note_stats
from midi_prediction import load_predictions, save_predictions, prediction_signature
from midi_profiles import BASIC_PITCH_DEFAULTS, effective_profile, select_profile
from test_moonstem import run_mode, write_wave


def make_midi(*events):
    midi = pretty_midi.PrettyMIDI(initial_tempo=120, resolution=960)
    instrument = pretty_midi.Instrument(40, name="violin")
    instrument.notes = [pretty_midi.Note(velocity, pitch, start, end) for pitch, start, end, velocity in events]
    midi.instruments.append(instrument)
    return midi


class CleanupTest(unittest.TestCase):
    def test_duplicates_overlap_fragments_repeats_and_quiet_notes(self):
        raw = make_midi((60, 1, 2, 80), (60, 1, 2, 78), (60, 2.035, 2.12, 72),
                        (62, 3, 3.2, 12), (62, 3.23, 3.43, 12), (64, 4, 4.5, 65), (64, 4.4, 4.8, 70))
        cleaned, stages = clean_midi(raw, cleanup_options({"merge_gap_ms": 60}))
        self.assertEqual(stages["duplicates"], 1)
        self.assertEqual(stages["merged"], 1)
        self.assertEqual(stages["overlaps"], 1)
        self.assertEqual(len(raw.instruments[0].notes), 7)
        notes = cleaned.instruments[0].notes
        self.assertAlmostEqual(notes[0].start, 1)
        self.assertAlmostEqual(notes[0].end, 2.12)
        self.assertEqual([n.velocity for n in notes if n.pitch == 62], [12, 12])
        self.assertEqual(len([n for n in notes if n.pitch == 64]), 2)

    def test_harmonics_chords_and_octave_correction(self):
        raw = make_midi((60, 1, 2, 100), (72, 1.01, 1.95, 25), (64, 1, 2, 83), (72, 3, 4, 85))
        cleaned, stages = clean_midi(raw, cleanup_options({"suppress_harmonics": True}))
        self.assertEqual(stages["harmonics"], 1)
        self.assertEqual([n.pitch for n in cleaned.instruments[0].notes], [60, 64, 72])
        self.assertEqual(note_stats(clean_midi(raw, cleanup_options())[0])["notes"], 4)
        octave = make_midi((60, 1, 1.4, 85), (72, 1.42, 1.5, 35), (62, 1.54, 2, 85))
        corrected, stages = clean_midi(octave, cleanup_options({"correct_octave_errors": True}))
        self.assertEqual(stages["octaves"], 1)
        self.assertEqual([n.pitch for n in corrected.instruments[0].notes], [60, 60, 62])
        self.assertEqual(clean_midi(octave, cleanup_options())[0].instruments[0].notes[1].pitch, 72)

    def test_melody_uses_continuity_and_rest_boundaries(self):
        raw = make_midi((60, 1, 1.5, 85), (84, 1, 1.5, 105), (62, 1.55, 2, 85),
                        (76, 1.55, 2, 110), (64, 2.05, 2.5, 85), (72, 3.5, 4.0, 90),
                        (72, 4.1, 4.5, 90))
        options = cleanup_options({"extract_melody": True, "melody_weights": {"pitch_continuity": 1.1, "octave_jump": .9}})
        melody = melody_midi(raw, options, lambda n: Evidence(.9 if n.pitch in (60, 62, 64, 72) else .3))
        notes = melody.instruments[0].notes
        self.assertEqual([n.pitch for n in notes], [60, 62, 64, 72, 72])
        self.assertEqual((notes[0].start, notes[2].end, notes[3].start), (1, 2.5, 3.5))
        self.assertEqual(note_stats(melody)["max_polyphony"], 1)
        limited, _ = clean_midi(raw, cleanup_options({"max_polyphony": 1}))
        self.assertEqual(note_stats(limited)["max_polyphony"], 1)
        self.assertEqual(note_stats(raw)["max_polyphony"], 2)

    def test_timing_tempo_metadata_and_optional_stages(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "tempo.mid"
            source = mido.MidiFile(ticks_per_beat=480)
            track = mido.MidiTrack(); source.tracks.append(track)
            track.extend([mido.MetaMessage("set_tempo", tempo=500000), mido.MetaMessage("time_signature", numerator=3, denominator=4),
                          mido.Message("note_on", note=60, velocity=70, time=960),
                          mido.Message("note_off", note=60, time=480), mido.MetaMessage("set_tempo", tempo=666667, time=480),
                          mido.Message("note_on", note=62, velocity=40, time=480), mido.Message("pitchwheel", pitch=123, time=1),
                          mido.Message("note_off", note=62, time=479)])
            source.save(path)
            raw = pretty_midi.PrettyMIDI(str(path))
            cleaned, stages = clean_midi(raw, cleanup_options({"remove_pitch_bends": True}))
            self.assertEqual(stages["pitch_bends"], 1)
            np.testing.assert_array_equal(raw.get_tempo_changes(), cleaned.get_tempo_changes())
            self.assertEqual(raw.time_signature_changes[0].numerator, cleaned.time_signature_changes[0].numerator)
            self.assertEqual([(n.start, n.end, n.velocity) for n in raw.instruments[0].notes],
                             [(n.start, n.end, n.velocity) for n in cleaned.instruments[0].notes])
            modified, _ = clean_midi(raw, cleanup_options({"quantize_strength": .5, "velocity_target": 80}))
            self.assertTrue(all(n.end > n.start for n in modified.instruments[0].notes))
            self.assertIsNone(note_stats(clean_midi(pretty_midi.PrettyMIDI(), cleanup_options())[0])["pitch_range"])

    def test_profile_selection_and_validation(self):
        examples = {"03-2-bass.wav": "bass", "04-3-guitar.wav": "guitar", "05-4-KEYBOARD.wav": "piano",
                    "07-6-strings.wav": "strings-ensemble", "08-7-synth.wav": "synth",
                    "01-0-backing-vocals.wav": "backing-vocals", "unknown.wav": "default"}
        for filename, expected in examples.items():
            self.assertEqual(select_profile(filename), expected)
        stem = {"id": "01-violin", "original": "01-violin.wav", "instrument": "violin"}
        name, settings, cleanup = effective_profile(stem, {"profile_schema": 1}, moonstem.PROFILE_DIR)
        self.assertEqual((name, settings["minimum_frequency"], cleanup["max_polyphony"]), ("violin", 196, 1))
        _, settings, _ = effective_profile(stem, {}, moonstem.PROFILE_DIR, override="default")
        self.assertEqual(settings, BASIC_PITCH_DEFAULTS)
        _, settings, cleanup = effective_profile(stem, {}, moonstem.PROFILE_DIR, override="strings-ensemble")
        self.assertIsNone(settings["minimum_frequency"])
        self.assertIsNone(cleanup["max_polyphony"])
        with self.assertRaises(ValueError):
            cleanup_options({"quantize_strength": 1.5})
        with self.assertRaises(ValueError):
            cleanup_options({"melody_weights": {"unknown": 1}})
        with self.assertRaises(ValueError):
            effective_profile(stem, {"transcription": {"unknown": 1}}, moonstem.PROFILE_DIR)
        with tempfile.TemporaryDirectory() as temp:
            custom = Path(temp)
            moonstem.write_json(custom / "violin.json", {"instrument": "violin", "transcription": {"onset_threshold": .7}, "cleanup": {"minimum_velocity": 13}})
            _, settings, cleanup = effective_profile({**stem, "cleanup": {"minimum_velocity": 6}},
                                                      {"profile_schema": 1, "transcription": {"frame_threshold": .43}},
                                                      moonstem.PROFILE_DIR, custom)
            self.assertEqual((settings["onset_threshold"], settings["frame_threshold"], cleanup["minimum_velocity"]), (.7, .43, 6))

    def test_prediction_cache_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "predictions.npz"
            signature = prediction_signature("audio", "model")
            data = {"note": np.ones((3, 88), np.float32), "onset": np.zeros((3, 88), np.float32),
                    "contour": np.zeros((3, 264), np.float32)}
            save_predictions(path, signature, data)
            np.testing.assert_array_equal(load_predictions(path, signature)["note"], data["note"])
            for changed in (prediction_signature("different", "model"), prediction_signature("audio", "different"),
                            {**signature, "schema": 2}, {**signature, "preprocessing": {}}):
                self.assertIsNone(load_predictions(path, changed))
            path.write_bytes(b"corrupt")
            self.assertIsNone(load_predictions(path, signature))

    def test_compare_and_regenerate_without_inference(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "07-6-strings.wav"
            t = np.arange(22050 * 3) / 22050
            samples = .2 * (np.sin(2 * np.pi * 220 * t) + np.sin(2 * np.pi * 330 * t)) * (t > .5)
            write_wave(audio, samples)
            project = root / "song"
            self.assertEqual(run_mode(["--midi", "--project", str(project), "-i", str(audio), "--compare"]), 0)
            config = moonstem.project_config(project)
            stem = config["stems"][0]["id"]
            cache = project / f".cache/basic-pitch/{stem}.npz"
            raw = project / f".cache/raw/{stem}.mid"
            timestamp, original = cache.stat().st_mtime_ns, moonstem.digest(raw)
            report = moonstem.read_json(project / ".cache/review.json")["stems"][0]
            for relative in (report["raw"], report["midi"], report["melody"], report["comparison"]["default"], report["comparison"]["polyphonic"]):
                self.assertTrue((project / relative).is_file())
            config["cleanup"] = {"minimum_velocity": 127}
            moonstem.write_json(project / "project.json", config)
            with patch("vendor.basic_pitch.inference.run_inference", side_effect=AssertionError("Unexpected inference")):
                with patch("vendor.basic_pitch.ICASSP_2022_MODEL_PATH", root / "unavailable.onnx"):
                    self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--cleanup-only"]), 0)
                self.assertEqual(moonstem.digest(raw), original)
                config["transcription"] = {"onset_threshold": .6}
                moonstem.write_json(project / "project.json", config)
                self.assertEqual(moonstem.main(["--midi", "--project", str(project)]), 0)
            self.assertEqual(cache.stat().st_mtime_ns, timestamp)
            self.assertTrue(raw.is_file())
            from vendor.basic_pitch.inference import run_inference
            with patch("vendor.basic_pitch.inference.run_inference", wraps=run_inference) as inference:
                self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--no-cache"]), 0)
                self.assertEqual(inference.call_count, 1)
                self.assertEqual(cache.stat().st_mtime_ns, timestamp)
                self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--force-transcription"]), 0)
                self.assertEqual(inference.call_count, 2)
                self.assertNotEqual(cache.stat().st_mtime_ns, timestamp)

    def test_simplified_layout_and_melody_options(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "piano.wav"
            write_wave(audio, np.zeros(22050 * 3))
            project = root / "song"
            moonstem.ingest(project, None, audio, None)
            config = moonstem.project_config(project)
            original = config["stems"][0]
            config["stems"] = [original, {**original, "id": "02-bass", "original": "bass.wav", "instrument": "bass"}]
            config["cleanup"] = {"minimum_velocity": 80, "max_polyphony": None}
            moonstem.write_json(project / "project.json", config)
            # Simulate a project created with the previous DAW layout.
            old_raw = project / "daw/midi/raw"
            old_raw.mkdir(parents=True)
            for entry in config["stems"]:
                make_midi((60, .5, 1, 100), (64, .5, 1, 60), (62, 1.1, 1.7, 100)).write(
                    str(old_raw / f"{entry['id']}.mid"))
            old_hash = moonstem.digest(old_raw / "01-piano.mid")
            with patch("vendor.basic_pitch.inference.run_inference", side_effect=AssertionError("Unexpected inference")):
                self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--cleanup-only"]), 0)
                midi = project / "midi"
                self.assertFalse((project / "daw").exists())
                self.assertEqual(moonstem.digest(project / ".cache/raw/01-piano.mid"), old_hash)
                self.assertEqual(moonstem.digest(project / ".cache/legacy-daw/midi/raw/01-piano.mid"), old_hash)
                self.assertEqual({p.name for p in midi.iterdir()}, {"README.txt", "combined.mid", "melody.mid", "01-piano.mid", "02-bass.mid", "melodies"})
                combined = pretty_midi.PrettyMIDI(str(midi / "melody.mid"))
                self.assertEqual(len(combined.instruments), 2)
                for track, name in zip(combined.instruments, ("01-piano", "02-bass")):
                    individual = pretty_midi.PrettyMIDI(str(midi / f"melodies/{name}.mid")).instruments[0]
                    self.assertEqual(track.program, individual.program)
                    self.assertEqual([(n.pitch, n.start, n.end) for n in track.notes],
                                     [(n.pitch, n.start, n.end) for n in individual.notes])
                cleaned = pretty_midi.PrettyMIDI(str(midi / "01-piano.mid"))
                self.assertEqual(len(cleaned.instruments[0].notes), 2)
                self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--cleanup-only", "--no-cleanup", "--no-melody"]), 0)
                self.assertFalse((midi / "melody.mid").exists())
                self.assertFalse((midi / "melodies").exists())
                uncleaned = pretty_midi.PrettyMIDI(str(midi / "01-piano.mid"))
                self.assertEqual(len(uncleaned.instruments[0].notes), 3)
                self.assertEqual(moonstem.digest(project / ".cache/raw/01-piano.mid"), old_hash)


if __name__ == "__main__":
    unittest.main()
