"""Render one clip: jump cuts -> 9:16 reframe -> captions + hook title -> loudness -> H.264 MP4."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import captions, reframe
from .edit import Timeline, keep_ranges
from .media import VideoInfo, run_ffmpeg

OUT_W, OUT_H, FPS = 1080, 1920, 30


@dataclass
class RenderOptions:
    layout: str = "auto"          # auto | crop | blur | fit
    jumpcuts: bool = True
    max_gap: float = 0.45
    caption_style: str = "bold"
    font: str = "DejaVu Sans"
    fonts_dir: str | None = None
    uppercase: bool = True
    hook_title: bool = True
    crf: int = 20
    preset: str = "medium"
    loudness: float = -14.0       # YouTube's playback target (LUFS)


def _select_expr(ranges: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t\\,{a:.3f}\\,{b:.3f})" for a, b in ranges)


def render_clip(src: Path, info: VideoInfo, words: list[dict], start: float, end: float,
                title: str, out_path: Path, opts: RenderOptions) -> dict:
    work = out_path.parent / f".{out_path.stem}_work"
    work.mkdir(parents=True, exist_ok=True)

    # 1. Which parts to keep (absolute time), then shift so the clip starts at 0.
    ranges_abs = keep_ranges(words, start, end, opts.max_gap) if opts.jumpcuts else [(start, end)]
    seek = max(0.0, ranges_abs[0][0])
    span = min(info.duration, ranges_abs[-1][1] + 0.1) - seek
    ranges = [(a - seek, b - seek) for a, b in ranges_abs]
    tl = Timeline(ranges_abs)

    clip_words = tl.remap_words([w for w in words if w["end"] > start and w["start"] < end])

    # 2. Framing.
    vertical_src = info.height >= info.width
    crop_w = int(info.height * 9 / 16) // 2 * 2
    layout = opts.layout
    path: list[tuple[float, float]] = []
    face_ratio = 0.0
    if not vertical_src and layout in ("auto", "crop"):
        pts, face_ratio = reframe.track_faces(str(src), start, end)
        if pts and (layout == "crop" or face_ratio >= 0.5):
            layout = "crop"
            path = reframe.smooth_path(pts, crop_w / info.width)
        elif layout == "auto":
            layout = "blur"
    if vertical_src:
        layout = "fit"

    filters = [f"[0:v]fps={FPS},select='{_select_expr(ranges)}',setpts=N/{FPS}/TB[cut]"]
    if layout == "crop":
        cmds = []
        last = None
        for t, left in path:
            ot = tl.map(t)
            if ot is None:
                continue
            x = int(left * info.width) // 2 * 2
            if x != last:
                cmds.append(f"{ot:.3f} crop@cam x {x};")
                last = x
        x0 = int((path[0][1] if path else (1 - crop_w / info.width) / 2) * info.width) // 2 * 2
        (work / "cam.cmd").write_text("\n".join(cmds) + "\n" if cmds else "0.0 crop@cam x %d;\n" % x0)
        filters.append(f"[cut]sendcmd=f=cam.cmd,crop@cam=w={crop_w}:h={info.height // 2 * 2}:x={x0}:y=0,"
                       f"scale={OUT_W}:{OUT_H}:flags=lanczos,setsar=1[framed]")
    elif layout == "blur":
        filters.append(
            f"[cut]split[bgsrc][fgsrc];"
            f"[bgsrc]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},"
            f"boxblur=25:3,eq=brightness=-0.10:saturation=1.2[bg];"
            f"[fgsrc]scale={OUT_W}:-2:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[framed]")
    else:  # fit / vertical source
        filters.append(f"[cut]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,"
                       f"crop={OUT_W}:{OUT_H},setsar=1[framed]")

    # 3. Captions.
    ass = captions.build_ass(clip_words, OUT_W, OUT_H, opts.caption_style, opts.font, opts.uppercase,
                             hook_title=title if opts.hook_title else "", duration=tl.duration)
    (work / "captions.ass").write_text(ass, encoding="utf-8")
    fontsdir = f":fontsdir='{opts.fonts_dir}'" if opts.fonts_dir else ""
    filters.append(f"[framed]ass=captions.ass{fontsdir}[vout]")

    args = ["-ss", f"{seek:.3f}", "-t", f"{span:.3f}", "-i", str(src.resolve())]
    maps = ["-map", "[vout]"]
    if info.has_audio:
        filters.append(f"[0:a]aselect='{_select_expr(ranges)}',asetpts=N/SR/TB,"
                       f"loudnorm=I={opts.loudness}:TP=-1.0:LRA=11,aresample=48000[aout]")
        maps += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
    (work / "graph.txt").write_text(";\n".join(filters))
    args += ["-filter_complex_script", "graph.txt", *maps,
             "-c:v", "libx264", "-preset", opts.preset, "-crf", str(opts.crf), "-pix_fmt", "yuv420p",
             "-r", str(FPS), "-movflags", "+faststart", str(out_path.resolve())]
    run_ffmpeg(args, cwd=work)

    # 4. Sidecar files: SRT (for YouTube CC upload) and a thumbnail.
    out_path.with_suffix(".srt").write_text(captions.build_srt(clip_words), encoding="utf-8")
    run_ffmpeg(["-ss", f"{min(0.8, tl.duration / 2):.2f}", "-i", str(out_path.resolve()), "-frames:v", "1",
                "-q:v", "3", str(out_path.with_suffix(".jpg").resolve())])
    for f in work.iterdir():
        f.unlink()
    work.rmdir()
    return {"layout": layout, "face_ratio": round(face_ratio, 2), "duration": round(tl.duration, 2),
            "cuts": len(ranges) - 1, "source_seconds": round(end - start, 2)}
