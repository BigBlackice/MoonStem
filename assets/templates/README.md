# Visualizer templates

Moonlight, Amethyst, Ice Blue and Silver are bundled presets for MoonStem's circular spectrum renderer.

```sh
python moonstem.py --video -i master.wav --art cover.png --visualizer "Ice Blue" -o song.mp4
```

Launch MoonStem and open the Visualizer tab. Choose a bundled template from the Template dropdown. Selecting it again restores its original settings. The studio can save a custom JSON preset. Supply its path after `--visualizer` to render with those settings. The default resolution is 1920×1080 at 60 FPS, with the entire cover image visible.
