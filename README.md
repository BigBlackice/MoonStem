# Moonstem

Local Suno stems → MIDI → DAW → YouTube video.

## Install

Python 3.11+, FFmpeg on PATH, and Tcl/Tk for the GUI.

```sh
pip install -r requirements.txt
```

## Modes

```sh
python moonstem.py -m gui
python moonstem.py -m midi -i stems.zip --mix mix.wav --art cover.png --project projects/song
python moonstem.py -m video -i master.wav --art cover.png -o song.mp4
python moonstem.py -m video -i master.wav --art cover.png -o song.mp4 --visualizer Moonlight
```

- **`gui`** opens the desktop app. Use `--studio --project projects/song` for the visualizer editor.
- **`midi`** imports WAV, ZIP or a stem folder, estimates BPM/key and prepares individual and combined MIDI in `daw/`. `--mix` and `--art` are optional. Without a mix, one stem is used for analysis. Omit `--input` to prepare an existing `--project`; `--import-only` and `--analyze-only` select individual stages.
- **`video`** renders an MP4 with FFmpeg using optional cover art. Supply `--visualizer` to enable the project preset (Moonlight for standalone audio), or choose `Moonlight`, `Amethyst`, `"Ice Blue"`, `Silver` or a custom JSON path. `--preview-seconds 10` makes a test clip; `--still --at 15` saves a PNG.

## DAW workflow

1. Import a song using MIDI mode, then open its `daw/README.md` for the track list and estimated BPM.
2. Import all tracks at time zero in Waveform Free or FL Studio. Check the transcriptions, replace instruments, arrange and mix.
3. Export `master.wav` into the project folder. Use `python moonstem.py -m video --project projects/song --visualizer` to make `video/master.mp4` (1080p60 H.264/AAC).

Source audio is preserved. Percussion stays as WAV by default. Edit `project.json` for BPM and stem settings. Completed project stages are cached, and regenerated MIDI preserves edited copies in `daw/preserved/`. Multiple project paths can follow `--project` for batch processing. Cancelled jobs can be resumed.

For standalone video renders, specify `-o` explicitly to replace an existing output.

Run `python moonstem.py --help` for all options and `python -m unittest discover -s tests -v` to test the pipeline.

## Release builds

Publishing a GitHub Release builds and tests three downloads.

- **Windows installer:** `moonstem-windows-x64-setup.exe` requests admin access, installs into Program Files, adds `moonstem` to the system PATH, and creates a Start menu shortcut. Open a new terminal and run `moonstem -m gui`.
- **Windows portable:** Extract `moonstem-windows-x64-portable.zip` and run `moonstem.exe -m gui` from its folder. No installation or PATH changes are needed.
- **Linux:** `moonstem-linux-x64.AppImage` runs directly after making it executable.

```sh
chmod +x moonstem-linux-x64.AppImage
./moonstem-linux-x64.AppImage -m gui
```

All builds accept the same `-m` flags and require FFmpeg on PATH. Compiled apps default to `~/Moonstem/projects`. If FUSE is unavailable, run the AppImage with `--appimage-extract-and-run`. Use **Build release executables** in GitHub Actions to test a build without publishing a release.

Bundled templates, icons and models live in `assets/`. The Windows installer copies that folder into the installation directory; the AppImage includes it internally. Save custom presets inside your project folder or specify a JSON path with `--visualizer`.

Basic Pitch's ONNX inference is bundled under its Apache 2.0 license in `vendor/basic_pitch`, with the model in `assets/models/basic_pitch`. Optional free instruments include [sfizz](https://sfz.tools/sfizz/) (BSD-2-Clause) and [VSCO 2 CE](https://versilian-studios.com/vsco-community/) (CC0).
