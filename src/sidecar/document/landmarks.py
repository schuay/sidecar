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

import difflib
from collections.abc import Sequence
from dataclasses import dataclass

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
    `after`: the line's own text if that is its first match, else that text
    behind the text of an earlier line, else the text repeated, else the
    line number. A single text is chosen only if it matches no other line
    from `after` on, so that the resolver does not warn about it."""
    texts = dict(numbered)
    own = _text(texts.get(line, ""))
    if not own:
        return line

    def names(landmark) -> bool:
        try:
            return find(numbered, landmark, after).line == line
        except NotFound:
            return False

    try:
        first = find(numbered, own, after)
    except NotFound:
        first = None
    if first and first.line == line and len(first.candidates) == 1:
        return own
    # The nearest earlier line whose text first matches between the previous
    # occurrence of `own` and `line` (exclusive), unique texts first.
    earlier = [n for n, text in numbered if after <= n < line and matches(text, own)]
    floor = earlier[-1] if earlier else after - 1
    fallback = None
    for n in range(line - 1, floor, -1):
        text = _text(texts.get(n, ""))
        if not text or not names([text, own]):
            continue
        if len(find(numbered, text, after).candidates) == 1:
            return [text, own]
        fallback = fallback or [text, own]
    if fallback:
        return fallback
    repeated = [own] * (len(earlier) + 1)
    if earlier and len(repeated) <= MAX_STEPS and names(repeated):
        return repeated
    return line


# The most texts a landmark list may hold; schema.py enforces it.
MAX_STEPS = 8
# The longest text a landmark may hold; schema.py enforces it.
MAX_TEXT = 300


def _text(line: str) -> str:
    """The text a landmark for `line` uses: the line without surrounding
    whitespace, cut to the length a landmark may have."""
    return line.strip()[:MAX_TEXT]
