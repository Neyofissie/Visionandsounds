"""Speech-to-text with word timestamps (faster-whisper), cached as JSON.

Transcript format (also accepted via --transcript):
{
  "language": "en",
  "segments": [{"start": 0.0, "end": 3.2, "text": "...",
                "words": [{"word": "Hello", "start": 0.0, "end": 0.4}, ...]}]
}
"""
from __future__ import annotations

import json
from pathlib import Path


def transcribe(video: Path, cache: Path, model_size: str = "small", language: str | None = None,
               device: str = "auto") -> dict:
    if cache.exists():
        return load(cache)
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:  # pragma: no cover
        raise SystemExit("faster-whisper is required: pip install faster-whisper") from e

    compute = "int8" if device in ("auto", "cpu") else "float16"
    model = WhisperModel(model_size, device=device, compute_type=compute)
    seg_iter, info = model.transcribe(
        str(video), language=language, word_timestamps=True, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
    )
    segments = []
    for s in seg_iter:
        words = [{"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)}
                 for w in (s.words or []) if w.word.strip()]
        if words:
            segments.append({"start": round(s.start, 3), "end": round(s.end, 3),
                             "text": s.text.strip(), "words": words})
        print(f"  transcribed {s.end:7.1f}s", end="\r", flush=True)
    print()
    data = {"language": info.language, "segments": segments}
    cache.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    return data


def load(path: Path) -> dict:
    data = json.loads(Path(path).read_text())
    for s in data["segments"]:
        if not s.get("words"):  # fall back to evenly spaced words
            toks = s["text"].split()
            step = (s["end"] - s["start"]) / max(len(toks), 1)
            s["words"] = [{"word": t, "start": s["start"] + i * step, "end": s["start"] + (i + 1) * step}
                          for i, t in enumerate(toks)]
    return data


def all_words(transcript: dict) -> list[dict]:
    return [w for s in transcript["segments"] for w in s["words"]]


def sentences(transcript: dict) -> list[dict]:
    """Split whisper segments further at sentence punctuation for cleaner clip boundaries."""
    out = []
    for seg in transcript["segments"]:
        cur: list[dict] = []
        for w in seg["words"]:
            cur.append(w)
            if w["word"].rstrip('"\')').endswith((".", "!", "?")):
                out.append(_sent(cur))
                cur = []
        if cur:
            out.append(_sent(cur))
    return out


def _sent(words: list[dict]) -> dict:
    return {"start": words[0]["start"], "end": words[-1]["end"],
            "text": " ".join(w["word"] for w in words), "words": words}
