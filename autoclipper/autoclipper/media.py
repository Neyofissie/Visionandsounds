"""Small ffmpeg/ffprobe helpers."""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np


def require(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise SystemExit(f"'{binary}' was not found on PATH. Install ffmpeg first (https://ffmpeg.org).")
    return path


@dataclass
class VideoInfo:
    width: int
    height: int
    duration: float
    fps: float
    has_audio: bool


def probe(path: str | Path) -> VideoInfo:
    require("ffprobe")
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    data = json.loads(out)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    has_audio = any(s["codec_type"] == "audio" for s in data["streams"])
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = abs(int(sd["rotation"]))
    if rot in (90, 270):
        w, h = h, w
    return VideoInfo(w, h, float(data["format"]["duration"]), fps or 30.0, has_audio)


def audio_rms(path: str | Path, hop: float = 0.5, sr: int = 16000) -> np.ndarray:
    """Loudness (RMS, dBFS) per `hop` seconds of the whole file's audio."""
    require("ffmpeg")
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        check=True, capture_output=True,
    ).stdout
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    n = int(sr * hop)
    if len(pcm) < n:
        return np.array([-90.0])
    frames = pcm[: len(pcm) // n * n].reshape(-1, n)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-9)


def run_ffmpeg(args: list[str], cwd: str | Path | None = None) -> None:
    require("ffmpeg")
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-y", *args], cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-25:])
        raise RuntimeError(f"ffmpeg failed:\n{tail}")
