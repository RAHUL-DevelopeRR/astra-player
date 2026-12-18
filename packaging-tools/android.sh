#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
src=$PWD/android
cache=$(realpath "${CACHE:-build/downloads}")
mkdir -p build "${OUT:-dist}"
out=$(realpath "${OUT:-dist}")/AstraPlayer-Android-preview.apk
work=$(mktemp -d "$PWD/build/mobile.XXXXXX")
cd "$work"
unzip -q "$cache/build-tools_r35_linux.zip"
unzip -q "$cache/platform-35_r02.zip" '*/android.jar'
sdk=$PWD/android-35/android.jar
tools=$PWD/android-15
unzip -q "$cache/vosk-android-0.3.47.aar" classes.jar 'jni/*'
mv classes.jar vosk.jar
unzip -q "$cache/jna-5.13.0.aar" classes.jar 'jni/*'
mv classes.jar jna.jar
mkdir lib assets classes
mv jni/{arm64-v8a,x86_64,armeabi-v7a} lib/
unzip -q "$cache/vosk-model-small-en-us-0.15.zip"
mv vosk-model-small-en-us-0.15 assets/model
java -jar "$cache/ecj-3.38.0.jar" -8 -proc:none -encoding UTF-8 -cp "vosk.jar:jna.jar:$sdk" -d classes "$src"/*.java
"$tools/d8" --min-api 26 --lib "$sdk" --output . vosk.jar jna.jar classes/dev/astra/offlineplayer/*.class
"$tools/aapt" package -f -M "$src/AndroidManifest.xml" -I "$sdk" -A assets -F base.apk
zip -qr base.apk classes.dex lib
"$tools/zipalign" -f 4 base.apk aligned.apk
key=$HOME/.android/astra-preview.jks
mkdir -p "$HOME/.android"
if [[ ! -e $key ]]; then
    keytool -genkeypair -alias preview -keyalg RSA -keysize 3072 -validity 3650 -keystore "$key" -storepass android -keypass android -dname "CN=Astra Local Preview"
fi
"$tools/apksigner" sign --ks "$key" --ks-pass pass:android --out "$out" aligned.apk
"$tools/apksigner" verify --verbose "$out"
"$tools/aapt" dump badging "$out"
