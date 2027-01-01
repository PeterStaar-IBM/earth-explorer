"""How much fits in one request to a model: its context, the most tokens it may write, and an estimate of what we send.

All numbers are tokens. The app has no tokenizer: it estimates from the text, and corrects that with what the server
counted for earlier requests. An estimate never blocks a request by itself: only one that can't fit, whatever the text,
is not sent. docs/development.md says how the starting numbers were measured.
"""

import json
import math
import re
from collections import deque
from dataclasses import dataclass, replace
from typing import Any

from earth_explorer.settings import AppError

MOST_TOKENS = 100_000_000
# The names of the field for the most tokens to write. OpenAI's newer models only take the second.
OUTPUT_FIELDS = ("max_tokens", "max_completion_tokens")
# The part of the context that stays free, as the count is an estimate.
MARGIN = 0.1
# What an image counts for: 1,600 by 1,600 pixels, the most that the app sends, in patches of 28.
IMAGE_TOKENS = 3_300
# Text counts for one token in three bytes, and each digit, and what separates digits, for one.
BYTES_PER_TOKEN = 3
NUMBERS = re.compile(r"[0-9]|[.,\n-](?=[0-9])")
# What a server adds around each message.
MESSAGE_TOKENS = 4
# The least that the real count can be of an estimate: when the server never counted, and when it did.
LEAST, LEAST_MEASURED = 0.5, 0.9
# An answer in the chat needs so much room, or an eighth of a small context.
LEAST_ANSWER = 1_024
# Corrections: of requests with at least so much text, the highest of the latest few, and within bounds.
LEAST_SAMPLE, SAMPLES, CORRECTION = 200, 5, (0.4, 3.0)


@dataclass(frozen=True)
class Loaded:
    """How a model on this computer is in memory now."""
    there: bool = False
    context: int | None = None
    # Why the context is not known, for the user.
    note: str | None = None


@dataclass(frozen=True)
class Limits:
    # As models.yaml says, for the model or else for its server.
    configured: int | None = None
    output: int | None = None
    field: str = "max_tokens"
    # The context that the server loaded the model with.
    loaded: int | None = None

    @property
    def context(self) -> int | None:
        """The smallest that is known."""
        return min((each for each in (self.configured, self.loaded) if each), default=None)

    def with_loaded(self, loaded: Loaded | None) -> "Limits":
        return replace(self, loaded=loaded.context if loaded else None)


def parse_tokens(value: Any, name: str, where: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= MOST_TOKENS:
        raise AppError(f"{where} needs a whole number above 0 for {name}.")
    return value


def text_tokens(text: str) -> int:
    numbers = len(NUMBERS.findall(text))
    return numbers + math.ceil((len(text.encode("utf-8", "replace")) - numbers) / BYTES_PER_TOKEN)


@dataclass(frozen=True)
class Size:
    """What a request holds, before any correction: text with its tools, and images."""
    text: int
    images: int = 0


def size_of(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> Size:
    text, images = text_tokens(json.dumps(tools, ensure_ascii=False)) if tools else 0, 0
    for message in messages:
        content = message.get("content")
        text += MESSAGE_TOKENS
        for part in content if isinstance(content, list) else [{"text": content or ""}]:
            if part.get("type") == "image_url":
                images += 1
            else:
                text += text_tokens(part.get("text") or "")
        if message.get("tool_calls"):
            text += text_tokens(json.dumps(message["tool_calls"], ensure_ascii=False))
    return Size(text, images)


@dataclass(frozen=True)
class Budget:
    """One request against the limits of its model."""
    # The estimate, with images.
    input: int
    # The least that it can be.
    least: int
    context: int | None
    margin: int
    # What the answer must have room for.
    needed: int
    # What to send as the most tokens to write. None: nothing, so the server decides.
    output: int | None
    # fits, tight (it may not fit: an estimate), too_large (it can't fit), no_output (the model may not write enough) or
    # unknown (no context is known).
    state: str
    measured: bool = False

    @property
    def possible(self) -> bool:
        return self.state not in ("too_large", "no_output")

    def problem(self, what: str, name: str) -> str:
        """Why it can't be sent, for people."""
        if self.state == "no_output":
            return f"{what} needs room to write {self.needed:,} tokens, but {name} may write at most {self.output:,}. Raise maxTokens for it in /model."
        return (f"{what} is too long for {name}: it takes at least {self.least:,} tokens, and {self.needed:,} for the answer, of a context "
                f"of {self.context:,}.")

    def trace(self) -> dict[str, Any]:
        """For the session log. estimated: whatever is here was never counted by the server."""
        return {name: value for name, value in (
            ("estimated_input", self.input), ("context", self.context), ("output", self.output), ("state", self.state)) if value is not None}


def budget(limits: Limits, size: Size, correction: float | None = None, caps: tuple[int | None, ...] = (), needed: int | None = None) -> Budget:
    """caps: the most that may be written, besides the limit of the model. needed: what a step with a fixed form must be able to
    write; it gets exactly that. Without it, an answer gets what is left."""
    counted = math.ceil(size.text * (correction or 1)) + size.images * IMAGE_TOKENS
    least = math.floor(size.text * (correction * LEAST_MEASURED if correction else LEAST))
    cap = min((each for each in (limits.output, *caps) if each), default=None)
    context = limits.context
    margin = math.ceil(context * MARGIN) if context else 0
    required = needed or min(LEAST_ANSWER, cap or LEAST_ANSWER, max(1, context // 8) if context else LEAST_ANSWER)
    about = {"input": counted, "least": least, "context": context, "margin": margin, "needed": required, "measured": bool(correction)}
    if needed and limits.output and limits.output < needed:
        return Budget(**about, output=limits.output, state="no_output")
    if context is None:
        return Budget(**about, output=needed or cap, state="unknown")
    if least + required > context:
        return Budget(**about, output=None, state="too_large")
    room = context - margin - counted
    state = "fits" if room >= required else "tight"
    if needed:
        return Budget(**about, output=needed, state=state)
    # A server elsewhere can refuse a number above what its model may write, which nobody told us. One here takes any.
    output = min(cap or MOST_TOKENS, max(room, required)) if cap or limits.loaded else None
    return Budget(**about, output=output, state=state)


class Meter:
    """What servers counted, by server and model. The key is the server as it is configured: a changed one starts again. Only
    in memory, as it can hold a key."""

    def __init__(self) -> None:
        self.factors: dict[Any, deque[float]] = {}
        # Who doesn't take stream_options.
        self.without_usage: set[Any] = set()

    def correction(self, key: Any) -> float | None:
        known = self.factors.get(key)
        return max(known) if known else None

    def add(self, key: Any, size: Size, usage: Any) -> None:
        """An image counts for too much to learn about the text, and a short text says little."""
        counted = usage.get("prompt_tokens") if isinstance(usage, dict) else usage
        if type(counted) is not int or counted < 1 or size.images or size.text < LEAST_SAMPLE:
            return
        low, high = CORRECTION
        self.factors.setdefault(key, deque(maxlen=SAMPLES)).append(min(high, max(low, counted / size.text)))


meter = Meter()
