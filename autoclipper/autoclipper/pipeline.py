"""The clipping pipeline, shared by the CLI and the web app.

`run()` turns a source into a folder of clips plus `clips.json`; `rerender()` rebuilds one clip
after its title was edited. Progress is reported through a callback:
    progress(stage: str, fraction: float, message: str)
where fraction is overall progress from 0 to 1.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Callable

from . import media, scoring, transcribe
from .download import fetch
from .render import RenderOptions, render_clip

Progress = Callable[[str, float, str], None]

STAGES = ["download", "transcribe", "find", "edit", "done"]


@dataclass
class JobOptions:
    source: str = ""
    count: int = 5
    min_len: float = 20
    max_len: float = 59
    transcript: str | None = None
    whisper_model: str = "small"
    language: str | None = None
    device: str = "auto"
    ai: bool = False
    no_ai: bool = False
    context: str = ""
    layout: str = "auto"
    style: str = "bold"
    font: str = "DejaVu Sans"
    fonts_dir: str | None = None
    uppercase: bool = True
    hook: bool = True
    jumpcuts: bool = True
    max_gap: float = 0.45
    tags: str = ""
    crf: int = 20
    preset: str = "medium"

    @classmethod
    def from_dict(cls, d: dict) -> "JobOptions":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    def render_options(self) -> RenderOptions:
        return RenderOptions(layout=self.layout, jumpcuts=self.jumpcuts, max_gap=self.max_gap,
                             caption_style=self.style, font=self.font, fonts_dir=self.fonts_dir,
                             uppercase=self.uppercase, hook_title=self.hook, crf=self.crf,
                             preset=self.preset)


def _quiet(stage: str, frac: float, msg: str) -> None:
    print(f"[{stage:>10}] {frac * 100:5.1f}%  {msg}")


def slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:n].strip("-") or "clip"


def heuristic_metadata(clip: scoring.Clip, extra_tags: list[str]) -> None:
    first = re.split(r"(?<=[.!?])\s+", clip.text.strip())[0]
    words = first.split()
    title = " ".join(words[:9]).rstrip(",.;:") + ("..." if len(words) > 9 else "")
    clip.title = clip.title or title[:1].upper() + title[1:]
    clip.hashtags = clip.hashtags or [*scoring.keywords(clip.text, 4), *extra_tags, "shorts"]
    clip.description = clip.description or clip.text[:200].rsplit(" ", 1)[0] + "..."


def ai_available() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return (Path.home() / ".config" / "anthropic").exists()


def run(opts: JobOptions, out: Path, progress: Progress = _quiet, source_path: Path | None = None) -> dict:
    """Run the full pipeline. `source_path` skips the download (e.g. an uploaded file)."""
    media.require("ffmpeg")
    out.mkdir(parents=True, exist_ok=True)

    progress("download", 0.01, f"Getting video: {opts.source}")
    src = source_path or fetch(opts.source, out / "_source")
    info = media.probe(src)
    (out / "job.json").write_text(json.dumps({"options": asdict(opts), "source_path": str(src)}, indent=2))
    progress("download", 0.05, f"{info.width}x{info.height}, {info.duration:.0f}s")

    tr_cache = out / "transcript.json"
    if opts.transcript and not tr_cache.exists():
        shutil.copy(opts.transcript, tr_cache)
    progress("transcribe", 0.06, "Transcribing speech" + (" (cached)" if tr_cache.exists() else ""))
    tr = transcribe.transcribe(
        src, tr_cache, opts.whisper_model, opts.language, opts.device,
        on_progress=lambda sec: progress("transcribe", 0.06 + 0.44 * min(sec / max(info.duration, 1), 1),
                                         f"Transcribed {sec:.0f}s of {info.duration:.0f}s"),
    )
    words = transcribe.all_words(tr)
    sents = transcribe.sentences(tr)
    progress("transcribe", 0.50, f"{len(words)} words, {len(sents)} sentences")
    if not sents:
        raise RuntimeError("No speech found in this video, so there is nothing to clip.")

    progress("find", 0.52, "Finding viral moments")
    clips: list[scoring.Clip] = []
    if not opts.no_ai and (opts.ai or ai_available()):
        try:
            from .ai import pick_with_claude
            progress("find", 0.53, "Asking Claude to pick the best moments")
            clips = pick_with_claude(sents, opts.count, opts.min_len, opts.max_len, opts.context)
            progress("find", 0.58, f"Claude picked {len(clips)} clips")
        except Exception as e:  # any AI failure falls back to built-in scoring
            progress("find", 0.58, f"AI picking failed ({e}); using built-in scoring")
    if not clips:
        import numpy as np
        rms = media.audio_rms(src, hop=0.5) if info.has_audio else np.zeros(1)
        clips = scoring.find_clips(sents, rms, 0.5, opts.count, opts.min_len, opts.max_len)
        progress("find", 0.60, f"Built-in scoring picked {len(clips)} clips")
    clips = [scoring.snap_to_words(c, words) for c in clips]
    extra = [t.strip().lstrip("#") for t in opts.tags.split(",") if t.strip()]
    for c in clips:
        heuristic_metadata(c, extra)

    manifest = {"source": opts.source, "language": tr.get("language", "en"),
                "duration": info.duration, "clips": []}
    ropts = opts.render_options()
    for i, c in enumerate(clips, 1):
        base = 0.60 + 0.39 * (i - 1) / len(clips)
        progress("edit", base, f"Editing clip {i} of {len(clips)}: {c.title}")
        name = f"clip_{i:02d}_{slug(c.title)}.mp4"
        stats = render_clip(src, info, words, c.start, c.end, c.title, out / name, ropts)
        manifest["clips"].append({
            "file": name, "start": round(c.start, 2), "end": round(c.end, 2), "score": c.score,
            "title": c.title, "description": c.description, "hashtags": c.hashtags,
            "reason": c.reason, "transcript": c.text, "render": stats,
            **({"breakdown": c.breakdown} if c.breakdown else {}),
        })
        (out / "clips.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))

    (out / "clips.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    progress("done", 1.0, f"Done: {len(clips)} clips")
    return manifest


def rerender(out: Path, index: int, progress: Progress = _quiet, overrides: dict | None = None) -> dict:
    """Re-render clip `index` (0-based) using its current title and the job's (optionally overridden) look."""
    job = json.loads((out / "job.json").read_text())
    opts = JobOptions.from_dict({**job["options"], **(overrides or {})})
    manifest = json.loads((out / "clips.json").read_text())
    clip = manifest["clips"][index]
    src = Path(job["source_path"])
    info = media.probe(src)
    words = transcribe.all_words(transcribe.load(out / "transcript.json"))
    progress("edit", 0.1, f"Re-rendering {clip['title']}")
    old = out / clip["file"]
    name = f"clip_{index + 1:02d}_{slug(clip['title'])}.mp4"
    stats = render_clip(src, info, words, clip["start"], clip["end"], clip["title"], out / name,
                        opts.render_options())
    if old.name != name:
        for ext in (".mp4", ".srt", ".jpg"):
            old.with_suffix(ext).unlink(missing_ok=True)
    clip.update(file=name, render=stats)
    clip.pop("youtube_id", None)
    (out / "clips.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    progress("done", 1.0, "Re-render finished")
    return clip
