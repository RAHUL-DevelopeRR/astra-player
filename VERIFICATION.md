# Implementation and playback verification

## Architecture review

The starting point was Astra commit `33bdf03`. The most relevant reference was LuminaPlayer in musical-octo-lamp. Its JavaFX/VLC design uses chunk scheduling, a low-latency single-beam INSTANT profile, voice activity detection, persistent captions and mapped sound events. Astra keeps Qt playback, moves probing and inference off the UI thread and uses media time to select subtitles. The current chunk takes priority on seek. Saved DSRT data tracks completed chunks separately from speech so silent portions can be reused. The comparison also included Nova and Offline-Subtitles. The latter provided the earlier sample video.

The implementation was reconstructed from the recorded edits after the original cloud workspace was lost. The recovered branch has new commits. Earlier measurements below are historical observations only.

## Current checks

Run after provisioning the models in the [setup guide](README.md).

```sh
python -m pip install pytest
QT_QPA_PLATFORM=offscreen pytest -q
HF_HUB_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 python scripts/check_video.py /tmp/bench/clips/arrays.mp4
```

Use [benchmark preparation](benchmarks/cc/README.md) for the arrays clip or substitute a local video containing speech. The probe uses an isolated configuration and caption cache, waits for a decoded frame, clicks CC, pauses, seeks near the end and back to a speech cue, checks the overlay, disables CC and reopens the file.

- 10 tests passed. The offline wheel build succeeded.
- CS50 Arrays took 2.618 s from CC activation to completion of chunk zero and 0.281 s on reopening. The longest observed interval on a 16 ms Qt timer was 53 ms. These are single observations.
- All 17 excerpts decoded in the Qt player. The harness exercised toggling and seeking. Visual inspection covered one captured moment per video. The sizing check passed at widths of 640, 840 and 1110 pixels for 286 speech cues, totaling 858 checks. Wrapped captions use the height required at the available width.
- The cloud run used Qt offscreen and CPU decoding. There was no audio output device. Speaker output, perceptual lip sync, hardware acceleration, translation and non-English quality remain unverified.

## Earlier sample

On the 206.74 s Offline-Subtitles sample, an eight-second window produced the first speech cue at 9.46–14.36 s against 9.40–14.40 s in the reference. A five-second window produced “Paying” for “High in”. This comparison informed the eight-second default. Batch generation took 37.5 s for 26 chunks and 42 cues. First-chunk times were 2.782 s cold and 0.801 s on replay, reaching 16.7 s under concurrent batch load. These figures describe the previous workspace.
