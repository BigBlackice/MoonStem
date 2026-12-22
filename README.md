# MoonStem

Local audio stems → MIDI → DAW → MP4 video.

## Install

Python 3.11+, FFmpeg on PATH, and Tcl/Tk for the GUI.

```sh
pip install -r requirements.txt
```

## Launch

```sh
python moonstem.py
python moonstem.py -m -i stems.zip
python moonstem.py -v -i master.wav --art cover.png
python moonstem.py --video -i master.wav --art cover.png -o song.mp4 --visualizer Moonlight
```

- Launch without arguments to open the desktop app. Drag a ZIP onto the stem field or browse for a ZIP or folder. Choose a parent folder or let MoonStem generate a unique project folder under `~/MoonStem/projects`. Prepare MIDI imports, analyzes and transcribes in one step. Select an existing project folder to resume it. The Visualizer tab accepts finished audio and cover artwork independently.
- **`-m` / `--midi`** prepares individual, combined and melody MIDI in the current working directory. Supply `--project PATH` to retain MIDI in `PATH/midi/` and the raw transcription cache in `PATH/.cache/`. `--mix` is optional; MoonStem combines the stems temporarily for analysis when needed. `--import-only` requires `--project`; `--analyze-only` estimates BPM/key.
- **`-v` / `--video`** renders an MP4 in the current working directory using optional cover art. Supply `--visualizer` to enable the default visualizer or specify a template name or JSON path. `--preview-seconds 10` makes a test clip; `--still --at 15` saves a PNG. Use `--project PATH` for project-based rendering or `-o` to choose another output file.

## DAW workflow

1. Choose stems and a project folder, and click Prepare MIDI. Open `midi/README.txt` in your project for the track list and estimated BPM.
2. Import all tracks at time zero in your DAW. Check the transcriptions, replace instruments, arrange and mix.
3. Export your finished audio from the DAW, then choose it and the cover artwork in the Visualizer tab. Pick a template and export MP4.

The project name defaults to the source name with a numeric suffix if needed. You can edit the destination before preparing MIDI. Existing files are preserved.

Projects reference the original stem folder or ZIP. Keep the source in place; ZIP members are extracted temporarily for processing. Extract the archive yourself to import its audio into a DAW. Edit `project.json` for BPM and stem settings. Completed project stages are cached, and regenerated MIDI preserves edited copies in `.cache/preserved/`. Multiple project paths can follow `--project` for batch processing. Cancelled jobs can be resumed.

## MIDI profiles and cleanup

MoonStem automatically chooses an instrument profile and General MIDI program from `assets/profiles/`. Individual tracks and `combined.mid` are saved in `midi/`. Melody extraction is enabled by default, producing `melody.mid` and `melodies/<stem>.mid`. Use the GUI checkboxes or `--no-cleanup` and `--no-melody` to skip either stage. Raw MIDI, predictions and detailed reports live in `.cache/`.

```sh
python moonstem.py --midi --project projects/song --compare
python moonstem.py --midi --project projects/song --profile strings-ensemble
python moonstem.py --midi --project projects/song --cleanup-only --extract-melody
```

See [instrument profiles](assets/profiles/README.md) for all settings, overrides, regeneration commands and tuning guidance.

## Audio previews

Install FluidSynth and choose a GM SF2 soundfont to render synchronized WAV previews of the reconstructed arrangement. Preview rendering is optional.

```sh
python moonstem.py --midi --project projects/song --render-preview --soundfont soundfonts/GM.sf2
python moonstem.py --midi --project projects/song --preview-only --render-individual --soundfont soundfonts/GM.sf2
```

Outputs are saved in `midi/previews/` at 48 kHz by default. See the [preview and installation guide](assets/profiles/README.md#audio-previews).

Standalone exports refuse existing output filenames; choose another working directory or use `-o` for video.

Run `python moonstem.py --help` for all options and `python -m unittest discover -s tests -v` to test the pipeline.

## Release builds

Publishing a GitHub Release builds and tests three downloads.

- **Windows installer:** `moonstem-windows-x64-setup.exe` requests admin access, installs into Program Files, adds `moonstem` to the system PATH, and creates a Start menu shortcut. Open a new terminal and run `moonstem`.
- **Windows portable:** Extract `moonstem-windows-x64-portable.zip` and run `moonstem.exe` from its folder. No installation or PATH changes are needed.
- **Linux:** `moonstem-linux-x64.AppImage` runs directly after making it executable.

```sh
chmod +x moonstem-linux-x64.AppImage
./moonstem-linux-x64.AppImage
```

All builds accept `-m`/`--midi` and `-v`/`--video` and require FFmpeg on PATH. Python, Windows and Linux GUI launches default to `~/MoonStem/projects`. If FUSE is unavailable, run the AppImage with `--appimage-extract-and-run`. Use **Build release executables** in GitHub Actions to test a build without publishing a release.

Bundled templates, icons and models live in `assets/`. The Windows installer copies that folder into the installation directory; the AppImage includes it internally. Save custom presets inside your project folder or specify a JSON path with `--visualizer`.

Basic Pitch's ONNX inference is bundled under its Apache 2.0 license in `vendor/basic_pitch`, with the model in `assets/models/basic_pitch`.
