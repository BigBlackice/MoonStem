# Visualizer templates

Moonlight, Amethyst, Ice Blue and Silver are bundled presets for MoonStem's circular spectrum renderer.

```sh
python moonstem.py -m video -i master.wav --art cover.png --visualizer "Ice Blue" -o song.mp4
python moonstem.py -m gui --studio
```

The studio can save a custom JSON preset. Supply its path after `--visualizer` to render with those settings. The default resolution is 1920×1080 at 60 FPS, with the entire cover image visible.
