#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
cache=$(realpath "${CACHE:-build/downloads}")
out=$(realpath "${OUT:-dist}")
mkdir -p "$out" build/portable
uv build --wheel
wheel=dist/astra_player-1.0.0-py3-none-any.whl
models() {
    mkdir -p "$1/models"
    cp -r "$HOME"/.astra_player/cache/models/{tiny.en,labels.csv,yamnet.tflite} "$1/models/"
    cp packaging-tools/NOTICE.txt "$1/"
}
case "$1" in
linux)
    unzip -oq "$wheel" -d build/portable
    pyinstaller -y packaging-tools/AstraPlayer.spec
    app=dist/AstraPlayer
    models "$app"
    mkdir -p "$app/tools"
    tar -xf "$cache/ffmpeg-release-amd64-static.tar.xz" --strip-components=1 -C "$app/tools" --wildcards '*/ffmpeg' '*/ffprobe' '*/GPLv3.txt'
    HOME=$(mktemp -d) timeout -k 5 180 "$app/AstraPlayer" --check-video "$2"
    tar -C dist -cf - AstraPlayer | gzip -1 > "$out/AstraPlayer-Linux-x64.tar.gz"
    ;;
windows)
    app=${WINDOWS_DIR:-build/win}
    uv pip install --target "$app/Lib/site-packages" --python-platform windows --python-version 3.12 --only-binary :all: "$wheel" PySide6==6.8.3 faster-whisper==1.2.1 psutil
    unzip -oq "$cache/python-3.12.10-embed-amd64.zip" -d "$app"
    uv pip install --target build/msvc --python-platform windows --python-version 3.12 --only-binary :all: msvc-runtime==14.51.36231
    cp build/msvc/Scripts/*.dll "$app/"
    printf 'python312.zip\r\n.\r\nLib\\site-packages\r\nimport site\r\n' > "$app/python312._pth"
    cp scripts/{portable,check_video,profile_player}.py "$app/"
    cp packaging-tools/*.cmd "$app/"
    unzip -joq "$cache/ffmpeg-release-essentials.zip" '*/bin/ffmpeg.exe' '*/bin/ffprobe.exe' '*/LICENSE' -d "$app/tools"
    models "$app"
    cp -r "$HOME/.astra_player/cache/models/base.en" "$app/models/"
    (cd "$app" && zip -q -1 -r "$out/AstraPlayer-Windows-x64.zip" .)
    ;;
*) exit 2 ;;
esac
