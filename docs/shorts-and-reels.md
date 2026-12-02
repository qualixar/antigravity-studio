# Shorts and Reels

`studio_render_short_reel` / `agstudio render-reel` turns an avatar clip into a vertical Short or Reel.

```bash
agstudio render-reel <project> --avatar avatar.mp4 [--top motion.mp4|still.png] [--captions reel.srt] \
  [--music theme.wav] [--output exports/reel_9x16.mp4] [--tail 3.5] [--lufs -13]
```

All paths are relative to the project folder.

## Layout

```text
┌──────────────────────┐  1080 x 1920, 60 fps
│  top: motion graphic │  1080 x 960  (video loops to length, or a still image)
│  ── caption plate ── │  sits just above the seam, inside the safe zone
├──────────────────────┤
│  bottom: avatar      │  1080 x 960  (cropped to fill)
└──────────────────────┘
```

Without `--top`, the avatar fills the frame and captions sit in the lower-middle safe area.

## Rules the engine enforces

| Rule | How |
|---|---|
| The avatar's voice is never muted or replaced | The avatar audio is mapped at unity gain; a clip with no audio stream is refused |
| The voice is never time-stretched | No tempo or resampling-speed filter is allowed on the voice chain; output duration must equal voice duration plus tail |
| Captions stay readable on every platform | Plates are placed inside x 60 to 920 and y 240 to 1440 of the 1080×1920 frame, clear of the top bar, the right-hand action rail and the bottom caption/CTA stack; any plate outside fails the render |
| Hindi renders correctly | Complex scripts are shaped (matras and conjuncts) through Pillow's raqm layout, in a helper process if needed; if no shaper exists the render refuses with an install hint |
| Music never fights the voice | Music is sidechain-ducked under the voice, then the whole mix is normalised in two passes to -13 LUFS, -1 dBTP |
| The picture never ends on the last word | A visual tail (default 3.5 s) holds the avatar frame while the top half and music continue |

The output gets a derived SHA-256 receipt in `receipts/derived/`, which `export-desktop` checks before packaging.

## Captions

Provide a standard `.srt`. Each cue is rendered as a white bold plate (up to three lines) on a dark rounded
background. Captions are images overlaid by FFmpeg, so they work on builds without `libass` or `freetype`.
