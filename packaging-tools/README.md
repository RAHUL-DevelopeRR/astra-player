# Preview packages

| Platform | Launch | Verification |
|---|---|---|
| Linux x86-64 | Extract and run `./AstraPlayer/AstraPlayer` | Debian 13, Qt offscreen, fresh home directories. Decoded video, generated English captions, sought and reopened on Arrays, Recursion and Operators. No physical audio device. |
| Windows x64 | Extract to a short path such as `C:\Astra` and run `AstraPlayer.cmd` | Embedded CPython 3.12, Windows wheels, Microsoft runtime, FFmpeg and models. Archive integrity and selected PE dependencies checked on Linux. No Windows execution test. |
| Android 8+ | Install the preview APK and use Open video, then CC | Compiled, aligned, signature verified, launcher and ABIs inspected. No device or emulator test. |

Both desktop packages include the tiny.en and YAMNet models. They use the models beside the executable for the default profile. Alternate model profiles require separate preparation. Linux requires compatible glibc and system graphical libraries. For a playback check use the same launcher followed by `--check-video /path/to/speech.mp4`.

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
