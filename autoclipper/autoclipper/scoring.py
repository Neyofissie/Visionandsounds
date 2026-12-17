"""Heuristic "viral moment" finder.

Candidate clips start and end on sentence boundaries. Each one is scored on:
  * hook    - how strong the first sentence is (questions, "you", numbers, power words)
  * energy  - loudness above the video's median, plus loudness spikes (laughs, shouting)
  * pace    - words per second (fast talk holds attention)
  * payoff  - the clip ends on a complete thought (., !, ?)
The best non-overlapping clips are returned.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

HOOK_WORDS = {
    "secret", "never", "always", "nobody", "everyone", "truth", "crazy", "insane", "shocking",
    "mistake", "mistakes", "wrong", "stop", "why", "how", "what", "worst", "best", "biggest",
    "money", "million", "billion", "free", "hack", "trick", "rule", "rules", "lie", "lied",
    "actually", "honestly", "imagine", "listen", "warning", "dangerous", "illegal", "fired",
    "rich", "broke", "quit", "fail", "failed", "win", "won", "changed", "realized", "nobody's",
}
WEAK_STARTS = {"and", "but", "so", "because", "or", "um", "uh", "like", "then", "also", "which"}


@dataclass
class Clip:
    start: float
    end: float
    text: str
    score: float = 0.0
    title: str = ""
    reason: str = ""
    description: str = ""
    hashtags: list[str] = field(default_factory=list)
    breakdown: dict = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return self.end - self.start


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def hook_score(first_sentence: str) -> float:
    toks = _tokens(first_sentence)
    if not toks:
        return 0.0
    s = 0.0
    if first_sentence.strip().endswith("?"):
        s += 1.0
    s += 0.6 * min(sum(t in HOOK_WORDS for t in toks), 3)
    s += 0.5 if {"you", "your", "you're"} & set(toks) else 0.0
    s += 0.5 if any(t.isdigit() for t in toks) else 0.0
    s += 0.3 if "!" in first_sentence else 0.0
    s -= 0.8 if toks[0] in WEAK_STARTS else 0.0
    s -= 0.4 if len(toks) > 28 else 0.0  # long-winded opener
    return s


def find_clips(sents: list[dict], rms_db: np.ndarray, hop: float, n: int = 5,
               min_len: float = 20.0, max_len: float = 60.0) -> list[Clip]:
    if not sents:
        return []
    median = float(np.median(rms_db))
    spread = float(np.percentile(rms_db, 90) - median) or 1.0

    def energy(a: float, b: float) -> tuple[float, float]:
        seg = rms_db[int(a / hop): max(int(b / hop), int(a / hop) + 1)]
        if seg.size == 0:
            return 0.0, 0.0
        level = (float(np.mean(seg)) - median) / spread
        peaks = float(np.mean(seg > median + 1.2 * spread))
        return level, peaks

    cands: list[Clip] = []
    for i in range(len(sents)):
        text_parts, words = [], 0
        for j in range(i, len(sents)):
            dur = sents[j]["end"] - sents[i]["start"]
            text_parts.append(sents[j]["text"])
            words += len(sents[j]["words"])
            if dur > max_len:
                break
            if dur < min_len:
                continue
            text = " ".join(text_parts)
            level, peaks = energy(sents[i]["start"], sents[j]["end"])
            pace = words / dur
            parts = {
                "hook": hook_score(sents[i]["text"]),
                "energy": level,
                "peaks": peaks * 3,
                "pace": float(np.clip((pace - 2.0) / 1.5, -1, 1)),
                "payoff": 0.4 if sents[j]["text"].rstrip('"\')').endswith((".", "!", "?")) else -0.5,
                "length": -abs(dur - 38) / 40,  # sweet spot ~30-45s
            }
            weights = {"hook": 1.6, "energy": 1.0, "peaks": 1.0, "pace": 0.7, "payoff": 1.0, "length": 0.6}
            score = sum(weights[k] * v for k, v in parts.items())
            cands.append(Clip(sents[i]["start"], sents[j]["end"], text, round(score, 3),
                              breakdown={k: round(v, 2) for k, v in parts.items()}))
    return pick_non_overlapping(cands, n)


def pick_non_overlapping(cands: list[Clip], n: int, gap: float = 2.0) -> list[Clip]:
    chosen: list[Clip] = []
    for c in sorted(cands, key=lambda c: c.score, reverse=True):
        if all(c.end + gap <= o.start or c.start >= o.end + gap for o in chosen):
            chosen.append(c)
        if len(chosen) >= n:
            break
    return sorted(chosen, key=lambda c: c.start)


def snap_to_words(clip: Clip, words: list[dict]) -> Clip:
    """Move clip edges onto actual word boundaries so nothing is cut mid-word."""
    inside = [w for w in words if w["end"] > clip.start + 0.05 and w["start"] < clip.end - 0.05]
    if inside:
        clip.start, clip.end = inside[0]["start"], inside[-1]["end"]
        clip.text = " ".join(w["word"] for w in inside)
    return clip


def keywords(text: str, k: int = 5) -> list[str]:
    stop = set("""a an the and or but so to of in on at for with is are was were be been it its this that
    i you he she we they me my your our their them his her not no do does did have has had just
    like really very can could would should will gonna wanna get got what when where who how why
    there here then than about from up down out if all one also because know think yeah um uh oh
    i'm it's that's don't you're we're they're im anyway gonna okay right well going thing things""".split())
    counts: dict[str, int] = {}
    for t in _tokens(text):
        if len(t) > 3 and t not in stop and not t.isdigit():
            counts[t] = counts.get(t, 0) + 1
    return [w for w, _ in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:k]]
