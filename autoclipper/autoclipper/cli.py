"""Command line: `python -m autoclipper run <video-or-url>` and `python -m autoclipper upload <folder>`."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path

from . import media, scoring, transcribe
from .download import fetch
from .render import RenderOptions, render_clip


def _slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:n].strip("-") or "clip"


def _heuristic_metadata(clip: scoring.Clip, extra_tags: list[str]) -> None:
    first = re.split(r"(?<=[.!?])\s+", clip.text.strip())[0]
    words = first.split()
    title = " ".join(words[:9]).rstrip(",.;:") + ("..." if len(words) > 9 else "")
    clip.title = clip.title or title[:1].upper() + title[1:]
    kws = scoring.keywords(clip.text, 4)
    clip.hashtags = clip.hashtags or [*kws, *extra_tags, "shorts"]
    clip.description = clip.description or clip.text[:200].rsplit(" ", 1)[0] + "..."


def cmd_run(a: argparse.Namespace) -> int:
    media.require("ffmpeg")
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    print(f"[1/5] Getting video: {a.source}")
    src = fetch(a.source, out / "_source")
    info = media.probe(src)
    print(f"      {info.width}x{info.height}, {info.duration:.0f}s")

    print("[2/5] Transcribing")
    if a.transcript:
        tr = transcribe.load(Path(a.transcript))
    else:
        tr = transcribe.transcribe(src, out / "transcript.json", a.whisper_model, a.language, a.device)
    words = transcribe.all_words(tr)
    sents = transcribe.sentences(tr)
    print(f"      {len(words)} words, {len(sents)} sentences")
    if not sents:
        print("No speech found; nothing to clip.")
        return 1

    print("[3/5] Finding viral moments")
    use_ai = not a.no_ai and (a.ai or os.environ.get("ANTHROPIC_API_KEY"))
    clips: list[scoring.Clip] = []
    if use_ai:
        try:
            from .ai import pick_with_claude
            clips = pick_with_claude(sents, a.count, a.min_len, a.max_len, a.context)
            print(f"      Claude picked {len(clips)} clips")
        except RuntimeError as e:
            print(f"      AI picking failed ({e}); using built-in scoring")
    if not clips:
        rms = media.audio_rms(src, hop=0.5) if info.has_audio else __import__("numpy").zeros(1)
        clips = scoring.find_clips(sents, rms, 0.5, a.count, a.min_len, a.max_len)
        print(f"      built-in scoring picked {len(clips)} clips")
    clips = [scoring.snap_to_words(c, words) for c in clips]
    extra = [t.strip().lstrip("#") for t in a.tags.split(",") if t.strip()] if a.tags else []
    for c in clips:
        _heuristic_metadata(c, extra)

    print("[4/5] Editing clips")
    opts = RenderOptions(layout=a.layout, jumpcuts=not a.no_jumpcuts, max_gap=a.max_gap,
                         caption_style=a.style, font=a.font, fonts_dir=a.fonts_dir,
                         uppercase=not a.no_uppercase, hook_title=not a.no_hook, crf=a.crf,
                         preset=a.preset)
    manifest = {"source": a.source, "language": tr.get("language", "en"), "clips": []}
    for i, c in enumerate(clips, 1):
        name = f"clip_{i:02d}_{_slug(c.title)}.mp4"
        print(f"  [{i}/{len(clips)}] {c.start:7.1f}-{c.end:7.1f}s  score={c.score}  {c.title}")
        stats = render_clip(src, info, words, c.start, c.end, c.title, out / name, opts)
        print(f"        -> {name}  ({stats['duration']}s, layout={stats['layout']}, {stats['cuts']} jump cuts)")
        manifest["clips"].append({
            "file": name, "start": round(c.start, 2), "end": round(c.end, 2), "score": c.score,
            "title": c.title, "description": c.description, "hashtags": c.hashtags,
            "reason": c.reason, "transcript": c.text, "render": stats,
            **({"breakdown": c.breakdown} if c.breakdown else {}),
        })

    (out / "clips.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    print(f"[5/5] Done in {time.time() - t0:.0f}s -> {out}")
    if a.upload:
        return cmd_upload(argparse.Namespace(folder=str(out), **{k: getattr(a, k) for k in
                          ("client_secret", "token", "privacy", "schedule", "interval", "dry_run")}))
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

    a = ap.parse_args(argv)
    return a.func(a)
