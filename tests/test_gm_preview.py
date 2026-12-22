"""General MIDI export, preview-only and optional real FluidSynth integration tests."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mido
import numpy as np
import pretty_midi
import soundfile

import moonstem
from gm_midi import ChannelExhaustionError, allocate_channels, apply_mapping, write_channel_midi
from midi_preview import preview_options
from midi_profiles import effective_midi_mapping, select_profile
from test_moonstem import run_mode, write_wave


def note_track(program=0, drum=False, name="Instrument", start=.6, end=1.2, pitch=60):
    instrument = pretty_midi.Instrument(program, is_drum=drum, name=name)
    instrument.notes.append(pretty_midi.Note(90, pitch, start, end))
    return instrument


class GeneralMidiTest(unittest.TestCase):
    def test_instrument_profiles_and_manual_fallback(self):
        cases = {"01-strings.wav": 48, "02-acoustic-guitar.wav": 25, "03-electric-guitar.wav": 27,
                 "electric bass.wav": 33, "synth bass.wav": 38, "keyboard.wav": 0, "violin.wav": 40,
                 "viola.wav": 41, "cello.wav": 42, "double bass.wav": 43, "choir.wav": 52,
                 "synth lead.wav": 80, "warm synth pad.wav": 89, "drums.wav": 0}
        for filename, program in cases.items():
            name = select_profile(filename)
            mapping, fallback = effective_midi_mapping(name, {}, {}, moonstem.PROFILE_DIR)
            self.assertEqual(mapping, {"program": program, "is_drum": filename == "drums.wav"}, filename)
            self.assertFalse(fallback, filename)
        mapping, fallback = effective_midi_mapping("default", {}, {"midi_fallback": {"program": 14}}, moonstem.PROFILE_DIR)
        self.assertTrue(fallback)
        self.assertEqual(mapping["program"], 14)
        mapping, _ = effective_midi_mapping("violin", {"midi": {"program": 41}}, {"midi": {"program": 42}}, moonstem.PROFILE_DIR)
        self.assertEqual(mapping["program"], 41)
        with self.assertRaises(ValueError):
            effective_midi_mapping("piano", {"midi": {"program": 128}}, {}, moonstem.PROFILE_DIR)

    def test_channel_allocation_and_timing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "combined.mid"
            midi = pretty_midi.PrettyMIDI(initial_tempo=136, resolution=960)
            midi.time_signature_changes.append(pretty_midi.TimeSignature(3, 4, 0))
            for number in range(15):
                instrument = note_track(number, name=f"Track {number}")
                instrument.pitch_bends.append(pretty_midi.PitchBend(123, .8))
                midi.instruments.append(instrument)
                if number == 5:
                    midi.instruments.append(note_track(0, True, "Drums", pitch=36))
            channels = allocate_channels(midi)
            self.assertEqual(len(set(channels)), 16)
            write_channel_midi(midi, path)
            written = mido.MidiFile(path)
            self.assertEqual(written.type, 1)
            self.assertEqual(len(written.tracks), 17)
            for track, instrument, channel in zip(written.tracks[1:], midi.instruments, channels):
                messages = [msg for msg in track if not msg.is_meta]
                self.assertEqual(messages[0].type, "program_change")
                self.assertEqual(messages[0].time, 0)
                self.assertEqual(messages[0].program, instrument.program)
                self.assertTrue(all(msg.channel == channel for msg in messages))
                self.assertEqual(channel == 9, instrument.is_drum)
            recovered = pretty_midi.PrettyMIDI(str(path))
            self.assertAlmostEqual(recovered.get_tempo_changes()[1][0], 136, delta=.01)
            self.assertEqual(recovered.time_signature_changes[0].numerator, 3)
            for a, b in zip(midi.instruments, recovered.instruments):
                self.assertEqual((a.name, a.program, a.is_drum), (b.name, b.program, b.is_drum))
                self.assertAlmostEqual(a.notes[0].start, b.notes[0].start, delta=.001)
                self.assertAlmostEqual(a.notes[0].end, b.notes[0].end, delta=.001)
                self.assertEqual(a.notes[0].velocity, b.notes[0].velocity)
                if a.pitch_bends:
                    self.assertEqual(b.pitch_bends[0].pitch, 123)
            midi.instruments.append(note_track(27))
            with self.assertRaisesRegex(ChannelExhaustionError, "15 independent GM channels"):
                allocate_channels(midi)
            drums = pretty_midi.PrettyMIDI()
            drums.instruments.extend([note_track(0, True), note_track(8, True)])
            with self.assertRaisesRegex(ChannelExhaustionError, "Multiple drum kits"):
                allocate_channels(drums)

    def test_mapping_regeneration_preserves_raw(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "electric-guitar.wav"
            t = np.arange(44100) / 22050
            write_wave(source, .25 * np.sin(2 * np.pi * 440 * t) * (t > .4))
            project = root / "song"
            self.assertEqual(run_mode(["--midi", "-i", str(source), "--project", str(project), "--extract-melody"]), 0)
            config = moonstem.project_config(project)
            stem = config["stems"][0]["id"]
            raw = project / f".cache/raw/{stem}.mid"
            cache = project / f".cache/basic-pitch/{stem}.npz"
            original_raw, original_cache = moonstem.digest(raw), moonstem.digest(cache)
            for variant in (f"midi/{stem}.mid", f"midi/melodies/{stem}.mid", "midi/combined.mid", "midi/melody.mid"):
                midi = pretty_midi.PrettyMIDI(str(project / variant))
                self.assertTrue(midi.instruments)
                self.assertEqual(midi.instruments[0].program, 27)
            config["stems"][0]["midi"] = {"program": 0, "is_drum": True}
            moonstem.write_json(project / "project.json", config)
            self.assertEqual(run_mode(["--midi", "--project", str(project), "--cleanup-only", "--extract-melody"]), 0)
            for variant in (f"midi/{stem}.mid", f"midi/melodies/{stem}.mid", "midi/combined.mid", "midi/melody.mid"):
                midi = mido.MidiFile(project / variant)
                self.assertTrue(all(msg.channel == 9 for track in midi.tracks for msg in track if hasattr(msg, "channel")))
            self.assertEqual(run_mode(["--midi", "--project", str(project), "--cleanup-only", "--no-gm-mapping"]), 0)
            mapped = pretty_midi.PrettyMIDI(str(project / "midi/combined.mid"))
            self.assertFalse(mapped.instruments[0].is_drum)
            self.assertEqual(mapped.instruments[0].program, pretty_midi.PrettyMIDI(str(raw)).instruments[0].program)
            self.assertEqual(moonstem.digest(raw), original_raw)
            self.assertEqual(moonstem.digest(cache), original_cache)

    def test_combined_capacity_error_retains_individual_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            reference = root / "piano.wav"
            write_wave(reference, np.zeros(22050))
            project = root / "song"
            moonstem.ingest(project, None, reference, None)
            config = moonstem.project_config(project)
            stem = config["stems"][0]
            config["stems"] = [{**stem, "id": f"{i:02d}-piano"} for i in range(16)]
            moonstem.write_json(project / "project.json", config)
            raw_dir = project / "daw/midi/raw"
            raw_dir.mkdir(parents=True)
            midi = pretty_midi.PrettyMIDI(initial_tempo=120)
            midi.instruments.append(note_track())
            for entry in config["stems"]:
                midi.write(str(raw_dir / (entry["id"] + ".mid")))
            previous = project / "daw/combined.mid"
            midi.write(str(previous))
            fingerprint = moonstem.digest(previous)
            self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--cleanup-only"]), 1)
            self.assertEqual(moonstem.digest(previous), fingerprint)
            report = moonstem.read_json(project / ".cache/review.json")
            self.assertIn("15 independent GM channels", report["combined_error"])
            self.assertEqual(len(list((project / "midi").glob("*.mid"))), 16)


class PreviewTest(unittest.TestCase):
    def fixture(self, root):
        source = root / "reference.wav"
        write_wave(source, np.zeros(22050 * 3))
        project = root / "song"
        moonstem.ingest(project, None, source, None)
        combined = pretty_midi.PrettyMIDI(initial_tempo=120)
        combined.instruments.extend([note_track(0, start=.6, end=1.4), note_track(40, name="Violin", start=.8, end=1.8)])
        (project / "midi").mkdir(parents=True)
        write_channel_midi(combined, project / "midi/combined.mid")
        for i, instrument in enumerate(combined.instruments):
            individual = pretty_midi.PrettyMIDI(initial_tempo=120)
            individual.instruments.append(instrument)
            write_channel_midi(individual, project / f"midi/0{i+1}.mid")
        return project

    def test_missing_dependencies_and_preview_only_padding(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = self.fixture(root)
            with patch.dict(os.environ, {"MOONSTEM_SOUNDFONT": "", "MOONSTEM_FLUIDSYNTH": ""}):
                with patch("moonstem.transcribe", side_effect=AssertionError("Unexpected transcription")), patch("moonstem.analyze", side_effect=AssertionError("Unexpected analysis")):
                    self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--preview-only"]), 1)
            font = root / "fixture.sf2"
            font.touch()
            with patch.dict(os.environ, {"MOONSTEM_FLUIDSYNTH": ""}), patch("midi_preview.shutil.which", return_value=None):
                self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--preview-only", "--soundfont", str(font)]), 1)
            def fake_renderer(executable, soundfont, midi, output, settings, cancel):
                self.assertEqual(settings["sample_rate"], 24000)
                self.assertEqual(settings["gain"], .3)
                frames = 48000 if midi.name == "combined.mid" else 24000
                soundfile.write(output, np.zeros((frames, 2)), settings["sample_rate"])
            with patch("midi_preview.shutil.which", return_value="fluidsynth"), patch("midi_preview.render_midi", side_effect=fake_renderer), \
                    patch("moonstem.transcribe", side_effect=AssertionError("Unexpected transcription")), patch("moonstem.analyze", side_effect=AssertionError("Unexpected analysis")):
                self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--preview-only", "--render-individual",
                                                "--soundfont", str(font), "--preview-sample-rate", "24000", "--preview-gain", ".3"]), 0)
            wavs = list((project / "midi/previews").rglob("*.wav"))
            self.assertEqual(len(wavs), 3)
            self.assertTrue(all(soundfile.info(wav).frames == 72000 for wav in wavs))
            original = {wav: moonstem.digest(wav) for wav in wavs}
            with patch("midi_preview.shutil.which", return_value="fluidsynth"), patch("midi_preview.render_midi", side_effect=RuntimeError("Failed render")):
                self.assertEqual(moonstem.main(["--midi", "--project", str(project), "--preview-only", "--soundfont", str(font)]), 1)
            self.assertTrue(all(moonstem.digest(wav) == value for wav, value in original.items()))
            with self.assertRaises(ValueError):
                preview_options({"gain": 11})

    @unittest.skipUnless(os.environ.get("MOONSTEM_FLUIDSYNTH") and os.environ.get("MOONSTEM_SOUNDFONT"),
                         "Optional real FluidSynth executable and SF2 test font not configured")
    def test_live_fluidsynth_preview(self):
        with tempfile.TemporaryDirectory() as temp:
            project = self.fixture(Path(temp))
            self.assertEqual(run_mode(["--midi", "--project", str(project), "--preview-only", "--render-individual"]), 0)
            wavs = list((project / "midi/previews").rglob("*.wav"))
            self.assertEqual(len(wavs), 3)
            arrangements = [soundfile.read(wav, always_2d=True) for wav in wavs]
            self.assertTrue(all(rate == 48000 for _, rate in arrangements))
            self.assertEqual(len({len(samples) for samples, _ in arrangements}), 1)
            for samples, _ in arrangements:
                self.assertLess(float(np.max(np.abs(samples[:int(.4 * 48000)]))), .001)
                self.assertGreater(float(np.max(np.abs(samples[int(.6 * 48000):int(2 * 48000)]))), .001)


if __name__ == "__main__":
    unittest.main()
