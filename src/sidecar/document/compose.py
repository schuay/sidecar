# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""Build document parts from what an author can point at: a pane from line
numbers. Landmarks are chosen so that resolving the pane gives back exactly
those lines."""

from __future__ import annotations

import re

from ..errors import SidecarError
from .landmarks import suggest
from .schema import MAX_RANGES, max_panes, walk_blocks

SPAN_RE = re.compile(r"^([1-9][0-9]*)(?:-([1-9][0-9]*))?$")


def parse_lines(spec: str) -> list[tuple[int, int]]:
    """Parse '820-830,935,1031-1032' into ascending, disjoint line spans."""
    spans = []
    for part in spec.split(","):
        m = SPAN_RE.match(part.strip())
        if not m:
            raise SidecarError(f"bad line span {part.strip()!r}", "use e.g. 820-830,935")
        start = int(m.group(1))
        end = int(m.group(2) or start)
        if end < start:
            raise SidecarError(f"line span {part.strip()!r} ends before it starts")
        if spans and start <= spans[-1][1]:
            raise SidecarError(
                f"line span {part.strip()!r} overlaps or precedes the one before it",
                "list spans in file order",
            )
        spans.append((start, end))
    if len(spans) > MAX_RANGES:
        raise SidecarError(f"{len(spans)} line spans; a pane takes at most {MAX_RANGES}")
    return spans


def ranges_for(lines: list[str], spans: list[tuple[int, int]]) -> list[list]:
    """Return pane ranges that resolve to `spans` in `lines`, searched the way
    the resolver searches them."""
    numbered = list(enumerate(lines, 1))
    if spans and spans[-1][1] > len(lines):
        raise SidecarError(f"line {spans[-1][1]} is past the end ({len(lines)} lines)")
    ranges = []
    cursor = 1
    for start, end in spans:
        first = suggest(numbered, start, cursor)
        if end == start:
            ranges.append([first])
        else:
            ranges.append([first, suggest(numbered, end, start)])
        cursor = end + 1
    return ranges


def figure(doc: dict, figure_id: str) -> dict:
    """Return the figure with id `figure_id`."""
    for _, block in walk_blocks(doc):
        if block["type"] == "figure" and block.get("id") == figure_id:
            return block
    raise SidecarError(f"no figure {figure_id!r}", "add the figure to a section first")


def add_pane(doc: dict, figure_id: str, pane: dict) -> None:
    """Append `pane` to the figure with id `figure_id`."""
    block = figure(doc, figure_id)
    if len(block["panes"]) >= max_panes(block):
        raise SidecarError(
            f"figure {figure_id!r} has {max_panes(block)} panes already",
            "split the figure, or set its layout to 'stack'",
        )
    block["panes"].append(pane)
