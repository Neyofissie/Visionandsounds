"""Fetch a source video: a local file, or a URL via yt-dlp."""
from __future__ import annotations

import os
from pathlib import Path


def is_url(source: str) -> bool:
    return source.startswith(("http://", "https://"))


def fetch(source: str, workdir: Path) -> Path:
    if not is_url(source):
        p = Path(source).expanduser().resolve()
        if not p.exists():
            raise SystemExit(f"Input file not found: {p}")
        return p

    try:
        import yt_dlp
    except ImportError as e:  # pragma: no cover
        raise SystemExit("yt-dlp is required for URLs: pip install yt-dlp") from e

    workdir.mkdir(parents=True, exist_ok=True)
    opts = {
        "outtmpl": str(workdir / "source.%(ext)s"),
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
        "merge_output_format": "mp4",
        "quiet": True,
        "noprogress": True,
    }
    cookies = os.environ.get("YTDLP_COOKIES")
    if cookies and Path(cookies).exists():
        opts["cookiefile"] = cookies
    with yt_dlp.YoutubeDL(opts) as ydl:
        try:
            info = ydl.extract_info(source, download=True)
        except yt_dlp.utils.DownloadError as e:
            msg = str(e)
            if "confirm you" in msg and "bot" in msg:
                raise RuntimeError("YouTube blocked the download from this server. Upload the video file "
                                   "instead, or add a cookies.txt in Settings.") from e
            raise RuntimeError(msg.replace("ERROR: ", "")) from e
        path = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    if not path.exists():
        matches = sorted(workdir.glob("source.*"))
        if not matches:
            raise SystemExit("Download finished but no file was found.")
        path = matches[0]
    return path
