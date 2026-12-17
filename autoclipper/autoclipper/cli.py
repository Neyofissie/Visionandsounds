"""Command line: `python -m autoclipper run|upload|web ...`."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from .pipeline import JobOptions, run


def cmd_run(a: argparse.Namespace) -> int:
    t0 = time.time()
    opts = JobOptions(
        source=a.source, count=a.count, min_len=a.min_len, max_len=a.max_len, transcript=a.transcript,
        whisper_model=a.whisper_model, language=a.language, device=a.device, ai=a.ai, no_ai=a.no_ai,
        context=a.context, layout=a.layout, style=a.style, font=a.font, fonts_dir=a.fonts_dir,
        uppercase=not a.no_uppercase, hook=not a.no_hook, jumpcuts=not a.no_jumpcuts,
        max_gap=a.max_gap, tags=a.tags or "", crf=a.crf, preset=a.preset,
    )
    out = Path(a.out).resolve()
    try:
        run(opts, out)
    except RuntimeError as e:
        print(f"Error: {e}")
        return 1
    print(f"Finished in {time.time() - t0:.0f}s -> {out}")
    if a.upload:
        return cmd_upload(argparse.Namespace(folder=str(out), **{k: getattr(a, k) for k in
                          ("client_secret", "token", "privacy", "schedule", "interval", "dry_run")}))
    return 0


def cmd_web(a: argparse.Namespace) -> int:
    from .web import serve
    serve(a.host, a.port, Path(a.data))
    return 0


def cmd_upload(a: argparse.Namespace) -> int:
    from .upload import upload_folder
    folder = Path(a.folder)
    if not a.dry_run and not Path(a.client_secret).exists():
        print(f"Missing {a.client_secret}. See README: 'YouTube upload setup'.")
        return 1
    print(f"Uploading clips from {folder}")
    upload_folder(folder, Path(a.client_secret), Path(a.token), a.privacy, a.schedule, a.interval,
                  dry_run=a.dry_run)
    return 0


def _upload_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--client-secret", default="client_secret.json", help="Google OAuth client file")
    p.add_argument("--token", default="token.json", help="where the YouTube login token is saved")
    p.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"])
    p.add_argument("--schedule", help="first publish time, ISO format, e.g. 2027-01-05T17:00:00+00:00")
    p.add_argument("--interval", type=float, default=24.0, help="hours between scheduled clips")
    p.add_argument("--dry-run", action="store_true", help="show what would be uploaded")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="autoclipper", description="Auto-clip long videos into viral Shorts.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="clip, edit and caption a video")
    r.add_argument("source", help="video file or URL (YouTube, etc.)")
    r.add_argument("-o", "--out", default="output", help="output folder")
    r.add_argument("-n", "--count", type=int, default=5, help="number of clips")
    r.add_argument("--min-len", type=float, default=20)
    r.add_argument("--max-len", type=float, default=59, help="keep under 60s for Shorts")
    r.add_argument("--transcript", help="use an existing transcript JSON instead of Whisper")
    r.add_argument("--whisper-model", default="small", help="tiny|base|small|medium|large-v3")
    r.add_argument("--language", help="force language code, e.g. en")
    r.add_argument("--device", default="auto", help="auto|cpu|cuda")
    r.add_argument("--ai", action="store_true", help="use Claude to pick clips and write titles")
    r.add_argument("--no-ai", action="store_true", help="never use Claude, even if a key is set")
    r.add_argument("--context", default="", help="one line about the video/channel to guide the AI")
    r.add_argument("--layout", default="auto", choices=["auto", "crop", "blur", "fit"])
    r.add_argument("--style", default="bold", choices=["bold", "green", "red", "minimal"])
    r.add_argument("--font", default="DejaVu Sans", help="caption font family (e.g. Montserrat)")
    r.add_argument("--fonts-dir", help="folder with extra .ttf/.otf fonts")
    r.add_argument("--no-uppercase", action="store_true")
    r.add_argument("--no-hook", action="store_true", help="no title banner in the first 3 seconds")
    r.add_argument("--no-jumpcuts", action="store_true", help="keep pauses")
    r.add_argument("--max-gap", type=float, default=0.45, help="cut silences longer than this (s)")
    r.add_argument("--tags", help="extra hashtags, comma separated")
    r.add_argument("--crf", type=int, default=20)
    r.add_argument("--preset", default="medium")
    r.add_argument("--upload", action="store_true", help="upload to YouTube when done")
    _upload_args(r)
    r.set_defaults(func=cmd_run)

    u = sub.add_parser("upload", help="upload a finished output folder to YouTube")
    u.add_argument("folder")
    _upload_args(u)
    u.set_defaults(func=cmd_upload)

    w = sub.add_parser("web", help="start the web app")
    w.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    w.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    w.add_argument("--data", default=os.environ.get("DATA_DIR", "projects"), help="folder where projects are stored")
    w.set_defaults(func=cmd_web)

    a = ap.parse_args(argv)
    return a.func(a)
