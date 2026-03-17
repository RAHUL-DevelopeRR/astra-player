"""Astra Player - Setup Configuration"""

from setuptools import setup, find_packages

setup(
    name="astra-player",
    version="1.0.0",
    description="AI-powered offline media player with real-time transcription and event detection",
    author="Rahul",
    python_requires=">=3.11",
    packages=find_packages(),
    install_requires=[
        "PySide6>=6.6.0",
        "numpy>=1.24.0",
        "soundfile>=0.12.0",
        "librosa>=0.10.0",
        "faster-whisper>=1.0.0",
        "tensorflow>=2.14.0",
        "tensorflow-hub>=0.15.0",
        "argostranslate>=1.9.0",
        "ffmpeg-python>=0.2.0",
    ],
    entry_points={
        "console_scripts": [
            "astra-player=astra_player.main:main",
        ],
    },
    classifiers=[
        "Development Status :: 4 - Beta",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3.11",
        "Topic :: Multimedia :: Video",
    ],
)
