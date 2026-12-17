"""Jump cuts: drop dead air between words and remap timestamps onto the new timeline."""
from __future__ import annotations


def keep_ranges(words: list[dict], start: float, end: float, max_gap: float = 0.45,
                pad: float = 0.12) -> list[tuple[float, float]]:
    """Ranges (absolute seconds) to keep inside [start, end]. Silences longer than
    `max_gap` are cut; `pad` seconds of breathing room stay on each side of speech."""
    ws = [w for w in words if w["end"] > start and w["start"] < end]
    if not ws:
        return [(start, end)]
    ranges: list[list[float]] = []
    for w in ws:
        a, b = max(start, w["start"] - pad), min(end, w["end"] + pad)
        if ranges and a - ranges[-1][1] <= max_gap - 2 * pad:
            ranges[-1][1] = max(ranges[-1][1], b)
        elif ranges and a <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1], b)
        else:
            ranges.append([a, b])
    # first/last range snap to clip edges if close, so we don't clip breaths awkwardly
    ranges[0][0] = max(start, ranges[0][0])
    ranges[-1][1] = min(end + 0.25, ranges[-1][1] + 0.15)
    return [(round(a, 3), round(b, 3)) for a, b in ranges if b - a > 0.05]


class Timeline:
    """Maps source time -> output time for a list of kept ranges."""

    def __init__(self, ranges: list[tuple[float, float]]):
        self.ranges = ranges
        self.offsets = []
        acc = 0.0
        for a, b in ranges:
            self.offsets.append(acc)
            acc += b - a
        self.duration = acc

    def map(self, t: float) -> float | None:
        for (a, b), off in zip(self.ranges, self.offsets):
            if a <= t <= b:
                return off + (t - a)
        return None

    def map_clamped(self, t: float) -> float:
        for (a, b), off in zip(self.ranges, self.offsets):
            if t < a:
                return off
            if t <= b:
                return off + (t - a)
        return self.duration

    def remap_words(self, words: list[dict]) -> list[dict]:
        out = []
        for w in words:
            s, e = self.map_clamped(w["start"]), self.map_clamped(w["end"])
            if e - s >= 0.02:
                out.append({**w, "start": round(s, 3), "end": round(e, 3)})
        return out
