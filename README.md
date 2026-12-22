# MoonStem

Audio separation, stem-to-MIDI transcription, and MP4 export with artwork and a visualizer.

<br>![MoonStem UI demonstration](assets/moonstem.gif)

## Install

- **Windows** — run the installer (adds MoonStem to PATH) or extract the portable ZIP and run `moonstem.exe`.
- **Linux** — make the AppImage executable and launch it. If FUSE is unavailable, use `--appimage-extract-and-run`.
- **Python** — Python 3.11+ with Tcl/Tk.

Tested on Windows with Python 3.14.8. Linux functionality has not been tested.

```sh
pip install -r requirements.txt
python moonstem.py
```

FFmpeg must be on PATH for video export. Compiled apps open the GUI when launched without arguments.

## Workflow

1. If starting with a finished WAV or MP3, drop it into **Stem preparation** and click **Prepare stems**. SCNet separates drums, bass, vocals and other instruments locally. The default checkbox sends the resulting folder to MIDI preparation.
2. Drop a stem ZIP or browse for a folder. Click **Prepare MIDI** to estimate BPM/key, transcribe and assign General MIDI instruments.
3. Import `midi/combined.mid` or individual tracks into your DAW. Melody files are in `midi/melody.mid` and `midi/melodies/`. See `midi/README.txt` for BPM, key and instruments.
4. Export your finished audio, open the **Visualizer** tab, choose audio and artwork, select a template and export MP4.

Projects are auto-named under `~/MoonStem/projects`, and separated WAVs under `~/MoonStem/stems`. Browse for a different parent or an existing MIDI project. Keep the original ZIP or folder in place. Raw MIDI and predictions are cached in `.cache/`.

Cleanup and melody extraction are enabled by default. Use the checkboxes to skip either stage.

## CLI

```sh
python moonstem.py --stems -i mix.mp3
python moonstem.py -m -i stems.zip
python moonstem.py -v -i master.wav --art cover.png --visualizer Moonlight
```

- `-m` / `--midi` prepares MIDI.
- `--stems` separates WAV/MP3 into a new folder. Use `-o` for a custom destination.
- `-v` / `--video` exports MP4 with optional `--visualizer`. Use `-o` to specify the output path.
- Standalone exports go into the current directory. Use `--project PATH` for project-based processing.
- `--no-cleanup` and `--no-melody` skip optional processing.
- `--help` lists all options.

See the [instrument profiles and FluidSynth previews](assets/profiles/README.md) and [visualizer templates](assets/templates/README.md) for advanced usage.

## Releases

GitHub Releases build Windows installer, portable ZIP and Linux AppImage packages, with a GUI launch smoke check per platform.

## License

MoonStem is licensed under the [MIT License](LICENSE), including all previously published versions. Third-party components retain their respective licenses.

Basic Pitch's ONNX inference is bundled under Apache 2.0 in `vendor/basic_pitch`. SCNet's bundled ONNX model is MIT licensed, with [attribution](assets/models/scnet/NOTICE.txt).
