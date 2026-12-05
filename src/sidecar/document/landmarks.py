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


def describe(landmark) -> str:
    """Quote a landmark for a message."""
    if isinstance(landmark, list):
        return " then ".join(repr(step) for step in landmark)
    return repr(landmark)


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
