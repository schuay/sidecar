# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""Split terminal colors off captured text.

Captures keep the SGR sequences a tool printed, so a page can show its
colors. Everything else works on the plain text: landmarks, `show`, the
server's checks. The resolved form carries the colors as spans over the
plain text, named from schema.STYLES, so a viewer never interprets escape
sequences from a document.
"""

from __future__ import annotations

import re

from .schema import ANSI_COLORS as COLORS

# Any CSI sequence; those ending in 'm' set colors (SGR).
CSI_RE = re.compile(r"\x1b\[([0-?]*)[ -/]*([@-~])")


def _apply(params: str, color: str | None, weight: str | None):
    """Return the color and weight after an SGR sequence. Codes outside the
    supported set (backgrounds, 256 colors, underline) are ignored."""
    codes = [int(p) if p.isdigit() else 0 for p in params.split(";")] if params else [0]
    i = 0
    while i < len(codes):
        code = codes[i]
        if code == 0:
            color = weight = None
        elif code == 1:
            weight = "bold"
        elif code == 2:
            weight = "dim"
        elif code == 22:
            weight = None
        elif 30 <= code <= 37:
            color = COLORS[code - 30]
        elif 90 <= code <= 97:
            color = COLORS[code - 90]
        elif code == 39:
            color = None
        elif code in (38, 48):
            # Extended colors: skip their arguments.
            i += 2 if i + 1 < len(codes) and codes[i + 1] == 5 else 4
        i += 1
    return color, weight


def split(lines: list[str]) -> list[tuple[str, list[dict]]]:
    """Return each line's text without escape sequences, and its colored
    runs: {start, end, style} with offsets into that text. A color set on
    one line carries over to the next until reset."""
    color = weight = None
    out = []
    for line in lines:
        # Pieces of text between escape sequences, each with its style.
        pieces = []
        pos = 0
        for m in CSI_RE.finditer(line):
            pieces.append((line[pos : m.start()], [s for s in (color, weight) if s]))
            if m.group(2) == "m":
                color, weight = _apply(m.group(1), color, weight)
            pos = m.end()
        pieces.append((line[pos:], [s for s in (color, weight) if s]))

        spans: list[dict] = []
        length = 0
        for piece, style in pieces:
            start, length = length, length + len(piece)
            if not piece or not style:
                continue
            if spans and spans[-1]["end"] == start and spans[-1]["style"] == style:
                spans[-1]["end"] = length
            else:
                spans.append({"start": start, "end": length, "style": style})
        out.append(("".join(piece for piece, _ in pieces), spans))
    return out
