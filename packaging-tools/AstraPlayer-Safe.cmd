@echo off
setlocal
set "QT_FFMPEG_DECODING_HW_DEVICE_TYPES=,"
set "ASTRA_WHISPER_MODEL=tiny.en"
set "ASTRA_WHISPER_DEVICE=cpu"
call "%~dp0AstraPlayer.cmd" %*
