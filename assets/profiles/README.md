# Instrument profiles and MIDI cleanup

MoonStem selects profiles automatically from stem names, including numeric prefixes, keyboard aliases, string ensembles and backing vocals. Unknown names use `default`. Profiles are experimental starting points. Listen to raw and cleaned MIDI before judging transcription accuracy.

## Configuration and precedence

Bundled profiles are JSON files in this directory. `--profile-dir <folder>` overlays files by name on the bundled directory. Start by copying the relevant profile, then edit its `transcription`, `cleanup` and `midi` objects. `default.json` contains the bundled Basic Pitch 0.4.0 transcription defaults. A profile inherits those defaults and the default cleanup settings. Partial profiles override just the specified fields.

A project may also specify a profile, global overrides and per-stem overrides in `project.json`. The CLI `--profile` overrides automatic, per-stem and project profile selection. Settings precedence is default profile, selected profile, project overrides, per-stem overrides, then CLI cleanup/melody options. Existing projects' unchanged legacy transcription defaults are replaced by the selected profile; explicitly changed values are retained. For new projects, `transcription` and `cleanup` initially contain empty objects.

Example project fragment:

```json
{
  "profile_schema": 1,
  "transcription": {},
  "cleanup": {},
  "stems": [
    {
      "id": "01-07-6-strings",
      "instrument": "strings",
      "profile": "strings-ensemble",
      "cleanup": {"minimum_velocity": 5, "extract_melody": true}
    }
  ]
}
```

Edit the existing stem entries, retaining their audio paths and other fields. A profile defines decoding, cleanup and MIDI instrument assignment. Percussion remains audio-only unless enabled explicitly.

## General MIDI assignment

Every bundled profile includes a `midi` object. Programs are zero-based, and `is_drum` routes percussion to MIDI channel 10.

```json
"midi": {"program": 40, "is_drum": false}
```

| Profile | GM program |
| --- | ---: |
| `piano` | 0 |
| `guitar`, `acoustic-guitar` | 25 |
| `electric-guitar` | 27 |
| `bass` | 33 |
| `synth-bass` | 38 |
| `violin` | 40 |
| `viola` | 41 |
| `cello` | 42 |
| `contrabass` | 43 |
| `strings-ensemble` | 48 |
| `choir`, `backing-vocals` | 52 |
| `vocals` | 53 |
| `synth`, `synth-lead` | 80 |
| `warm-synth-pad` | 89 |
| `drums` | 0 (percussion channel 10) |
| `default`, `other` | Configurable fallback, initially 0 |

Mapping precedence is the profile's `midi` settings, project `midi` overrides, then individual stem `midi` overrides. Older custom profiles without a mapping inherit the corresponding bundled mapping when available. Set `midi_fallback` in `project.json`, for example `{"program": 89, "is_drum": false}`, to choose a fallback for unidentified instruments; MoonStem logs when it uses one. Individual stem overrides can specify either field independently. Set `gm_mapping` to `false` or pass `--no-gm-mapping` to retain the programs in raw MIDI.

Cleaned, melody, polyphonic comparison and combined exports have Program Change events at time zero. Combined MIDI uses Type 1, retains individual instrument tracks and allocates exclusive channels to up to 15 melodic tracks. Percussion shares reserved channel 10; different drum kits cannot share that channel. If capacity is exceeded, MoonStem reports the error and retains the individual exports and any previous combined file without replacing it. Raw MIDI and the prediction cache are unaffected by mapping-only changes.

Basic Pitch is a pitched-audio model. Enabling transcription on percussion routes its notes to the GM kit but does not detect specific drum types. Check percussion note assignments manually.

In a GM-equipped DAW, import the combined MIDI at time zero. For FL Studio's FLEX General MIDI import, use the MIDI import dialog's FLEX channel type and one channel per track, with event realignment disabled to preserve leading silence. [MIDI import documentation](https://www.image-line.com/fl-studio-learning-content/fl-studio-online-manual/html/automation_midiimport.htm)

## Basic Pitch transcription

| Parameter | Units and effect | Default |
| --- | --- | --- |
| `instrument` | Profile label, required string in profile files | `default` |
| `onset_threshold` | Activation threshold, (0, 1]; higher values reject weak attacks | 0.5 |
| `frame_threshold` | Activation threshold, (0, 1]; higher values reject weak sustained notes | 0.3 |
| `minimum_note_length` | Milliseconds; decoder's minimum note length | 127.7 |
| `minimum_frequency` | Hz; lower note limit, `null` disables | null |
| `maximum_frequency` | Hz; upper note limit, `null` disables | null |
| `melodia_trick` | Enables Basic Pitch's secondary note-detection pass | true |
| `multiple_pitch_bends` | Allows bends on overlapping notes using separate MIDI instruments | false |

All seven parameters match the bundled Basic Pitch 0.4.0 ONNX decoder. Solo violin uses the experimental 196–2637 Hz range, higher thresholds and 160 ms minimum length. String ensembles retain the full model pitch range and polyphony.

## Cleanup parameters

All operations are independently configurable. Disable filters with their neutral values, switches with `false`, or the whole cleanup using `enabled: false`. Original raw MIDI remains available.

| Parameter | Units and effect | Default |
| --- | --- | --- |
| `enabled` | Enable custom cleanup | true |
| `minimum_velocity` | MIDI velocity 0–127, zero disables | 0 |
| `minimum_duration_ms` | Minimum note duration in ms, after fragment merging | 0 |
| `minimum_pitch`, `maximum_pitch` | Inclusive MIDI pitch range | 0, 127 |
| `remove_duplicates` | Remove same-pitch notes with matching start and end within 5 ms | true |
| `correct_overlaps` | Trim same-pitch overlaps, resolve simultaneous same-pitch duplicates | true |
| `merge_gap_ms` | Maximum positive gap for same-pitch fragment joining; zero disables | 0 |
| `merge_velocity_tolerance` | Maximum velocity difference between fragments | 15 |
| `merge_onset_threshold` | Merge only weak re-attacks when prediction onset evidence exists | 0.35 |
| `merge_fragment_ms` | Shorter fragment must be no longer than this in ms; without prediction evidence it must also be less than half the longer note | 180 |
| `suppress_harmonics` | Suppress weak, simultaneous, substantially overlapping upper harmonics | false |
| `harmonic_onset_ms` | Maximum onset difference in ms | 35 |
| `harmonic_overlap` | Minimum fraction of upper note covered by the fundamental, 0–1 | 0.8 |
| `harmonic_strength_ratio` | Maximum upper/fundamental relative velocity and detection strength, 0–1 | 0.5 |
| `correct_octave_errors` | Correct isolated weak short octave deviations between nearby pitches | false |
| `octave_error_max_ms` | Maximum candidate duration in ms | 180 |
| `max_polyphony` | Simultaneous notes per stem, `null` disables | null |
| `extract_melody` | Generate separate monophonic melody; use optimized path for a one-note polyphony cap | true |
| `remove_pitch_bends` | Drop pitch-bend events | false |
| `quantize_strength` | Move start toward nearest tempo-aware grid point, 0–1; duration preserved | 0 |
| `quantize_division` | Grid subdivisions per quarter note (4 = sixteenth notes), 1–32 | 4 |
| `velocity_target` | Desired average MIDI velocity, 1–127; `null` disables scaling | null |
| `phrase_gap_ms` | Rest duration in ms that resets melodic continuity | 650 |

Melody extraction optimizes a non-overlapping note path with silence between notes. It scores candidate notes from cached note/onset predictions (velocity fallback when unavailable), velocity, duration and continuity. These nonnegative weights in `melody_weights` can be independently changed; zero disables the corresponding score term.

| Weight | Meaning | Default |
| --- | --- | --- |
| `detection` | Neural note and attack confidence | 1.0 |
| `velocity` | MIDI velocity contribution | 0.6 |
| `duration` | Reward sustained notes up to 500 ms | 0.5 |
| `pitch_continuity` | Penalty for large pitch jumps within a phrase | 0.35 |
| `temporal_continuity` | Reward close successive notes | 0.18 |
| `octave_jump` | Additional penalty for jumps of at least an octave within a phrase | 0.45 |
| `harmonic` | Penalty for suspected upper harmonics | 1.2 |
| `range` | Penalty for notes outside configured cleanup pitch limits | 0.35 |
| `silence` | Rest alternative; higher scores make the path omit more weak notes | 0.35 |

For polyphonic instruments, melody is a separate file and the cleaned chord track remains polyphonic. Solo violin, cello, bass and lead vocals start with a one-note limit and melody extraction. String ensembles, backing vocals, piano, guitar, synth and unknown instruments preserve polyphony by default. Harmonic and octave detection are heuristics, so a weak harmonic-looking note may still be intentional. Quantization and normalization are off by default. Individual cleaned tracks retain the raw MIDI timing and tempo metadata; combined MIDI uses the first cleaned track's tempo map and warns if maps differ.

## CLI and comparison

```sh
python moonstem.py --midi --project projects/song --compare
python moonstem.py --midi --project projects/song --profile violin
python moonstem.py --midi --project projects/song --profile-dir my-profiles
python moonstem.py --midi --project projects/song --cleanup-only --extract-melody
python moonstem.py --midi --project projects/song --no-cleanup --no-melody
python moonstem.py --midi --project projects/song --force-transcription --verbose
python moonstem.py --midi --project projects/song --no-cache
```

The normal MIDI command reuses cached neural predictions when thresholds or profiles change. `--cleanup-only` uses existing raw MIDI without decoding or neural inference; change cleanup settings first. If audio or BPM changed, regenerate raw MIDI with the normal command. `--extract-melody` enables the full-song and individual melodies (enabled by default), and `--no-melody` disables melodic extraction without changing the configured polyphony cap. `--compare` creates all four variants (it needs saved predictions when paired with `--cleanup-only`). `--force-transcription` reruns inference and replaces its cache. `--no-cache` bypasses inference and MIDI reuse and skips writing prediction arrays, but retains MIDI output manifests to protect edits. `--verbose` enables debug logging.

Project-relative output paths:

```text
midi/
  README.txt                    BPM, key and instrument list
  combined.mid                  Full arrangement
  melody.mid                    Combined instrument melodies
  <stem>.mid                    Individual chosen MIDI
  melodies/<stem>.mid           Individual extracted melody
  compare/default/<stem>.mid    A: original Basic Pitch defaults (opt-in)
  compare/polyphonic/<stem>.mid C: cleaned without a polyphony cap (opt-in)
.cache/
  raw/<stem>.mid                B: profile-decoded MIDI before cleanup
  basic-pitch/<stem>.npz         Note, onset and contour predictions
  review.json                   Detailed transcription report
  preserved/                    Backups of edited MIDI
```

The cache validates audio and model SHA-256, model version, preprocessing/window constants, relevant runtime versions and schema. Cleanup changes never invalidate predictions. Corrupt caches are regenerated. The machine-readable report provides profile, effective configuration, original/final statistics, stage counts, comparison statistics, warnings, timing and cache status. Leading silence remains in the note timestamps.

## Audio previews

FluidSynth is an optional open-source SoundFont synthesizer. MoonStem uses its offline WAV renderer and does not require a DAW or additional Python library for playback.

On Windows, download the matching Windows ZIP from the [official FluidSynth releases](https://github.com/FluidSynth/fluidsynth/releases), extract it, and add its `bin` folder to PATH. Alternatively, with Chocolatey installed, run `choco install fluidsynth` and open a new terminal. Check the installation with `fluidsynth --version`. [Installation documentation](https://github.com/FluidSynth/fluidsynth/blob/master/doc/wiki/Download.md)

On Debian/Ubuntu, install the `fluidsynth` package; on macOS, use `brew install fluidsynth`. Separately download a GM-compatible SF2 bank, such as [GeneralUser GS](https://www.schristiancollins.com/generaluser.php), and extract the `.sf2` file. No soundfont is bundled.

```sh
python moonstem.py --midi --project projects/song --render-preview --soundfont "C:/Soundfonts/GeneralUser-GS.sf2"
python moonstem.py --midi --project projects/song --preview-only --render-individual --soundfont "C:/Soundfonts/GeneralUser-GS.sf2"
python moonstem.py --midi --project projects/song --preview-only --preview-sample-rate 44100 --preview-gain 0.3
```

`--render-individual` includes the full MIDI arrangement. `--preview-only` reads the existing combined MIDI and cleaned individual tracks (legacy individual files are supported), with no transcription, cleanup or BPM analysis. The outputs are `midi/previews/arrangement.wav` and `midi/previews/individual/<stem>.wav`. Preview WAVs start at MIDI time zero and are padded to the common length of the source reference and rendered files, including instrument release tails. Audio-only stems such as untranscribed percussion remain at the original source location.

For persistent configuration, add this object to `project.json`:

```json
"preview": {
  "enabled": true,
  "individual": false,
  "soundfont": "C:/Soundfonts/GeneralUser-GS.sf2",
  "executable": null,
  "sample_rate": 48000,
  "gain": 0.2
}
```

`enabled` activates arrangement rendering after MIDI preparation, `individual` adds individual WAVs, `soundfont` selects the SF2 bank, `executable` optionally selects the FluidSynth binary, `sample_rate` sets the output rate in Hz (8,000–96,000), and `gain` controls the synthesizer's positive master gain below 10. Relative configured paths are project-relative. CLI options override the JSON values. If paths are omitted, `MOONSTEM_SOUNDFONT` and `MOONSTEM_FLUIDSYNTH` can supply defaults, with FluidSynth otherwise resolved on PATH. Missing dependencies produce a warning and preserve existing previews. Ordinary MIDI preparation still succeeds; an explicit preview-only request reports an unsuccessful render with a nonzero exit code.

## Recommended tuning

1. Start with automatic profiles and `--compare`. Listen to the default and profile raw tracks against the audio reference; compare onset accuracy and pitch ranges.
2. Tune onset/frame thresholds or frequency limits using the normal MIDI command, which reuses predictions. Keep ensemble ranges broad and avoid a one-note cap for chord stems.
3. Tune velocity/duration filters and the merge gap with `--cleanup-only`. Lower filters for quiet notes; use a shorter merge gap or disable merging if repeated articulations disappear.
4. Compare the cleaned polyphonic track and melody separately. Increase continuity or harmonic weighting only when you can hear the benefit. A smaller note count alone does not establish accuracy.
5. Export the chosen variants to your DAW at time zero with the estimated or overridden BPM. Retain the raw MIDI and check phrasing against the audio.

For a song with bass, guitar, keyboard, string ensemble, synth, vocals and backing vocals, use their matching automatic profiles. Begin the string stem with `strings-ensemble` and `--compare`; audition a separate melody before experimenting with the solo violin profile. Leave quantization, octave correction and velocity normalization disabled until listening confirms a specific issue.
