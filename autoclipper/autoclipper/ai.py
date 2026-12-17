"""Optional: let Claude pick the most viral moments and write titles/descriptions/hashtags.

Uses the Anthropic Python SDK. Credentials come from the environment
(ANTHROPIC_API_KEY, or an `ant auth login` profile).
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from .scoring import Clip

MODEL = "claude-opus-5-5"

SYSTEM = """You are a senior short-form video editor who has grown several YouTube Shorts and TikTok
channels past 1M subscribers. You pick moments from long videos that will hold attention as
stand-alone vertical clips.

What makes a clip work:
- The first 1-3 seconds are a hook: a bold claim, a question, a surprising number, conflict, or emotion.
  Never start on filler ("so", "and", "um") or on a sentence that needs earlier context.
- It tells one complete idea with a payoff, punchline, or takeaway before it ends.
- It makes sense to someone who has never seen the full video.
- High emotion, humor, controversy, useful advice, or a story beat beats calm exposition.

Use only start and end times that appear in the transcript lines. Titles are short (under 60
characters), curiosity-driven, no clickbait lies, no emojis spam (one at most). Hashtags are
lowercase without the # sign, 3-6 of them, topical, and include "shorts"."""


class AIClip(BaseModel):
    start: float = Field(description="Start time in seconds, from a transcript line's start")
    end: float = Field(description="End time in seconds, from a transcript line's end")
    title: str
    hook: str = Field(description="The opening line that hooks the viewer")
    reason: str = Field(description="One sentence on why this clip will perform")
    description: str = Field(description="1-2 sentence YouTube description")
    hashtags: list[str]
    virality: int = Field(description="Predicted virality 1-100")


class AIPicks(BaseModel):
    clips: list[AIClip]


def pick_with_claude(sents: list[dict], n: int, min_len: float, max_len: float,
                     context: str = "") -> list[Clip]:
    import anthropic

    lines = "\n".join(f"[{s['start']:.2f}-{s['end']:.2f}] {s['text']}" for s in sents)
    prompt = (
        f"Pick the {n} best moments for YouTube Shorts from this transcript. Each clip must be "
        f"between {min_len:.0f} and {max_len:.0f} seconds long and clips must not overlap. "
        "Rank them best first.\n"
        + (f"\nAbout the video: {context}\n" if context else "")
        + f"\n<transcript>\n{lines}\n</transcript>"
    )
    client = anthropic.Anthropic()
    try:
        resp = client.beta.messages.parse(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_format=AIPicks,
            # If the model declines, the API retries on a fallback model in the same call.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError:
        raise RuntimeError("no valid credentials; run `ant auth login` or set ANTHROPIC_API_KEY")
    except anthropic.RateLimitError:
        raise RuntimeError("rate limited after retries")
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        raise RuntimeError("network error")

    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise RuntimeError(f"Claude returned no clips (stop_reason={resp.stop_reason})")

    clips = []
    for c in resp.parsed_output.clips:
        if c.end - c.start < 3:
            continue
        tags = [t.lstrip("#").lower().replace(" ", "") for t in c.hashtags]
        clips.append(Clip(start=c.start, end=c.end, text=c.hook, score=c.virality, title=c.title,
                          reason=c.reason, description=c.description, hashtags=tags))
    return clips
