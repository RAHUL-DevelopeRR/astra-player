# Preview packages

| Platform | Launch | Verification |
|---|---|---|
| Linux x86-64 | Extract and run `./AstraPlayer/AstraPlayer` | Debian 13, Qt offscreen, fresh home directories. Decoded video, generated English captions, sought and reopened on Arrays, Recursion and Operators. No physical audio device. |
| Windows x64 | Extract to a short path such as `C:\Astra` and run `AstraPlayer.cmd` | Embedded CPython 3.12, Windows wheels, Microsoft runtime, FFmpeg and models. Embedded runtime tested offscreen on a hosted Windows runner. The end-user ZIP is assembled separately. |
| Android 8+ | Install the preview APK and use Open video, then CC | Compiled, aligned, signature verified, launcher and ABIs inspected. No device or emulator test. |

Both desktop packages include the tiny.en and YAMNet models. They use the models beside the executable for the default profile. Windows also bundles base.en. Other models require separate preparation. Linux requires compatible glibc and system graphical libraries. For a playback check use the same launcher followed by `--check-video /path/to/speech.mp4`.

The Android preview is a separate Java frontend. It uses the system picker, VideoView, MediaExtractor, MediaCodec and a bundled Vosk small US English 0.15 model. Audio is decoded sequentially from the start. Captions can lag if you seek forward before processing finishes. CC toggles visibility while the current job continues. The player keeps the cues in memory only. Supported codecs depend on the device. There is no internet or microphone permission. Desktop event labels, DSRT, and the Whisper benchmark do not apply. The local development signing key is outside the repository. A rebuild with a different key requires uninstalling the old preview.

## Build on Linux x86-64

Use a clean checkout, Python 3.12, uv, Java 21 with keytool, Bash, curl, zip, unzip, tar, gzip and xz. Accept the Android SDK terms before using its build tools. Download the dependencies and check their hashes before running them. If an upstream rolling FFmpeg archive changes, review the new version before updating its checksum.

```sh
mkdir -p build/downloads
(cd build/downloads && xargs -P 4 -n 1 curl --retry 3 -fsSLO < ../../packaging-tools/urls.txt && sha256sum -c ../../packaging-tools/SHA256SUMS)
uv venv --python 3.12
source .venv/bin/activate
uv pip install -e . PySide6==6.8.3 faster-whisper==1.2.1 pyinstaller==6.22.3
python scripts/prepare_models.py
bash packaging-tools/desktop.sh linux /absolute/path/to/speech.mp4
bash packaging-tools/desktop.sh windows
bash packaging-tools/android.sh
```

The test video should contain speech near its start. The Android script also works independently after downloading the dependencies. Output goes to dist. Set CACHE or OUT to change the input archive or output directory. Do not distribute the development signing key. Review third-party redistribution requirements and use a production signing process before public distribution.

## Windows troubleshooting build

Provision both English models before packaging with `python scripts/prepare_models.py` and `python scripts/prepare_models.py --model base.en`. Extract into a new folder. Close the older player before testing.

- Use **AstraPlayer-Safe.cmd** first if playback freezes. It requests software video decoding and uses tiny.en on CPU.
- Use **AstraPlayer-Accuracy.cmd** to load base.en on CPU. The larger model improved aggregate WER from 6.60% to 5.69% on the [17 English excerpts](../benchmarks/cc/base-en-scores.csv). Four individual clips got worse. These figures are for the Linux CPU benchmark.
- **AstraPlayer.cmd** uses tiny.en on CPU by default and allows hardware video decoding.
- Run `AstraPlayer.cmd --profile-video "C:\path\to\video.mp4"` in a command prompt to measure the process tree on a local speech sample. Use a video at least 30 seconds long with English speech in the first few seconds. The test seeks through the video and reports sampled working sets in MiB. Shared pages can be counted more than once. The profile uses an isolated config and caption cache.
- Logs are under `%USERPROFILE%\.astra_player\logs`. The launcher enables fault logging in native-crash.log. A GPU driver failure or forced termination may leave no trace. Remove private paths before sharing diagnostics.
- The new cache key includes track, settings, path, size, modification time and three sampled blocks. Older caption journals remain on disk and are ignored. This fast fingerprint cannot detect every edit that preserves metadata and all sampled bytes.
- Reproduce the track regression with `python benchmarks/cc/prepare.py work arrays operators` followed by `python scripts/check_tracks.py work/clips`. The harness checks two audio tracks and switching back to the original cache.

### Measurement notes

[Original source run](https://github.com/RAHUL-DevelopeRR/astra-player/actions/runs/50474363167) and [embedded Windows run](https://github.com/RAHUL-DevelopeRR/astra-player/actions/runs/50474704981) on the CS50 Arrays excerpt with 30 seeks. These are per-phase peaks of summed process working sets sampled approximately every 100 ms. The runners, packaging and FFmpeg installations can differ. This short offscreen test does not measure long movies, physical GPU or audio driver behavior.

| Windows configuration | Playback MiB | Captions MiB | Seeking MiB |
|---|---:|---:|---:|
| Original source | 101.9 | 360.2 | 360.5 |
| Portable default | 100.2 | 375.4 | 375.4 |
| Portable Accuracy | 99.7 | 443.3 | 446.3 |
| Portable Safe | 95.7 | 373.4 | 365.3 |
