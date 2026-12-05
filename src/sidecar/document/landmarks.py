# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""The rule that turns a landmark into a line.

A landmark is a line number, text the line contains (`^text`: starts with),
or a list of texts. A list is searched in order: each text is looked for
after the line the previous one matched, and the last one names the line.
So `["int b()", "^}"]` is the first `}` after `int b()`, and repeating a
text names its next occurrence.

Resolving source ranges and note anchors, and suggesting landmarks for a
line, all go through `find`, so they cannot disagree about what a landmark
means.
"""

from __future__ import annotations

import bisect
import difflib
from collections.abc import Sequence
from dataclasses import dataclass

from .schema import LANDMARK_TEXT, MAX_LANDMARK_STEPS, MAX_LANDMARK_TEXT

# How much of a missing landmark must appear, in order, in a line for that
# line to be suggested instead.
CLOSE_MATCH = 0.8

# (line number, text) pairs in ascending line order.
Numbered = Sequence[tuple[int, str]]


def matches(text: str, needle: str) -> bool:
    if needle.startswith("^"):
        return text.startswith(needle[1:])
    return needle in text


@dataclass(frozen=True)
class Found:
    """The line a landmark names, and every line its last step matches in
    the same search window. More than one candidate means the landmark
    depends on which occurrence comes first."""

    line: int
    candidates: tuple[int, ...]


class NotFound(Exception):
    """Step `needle` of a landmark matched no line at or after `after`."""

    def __init__(self, needle: int | str, after: int, step: int):
        super().__init__(needle)
        self.needle = needle
        self.after = after
        self.step = step


def find(numbered: Numbered, landmark, after: int) -> Found:
    """Return the line `landmark` names among `numbered`, searching lines
    numbered `after` or higher. Raises NotFound."""
    steps = landmark if isinstance(landmark, list) else [landmark]
    start = after
    for i, step in enumerate(steps):
        if isinstance(step, int):
            hits = [n for n, _ in numbered if n >= start and n == step]
        else:
            hits = [n for n, text in numbered if n >= start and matches(text, step)]
        if not hits:
            raise NotFound(step, start, i)
        if i < len(steps) - 1:
            start = hits[0] + 1
    return Found(hits[0], tuple(hits))


def closest(candidates, needle: str) -> str:
    """Return a hint naming the (number, text) candidate that most resembles
    a text that was not found."""
    target = needle.removeprefix("^").strip()
    if not target:
        return ""
    best, best_text, best_score = None, "", CLOSE_MATCH
    for n, line in candidates:
        if not line.strip():
            continue
        blocks = difflib.SequenceMatcher(None, target, line, autojunk=False).get_matching_blocks()
        score = sum(b.size for b in blocks) / len(target)
        if score > best_score:
            best, best_text, best_score = n, line, score
    if best is None:
        return ""
    return f"closest is line {best}: {best_text.strip()[:100]!r}"


def suggest(numbered: Numbered, line: int, after: int):
    """Return a landmark that `find` resolves to `line` when searching from
    `after`: the line's own text if no other line from `after` on matches
    it, else that text behind the text of an earlier line, else the text
    repeated, else the line number."""
    numbers = [n for n, _ in numbered]
    texts = dict(numbered)

    def first(text: str, start: int) -> int | None:
        """The first line at or after `start` that `text` matches."""
        for i in range(bisect.bisect_left(numbers, start), len(numbers)):
            if matches(numbered[i][1], text):
                return numbers[i]
        return None

    def only(text: str, start: int) -> bool:
        """Whether `text` matches exactly one line at or after `start`."""
        hit = first(text, start)
        return hit is not None and first(text, hit + 1) is None

    own = _text(texts.get(line, ""))
    if not own:
        return line
    if first(own, after) == line and only(own, after):
        return own
    # A text whose first match lies between the previous occurrence of `own`
    # and `line` names `line` when `own` follows it. Prefer the nearest such
    # line, and texts that match only once.
    earlier = [n for n, text in numbered if after <= n < line and matches(text, own)]
    floor = max(earlier[-1] if earlier else after - 1, line - LOOKBACK)
    fallback = None
    for n in range(line - 1, floor, -1):
        text = _text(texts.get(n, ""))
        hit = first(text, after) if text else None
        # find() names `line` with [text, own] exactly when `own` first
        # matches `line` after the first match of `text`.
        if hit is None or hit >= line or first(own, hit + 1) != line:
            continue
        if only(text, after):
            return [text, own]
        fallback = fallback or [text, own]
    if fallback:
        return fallback
    if earlier and len(earlier) < MAX_LANDMARK_STEPS:
        return [own] * (len(earlier) + 1)
    return line


# How far `suggest` looks back for a line to name first.
LOOKBACK = 64


def _text(line: str) -> str:
    """The text a landmark for `line` uses: the line without surrounding
    whitespace, cut to the length a landmark may have. Empty if that is not
    a valid landmark text, e.g. a line that is only `^`."""
    text = line.strip()[:MAX_LANDMARK_TEXT]
    return text if LANDMARK_TEXT.regex.fullmatch(text) else ""
