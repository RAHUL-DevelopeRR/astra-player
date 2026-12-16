"""Astra Player - Setup Configuration"""

from setuptools import setup, find_packages

setup(
    name="astra-player",
    version="1.0.0",
    description="AI-powered offline media player with real-time transcription and event detection",
    author="Rahul",
    python_requires=">=3.11",
    packages=["astra_player", *["astra_player." + p for p in find_packages()]],
    package_dir={"astra_player": "."},
    install_requires=open("requirements.txt").read().splitlines(),
    extras_require={"translation": ["argostranslate>=1.9.0"]},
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
