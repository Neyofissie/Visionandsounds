"""Burned-in "viral style" captions (ASS) and plain SRT export.

Captions show 1-3 words at a time in big bold type with a thick outline; the word being
spoken is highlighted in an accent colour and pops slightly larger.
"""
from __future__ import annotations

import re

STYLES = {
    # name: (primary, highlight, outline) in ASS &HBBGGRR& order
    "bold":   ("&H00FFFFFF", "&H0000E5FF", "&H00000000"),   # white, yellow highlight
    "green":  ("&H00FFFFFF", "&H0000FF7F", "&H00000000"),
    "red":    ("&H00FFFFFF", "&H003030FF", "&H00000000"),
    "minimal": ("&H00FFFFFF", "&H00FFFFFF", "&H00000000"),
}


def _ts(t: float) -> str:
    t = max(t, 0)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _srt_ts(t: float) -> str:
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _clean(word: str) -> str:
    return re.sub(r"[{}\\]", "", word).strip()


def chunk_words(words: list[dict], max_words: int = 3, max_chars: int = 16,
                max_gap: float = 0.5) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        text_len = sum(len(x["word"]) + 1 for x in cur) + len(w["word"])
        if cur and (len(cur) >= max_words or text_len > max_chars or w["start"] - cur[-1]["end"] > max_gap):
            chunks.append(cur)
            cur = []
        cur.append(w)
        if w["word"].endswith((".", "!", "?", ",")):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def build_ass(words: list[dict], width: int = 1080, height: int = 1920, style: str = "bold",
              font: str = "DejaVu Sans", uppercase: bool = True, hook_title: str = "",
              hook_seconds: float = 3.0, duration: float | None = None) -> str:
    primary, highlight, outline = STYLES.get(style, STYLES["bold"])
    size = int(width * 0.085)
    margin_v = int(height * 0.30)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},{primary},{primary},{outline},&H80000000,-1,0,0,0,100,100,0,0,1,{max(4, size // 11)},3,2,60,60,{margin_v},1
Style: Hook,{font},{int(size * 0.62)},&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,18,0,8,80,80,{int(height * 0.12)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if hook_title:
        end = min(hook_seconds, duration) if duration else hook_seconds
        text = _clean(hook_title.upper() if uppercase else hook_title)
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(end)},Hook,,0,0,0,,{{\\fad(150,250)}}{text}")

    chunks = chunk_words(words)
    for ci, chunk in enumerate(chunks):
        nxt = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else chunk[-1]["end"] + 0.4
        chunk_end = min(nxt, chunk[-1]["end"] + 0.4)
        for wi, w in enumerate(chunk):
            s = w["start"]
            e = chunk[wi + 1]["start"] if wi + 1 < len(chunk) else chunk_end
            if e - s < 0.02:
                continue
            parts = []
            for j, x in enumerate(chunk):
                t = _clean(x["word"].upper() if uppercase else x["word"])
                if j == wi:
                    parts.append(f"{{\\c{highlight}\\fscx112\\fscy112}}{t}{{\\c{primary}\\fscx100\\fscy100}}")
                else:
                    parts.append(t)
            pop = "{\\t(0,80,\\fscx104\\fscy104)\\t(80,160,\\fscx100\\fscy100)}" if wi == 0 else ""
            lines.append(f"Dialogue: 0,{_ts(s)},{_ts(e)},Cap,,0,0,0,,{pop}{' '.join(parts)}")
    return header + "\n".join(lines) + "\n"


def build_srt(words: list[dict]) -> str:
    out = []
    for i, chunk in enumerate(chunk_words(words, max_words=7, max_chars=42), 1):
        text = " ".join(w["word"] for w in chunk)
        out.append(f"{i}\n{_srt_ts(chunk[0]['start'])} --> {_srt_ts(chunk[-1]['end'])}\n{text}\n")
    return "\n".join(out)
